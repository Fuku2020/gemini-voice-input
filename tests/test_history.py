import datetime as dt
from http.client import HTTPConnection
import json
from pathlib import Path
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
import unittest
from unittest.mock import patch

_SRC = str(Path(__file__).resolve().parents[1] / "src")
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)

from gemini_voice_input import config
from gemini_voice_input.history_store import DEFAULT_RETENTION, encode_json, history_query, new_item, prune, read_history
from gemini_voice_input.web_settings import WebSettingsServer


def item(timestamp, text="sample transcript"):
    return new_item(text, "synthetic", 0.25, dt.datetime.fromisoformat(timestamp))


class RetentionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.history, self.ui = root / "history.json", root / "ui_settings.json"
        for name, value in (("HISTORY_PATH", self.history), ("UI_SETTINGS_PATH", self.ui),
                            ("ENV_PATH", root / ".env"), ("_retention_write_blocked", False)):
            patcher = patch.object(config, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def write(self, items):
        self.history.write_bytes(encode_json(items))

    def test_independent_and_combined_pruning_with_exact_bytes(self):
        today = dt.date(2026, 12, 18)
        rows = [item(f"2026-12-18 00:00:{i:02d}", "测" * 32_000) for i in range(24, 0, -1)]
        rows += [item("2026-12-17 23:59:59", "before cutoff")]
        for limits, expected in (((0, 0, 0), 25), ((20, 0, 0), 20),
                                 ((0, 1, 0), 24), ((0, 0, 1), 10),
                                 ((20, 1, 1.2), 12)):
            with self.subTest(limits=limits):
                policy = dict(zip(DEFAULT_RETENTION, limits))
                retained, raw = prune(rows, policy, today)
                self.assertEqual(retained, rows[:expected])
                self.assertEqual(raw, encode_json(retained))
        oversized = [item("2026-12-18 01:00:00", "测" * 350_000), *rows]
        self.assertEqual(prune(oversized, dict(zip(DEFAULT_RETENTION, (0, 0, 1))), today), ([], b"[]"))

    def test_legacy_ids_stable_distinguish_duplicates_and_survive_append(self):
        date = dt.date.today().isoformat()
        legacy = {"time": "12:34:56", "date": date, "text": "旧条目", "extra": True}
        self.write([legacy, legacy])
        original = self.history.read_bytes()
        first = config.load_history()
        self.assertEqual(first, config.load_history())
        self.assertEqual(self.history.read_bytes(), original)
        self.assertEqual(len({row["id"] for row in first}), 2)
        self.assertEqual(first[0]["timestamp"], f"{date} 12:34:56")
        self.assertEqual(first[0]["minute"], "12:34")
        self.assertEqual(first[0]["time"], "12:34:56")
        self.assertEqual((first[0]["elapsed"], first[0]["model"], first[0]["chars"]), (0, "", 3))
        self.assertTrue(first[0]["extra"])
        config.append_history("new synthetic entry", "mock", 1.234)
        stored = json.loads(self.history.read_bytes())
        prior = [row for row in stored if row["text"] == legacy["text"]]
        self.assertEqual(prior, first)

    def test_failed_config_and_failed_history_restore_original_bytes(self):
        date = dt.date.today().isoformat()
        self.write([item(f"{date} 00:00:{i:02d}") for i in range(21)])
        config.save_ui_settings({"theme": "B"})
        before_config, before_history = self.ui.read_bytes(), self.history.read_bytes()
        with patch("gemini_voice_input.config.atomic_write", side_effect=PermissionError):
            with self.assertRaises(PermissionError):
                config.save_ui_settings({}, {"history_max_count": 20})
        self.assertEqual(self.ui.read_bytes(), before_config)
        self.assertEqual(self.history.read_bytes(), before_history)

        replace = config.os.replace

        def fail_history(src, dest):
            if dest == self.history:
                raise PermissionError
            return replace(src, dest)

        with patch("gemini_voice_input.config.os.replace", side_effect=fail_history):
            with self.assertRaises(PermissionError):
                config.save_ui_settings({}, {"history_max_count": 20})
            with self.assertRaises(PermissionError):
                config.append_history("synthetic", "mock", 1)
        self.assertEqual(self.ui.read_bytes(), before_config)
        self.assertEqual(self.history.read_bytes(), before_history)
        self.assertEqual(list(self.history.parent.glob(".*.tmp")), [])

    def test_bad_history_and_bad_config_are_not_overwritten(self):
        for bad in (b"[", b"{}", b"[3]", b'[{"text": 3}]'):
            with self.subTest(bad=bad):
                self.history.write_bytes(bad)
                with self.assertRaises(OSError):
                    config.append_history("sample", "mock", 1)
                with self.assertRaises(OSError):
                    config.save_ui_settings({}, {"history_max_days": 1})
                self.assertEqual(self.history.read_bytes(), bad)
                self.assertFalse(self.ui.exists())
        self.write([item("2000-01-01 00:00:00")])
        before = self.history.read_bytes()
        self.ui.write_bytes(b'{"history_max_days": -1}')
        with self.assertRaises(OSError):
            config.append_history("sample", "mock", 1)
        self.assertEqual(self.history.read_bytes(), before)

    def test_concurrent_append_and_policy_update(self):
        config.save_ui_settings({}, {"history_max_count": 0})
        with ThreadPoolExecutor(max_workers=6) as pool:
            tasks = [pool.submit(config.append_history, f"sample {i}", "mock", 2) for i in range(30)]
            tasks.append(pool.submit(config.save_ui_settings, {}, {"history_max_days": 0}))
            tasks.append(pool.submit(config.save_overlay_position, 48, 72))
            for job in tasks:
                job.result(timeout=10)
        result = config.load_history()
        self.assertEqual(len({row["id"] for row in result}), 30)
        self.assertEqual(config.load_ui_settings()["anchor_bottom"], 72)
        self.assertEqual(config.load_ui_settings()["history_max_days"], 0)

    def test_apply_policy_and_next_append_clip_oldest_immediately(self):
        today = dt.date.today().isoformat()
        self.write([item(f"{today} 00:00:{i:02d}", f"old {i}") for i in range(22)])
        _, saved = config.save_ui_settings({}, {"history_max_count": 20})
        self.assertEqual(saved["total"], 20)
        self.assertEqual(saved["file_size_bytes"], self.history.stat().st_size)
        self.assertEqual(config.load_history()[-1]["text"], "old 2")
        config.append_history("sample", "mock", 2)
        self.assertEqual(len(config.load_history()), 20)
        self.assertNotIn("old 2", {entry["text"] for entry in config.load_history()})

    def test_query_inclusive_minutes_midnight_grouping_and_paging(self):
        self.write([
            item("2026-12-18 23:59:00", "Straße"), item("2026-12-18 00:01:59", "STRASSE"),
            item("2026-12-17 23:58:59", "Straße"), item("2026-12-17 00:01:59", "Straße"),
            item("2026-12-17 00:02:00", "Straße"), item("2026-12-16 23:59:00", "Straße"),
        ])
        found = history_query(*config.history_snapshot(), {
            "q": ["  strasse "], "start_date": ["2026-12-17"], "end_date": ["2026-12-18"],
            "start_time": ["23:59"], "end_time": ["00:01"], "limit": ["1"], "offset": ["1"],
        })
        self.assertEqual((found["total"], found["filtered_total"]), (6, 3))
        self.assertEqual(found["items"][0]["timestamp"], "2026-12-18 00:01:59")
        self.assertEqual(found["dates"], [{"date": "2026-12-18", "count": 2}, {"date": "2026-12-17", "count": 1}])
        exact = history_query(*config.history_snapshot(), {"date": ["2026-12-17"], "offset": ["10"]})
        self.assertEqual((len(exact["items"]), exact["filtered_total"]), (0, 3))
        self.assertEqual(history_query(*config.history_snapshot(), {"start_time": ["00:01"], "end_time": ["00:01"]})["filtered_total"], 2)

    def test_invalid_limits(self):
        for key, val in (("limit", "0"), ("limit", "501"), ("offset", "-1"),
                         ("date", "2026-02-30"), ("start_date", ""), ("end_time", "24:00")):
            with self.subTest(key=key, val=val), self.assertRaises(ValueError):
                history_query([], 0, DEFAULT_RETENTION, {key: [val]})
        with self.assertRaises(ValueError):
            history_query([], 0, DEFAULT_RETENTION,
                          {"start_date": ["2026-12-19"], "end_date": ["2026-12-18"]})
        for key, val in (("history_max_count", True), ("history_max_count", 1), ("history_max_count", 100001),
                         ("history_max_days", 2.0), ("history_max_days", -1), ("history_max_mb", "20"),
                         ("history_max_mb", 0.5), ("history_max_mb", 501), ("history_max_mb", float("nan"))):
            with self.subTest(key=key, val=val), self.assertRaises(ValueError):
                config.save_ui_settings({}, {key: val})
        self.assertFalse(self.ui.exists())

    def test_http_history_state_settings_and_logo(self):
        server = WebSettingsServer(
            lambda ui: None, lambda *args: None, lambda: None, lambda: None,
            lambda spec: (True, spec), lambda: {},
            SimpleNamespace(get_status=lambda model: {"supported": False}),
        )
        server.start()
        self.addCleanup(server.stop)
        conn = HTTPConnection("127.0.0.1", server._port, timeout=3)
        self.addCleanup(conn.close)

        def send(method, endpoint, body=None, auth=True, headers=None):
            request_headers = {"Content-Type": "application/json"}
            if auth:
                request_headers["X-Auth-Token"] = server.token
            request_headers.update(headers or {})
            conn.request(method, endpoint, json.dumps(body) if body is not None else None, request_headers)
            response = conn.getresponse()
            mime = response.getheader("Content-Type")
            raw = response.read()
            return response.status, mime, json.loads(raw) if mime.startswith("application/json") else raw

        day = dt.date.today().isoformat()
        self.write([item(f"{day} 00:01:{i:02d}") for i in range(21)])
        self.assertEqual(send("GET", "/api/history", auth=False)[0], 403)
        self.assertEqual(send("GET", "/api/history?limit=0")[2], {"error": "invalid_query", "field": "limit"})
        self.assertEqual(send("GET", "/api/state")[2]["history_total"], 21)
        self.assertEqual(len(send("GET", "/api/state")[2]["history"]), 20)
        self.assertEqual(send("POST", "/api/history/retention", {"history_max_count": True})[0], 400)
        self.assertEqual(send("POST", "/api/history/retention", {"history_max_count": 20},
                              headers={"Origin": "https://invalid.example"})[0], 403)
        status, _, body = send("POST", "/api/settings", {"ui": {"history_max_count": 20}})
        self.assertEqual((status, body["ok"], body["total"]), (200, True, 20))
        self.assertEqual(body["retention"]["history_max_mb"], 20)
        status, _, body = send("POST", "/api/history/retention", {"history_max_days": 0})
        self.assertEqual((status, body["retention"]["history_max_days"]), (200, 0))
        status, _, body = send("GET", "/api/history?limit=1")
        self.assertEqual((status, body["total"], body["filtered_total"], len(body["items"])), (200, 20, 20, 1))
        status, mime, raw = send("GET", "/assets/shensuan_logo.png", auth=False)
        self.assertEqual((status, mime, raw[:8]), (200, "image/png", b"\x89PNG\r\n\x1a\n"))
        self.assertEqual(send("GET", "/assets/shensuan_logo.png?extra=1")[0], 404)
        with patch("gemini_voice_input.web_settings.RESOURCE_DIR", self.history.parent):
            self.assertEqual(send("GET", "/assets/shensuan_logo.png", auth=False)[0], 404)
        self.history.write_bytes(b"invalid")
        self.assertEqual(send("GET", "/api/history")[0], 500)
        self.assertEqual(send("POST", "/api/history/retention", {"history_max_days": 5})[0], 500)
        self.assertEqual(self.history.read_bytes(), b"invalid")
