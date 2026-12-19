"""Opt-in release discovery and background update preparation."""
from dataclasses import dataclass
from functools import total_ordering
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import shutil
import ssl
import subprocess
import tempfile
import threading
import time
from urllib.parse import urlsplit, urljoin

from .launchers import POWERSHELL
from .paths import DATA_DIR, FROZEN, RESOURCE_DIR
from .version import VERSION, update_settings

MAX_FEED = 512 * 1024
MAX_DOWNLOAD = 400 * 1024 * 1024
REPO_PATTERN = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")
HEX_SHA = re.compile(r"[a-fA-F0-9]{64}")
SEMVER = re.compile(
    r"v?(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)"
    r"(?:-([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?"
    r"(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?"
)


class UpdateError(Exception):
    pass


@total_ordering
@dataclass(frozen=True)
class SemVer:
    core: tuple
    prerelease: tuple

    @classmethod
    def parse(cls, value):
        if not isinstance(value, str) or len(value) > 100:
            raise ValueError("invalid_version")
        m = SEMVER.fullmatch(value)
        if not m:
            raise ValueError("invalid_version")
        parts = tuple(m[4].split(".")) if m[4] else ()
        if any(p.isdigit() and len(p) > 1 and p[0] == "0" for p in parts):
            raise ValueError("invalid_version")
        return cls(tuple(int(m[i]) for i in (1, 2, 3)), parts)

    def __lt__(self, other):
        if not isinstance(other, SemVer):
            return NotImplemented
        if self.core != other.core:
            return self.core < other.core
        if not self.prerelease or not other.prerelease:
            return bool(self.prerelease) and not other.prerelease
        key = lambda p: (0, int(p)) if p.isdigit() else (1, p)
        return tuple(map(key, self.prerelease)) < tuple(map(key, other.prerelease))


def _url(value, *, redirect=False):
    if not isinstance(value, str) or len(value) > 4096 or any(ord(c) < 33 or ord(c) > 126 for c in value):
        raise UpdateError("invalid_url")
    try:
        u = urlsplit(value)
        # Signed GitHub CDN redirects are transport-only. Config and asset URLs are unsigned.
        if (u.scheme != "https" or not u.hostname or u.username is not None
                or u.password is not None or u.fragment or "\\" in value or u.port not in (None, 443)
                or (u.query and not redirect)):
            raise UpdateError("invalid_url")
    except ValueError:
        raise UpdateError("invalid_url") from None
    return u


def _github_assets(repo, value, asset_name):
    u = _url(value)
    prefix = f"/{repo}/releases/download/"
    return (u.hostname == "github.com" and u.path.lower().startswith(prefix.lower())
            and u.path[len(prefix):].count("/") == 1 and u.path.endswith("/" + asset_name))


def _transfer(url, allowed, limit, outfile=None, *, signed_redirect=False):
    # Short read timeouts plus a wall clock deadline across headers, redirects and data.
    deadline = time.monotonic() + (5 if outfile is None else 600)
    for _ in range(4):
        u = _url(url, redirect=signed_redirect or outfile is not None)
        if u.hostname not in allowed:
            raise UpdateError("untrusted_origin")
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise UpdateError("network_unavailable")
        conn = http.client.HTTPSConnection(
            u.hostname, timeout=min(5, remaining), context=ssl.create_default_context(),
        )
        try:
            target = (u.path or "/") + ("?" + u.query if u.query else "")
            conn.request("GET", target, headers={
                "User-Agent": "GeminiVoiceInput-Updater", "Accept": "application/json" if outfile is None else "*/*",
                "Accept-Encoding": "identity",
            })
            response = conn.getresponse()
            if response.status in (301, 302, 303, 307, 308):
                location = response.getheader("Location")
                if not location:
                    raise UpdateError("untrusted_origin")
                url = urljoin(url, location)
                continue
            if response.status in (403, 429):
                raise UpdateError("rate_limited")
            if response.status != 200:
                raise UpdateError("network_unavailable")
            length = response.getheader("Content-Length")
            if length and (not length.isascii() or not length.isdecimal() or int(length) > limit):
                raise UpdateError("download_size")
            data = bytearray()
            size = 0
            digest = hashlib.sha256()
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise UpdateError("network_unavailable")
                if conn.sock:
                    conn.sock.settimeout(min(5, remaining))
                chunk = response.read1(min(256 * 1024, limit - size + 1))
                if not chunk:
                    break
                size += len(chunk)
                if size > limit:
                    raise UpdateError("download_size")
                if outfile is None:
                    data.extend(chunk)
                else:
                    outfile.write(chunk)
                    digest.update(chunk)
            if length and size != int(length):
                raise UpdateError("incomplete_download")
            return bytes(data) if outfile is None else digest.hexdigest()
        except (OSError, http.client.HTTPException):
            raise UpdateError("network_unavailable") from None
        finally:
            conn.close()
    raise UpdateError("untrusted_origin")


def _json(url, hosts):
    try:
        obj = json.loads(_transfer(url, hosts, MAX_FEED))
    except (ValueError, UnicodeError, RecursionError):
        raise UpdateError("invalid_feed") from None
    if not isinstance(obj, dict):
        raise UpdateError("invalid_feed")
    return obj


# Do not propagate paths, credentials or URLs from untrusted release data into the UI.
def _safe_notes(value):
    if not isinstance(value, str):
        return ""
    value = value[:8000]
    rules = (
        r"(?i)\b(?:[a-z][a-z0-9+.-]*://|www\.)[^\s<>]+",
        r"(?i)(?:[A-Z]:[\\/]|\\\\|/(?:Users|home)/)[^\r\n<>]+",
        r"(?i)\b(?:api[_ -]?key|password|secret|token|cookie|authorization)\s*[:=]\s*[^\r\n]+",
        r"\b(?:AIza[0-9A-Za-z_-]{15,}|gh[pousr]_[0-9A-Za-z_]{15,}|github_pat_[0-9A-Za-z_]{15,})",
    )
    for rule in rules:
        value = re.sub(rule, "[已隐藏]", value)
    return "".join(c for c in value if c in "\n\t" or (ord(c) >= 32 and c not in "\u202a\u202b\u202d\u202e\u2066\u2067\u2068\u2069"))


@dataclass(frozen=True)
class Release:
    version: str
    notes: str
    url: str
    digest: str
    hosts: frozenset

    def public(self):
        return {"version": self.version, "notes": self.notes,
                "asset_verified": bool(self.url and self.digest)}


def load_release(repo, feed, current=VERSION):
    name = ""
    expected_url = ""
    expected_sha = ""
    if feed:
        host = _url(feed).hostname
        allowed = frozenset({host})
        data = _json(feed, allowed)
        version = data.get("version")
    elif repo and REPO_PATTERN.fullmatch(repo) and all(p not in (".", "..") for p in repo.split("/")):
        allowed = frozenset({"github.com", "release-assets.githubusercontent.com", "objects.githubusercontent.com"})
        latest = _json(f"https://api.github.com/repos/{repo}/releases/latest", {"api.github.com"})
        version = latest.get("tag_name")
        if latest.get("draft") or latest.get("prerelease"):
            raise UpdateError("invalid_feed")
        name = f"GeminiVoiceInput-win64-{version}.zip"
        assets = latest.get("assets")
        wanted = {item.get("name"): item for item in assets
                  if isinstance(item, dict) and isinstance(item.get("name"), str)} if isinstance(assets, list) else {}
        artifact = wanted.get(name, {})
        expected_url = artifact.get("browser_download_url", "")
        candidate = artifact.get("digest")
        if isinstance(candidate, str) and candidate.startswith("sha256:"):
            expected_sha = candidate[7:]
        data = {"notes": latest.get("body")}
        info = wanted.get("version.json", {}).get("browser_download_url")
        if info and _github_assets(repo, info, "version.json"):
            try:
                manifest = json.loads(_transfer(info, allowed, MAX_FEED, signed_redirect=True))
            except (ValueError, UnicodeError, RecursionError, UpdateError):
                manifest = None
            if isinstance(manifest, dict):
                data.update(manifest)
                if data.get("version") not in (version, str(version).removeprefix("v")):
                    raise UpdateError("invalid_feed")
    else:
        raise UpdateError("invalid_config")
    try:
        offered, installed = SemVer.parse(version), SemVer.parse(current)
    except ValueError:
        raise UpdateError("invalid_feed") from None
    if offered <= installed or (offered.prerelease and not installed.prerelease):
        return None
    url = data.get("asset_url") or data.get("download_url") or expected_url
    digest = data.get("sha256") or expected_sha
    if url and _url(url).hostname not in allowed:
        raise UpdateError("untrusted_origin")
    if url and not feed and (url != expected_url or not _github_assets(repo, url, name)):
        raise UpdateError("untrusted_origin")
    if expected_sha and digest and expected_sha.lower() != str(digest).lower():
        raise UpdateError("invalid_digest")
    if digest and (not isinstance(digest, str) or not HEX_SHA.fullmatch(digest)):
        raise UpdateError("invalid_digest")
    return Release(version.removeprefix("v"), _safe_notes(data.get("release_notes") or data.get("notes")),
                   url or "", (digest or "").lower(), allowed)


class UpdateManager:
    def __init__(self, handoff=None):
        self.handoff = handoff
        self.lock = threading.Lock()
        self.release = None
        self.check = {"state": "idle"}
        self.job = {"state": "idle", "progress": 0}
        self.busy = False
        self.started = False
        self.checked_at = 0.0

    @staticmethod
    def configuration():
        repo, feed = update_settings()
        return "custom" if feed else ("github" if repo else "none")

    def version(self):
        with self.lock:
            return {"version": VERSION, "mode": "portable" if FROZEN else "source",
                    "configuration": self.configuration(), "check": dict(self.check),
                    "available": self.release.public() if self.release else None}

    def status(self):
        with self.lock:
            return dict(self.job)

    def start_once(self):
        with self.lock:
            if self.started:
                return
            self.started = True
        self.check_async(automatic=True)

    def check_async(self, automatic=False):
        with self.lock:
            if self.busy or time.monotonic() - self.checked_at < 2 and self.checked_at:
                return False
            if self.configuration() == "none":
                self.check = {"state": "unconfigured"}
                return True
            self.busy = True
            self.check = {"state": "checking"}
        threading.Thread(target=self._check_worker, daemon=True).start()
        return True

    def _check_worker(self):
        try:
            release = load_release(*update_settings())
            result = {"state": "available" if release else "current"}
        except UpdateError as error:
            release = None
            result = {"state": str(error)}
        except Exception:
            release = None
            result = {"state": "invalid_feed"}
        with self.lock:
            self.check = result
            self.release = release
            self.checked_at = time.monotonic()
            self.busy = False

    def apply_async(self):
        with self.lock:
            if self.busy or self.release is None or self.handoff is None:
                return False
            if FROZEN and not self.release.public()["asset_verified"]:
                return False
            self.busy = True
            self.job = {"state": "preparing", "progress": 5}
            release = self.release
        threading.Thread(target=self._apply_worker, args=(release,), daemon=True).start()
        return True

    def _apply_worker(self, release):
        stage = None
        submitted = False
        error_code = "apply_failed"
        try:
            with self.lock:
                self.job = {"state": "downloading" if FROZEN else "preflight", "progress": 15}
            stage = Path(tempfile.mkdtemp(prefix=".gvi-update-", dir=DATA_DIR))
            if FROZEN:
                from .portable import prepare_portable
                archive = stage / "download.zip"
                with archive.open("xb") as file:
                    digest = _transfer(release.url, release.hosts, MAX_DOWNLOAD, file)
                if digest != release.digest:
                    raise UpdateError("digest_mismatch")
                script = prepare_portable(archive, stage, DATA_DIR, release.version)
                command = [str(POWERSHELL), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                           "-File", str(script), str(stage)]
            else:
                from .source_update import prepare_source
                command = prepare_source(DATA_DIR, stage, release.version)
            with self.lock:
                self.job = {"state": "restarting", "progress": 90}
            submitted = bool(self.handoff(command, stage))
            if not submitted:
                raise UpdateError("app_busy")
        except UpdateError as exc:
            error_code = str(exc)
        except Exception:
            pass
        finally:
            if not submitted:
                if stage:
                    shutil.rmtree(stage, ignore_errors=True)
                with self.lock:
                    self.job = {"state": error_code, "progress": 0}
                    self.busy = False
