import io
import logging
import os
import subprocess
import sys
import threading
from pathlib import Path
from typing import Optional

from .paths import DATA_DIR, FROZEN
from .transcriber import clean_transcript_text, pcm16_to_wav_bytes

logger = logging.getLogger("voice_input")

LOCAL_MODELS_DIR = DATA_DIR / "local_models"
# Keep model caches and all optional downloader state beside the app.
_hf_home = LOCAL_MODELS_DIR / ".huggingface"
os.environ.update(HF_HOME=str(_hf_home), HF_HUB_CACHE=str(_hf_home / "hub"),
                  HF_ASSETS_CACHE=str(_hf_home / "assets"), HF_XET_CACHE=str(_hf_home / "xet"),
                  HF_TOKEN_PATH=str(_hf_home / "token"), HF_HUB_DISABLE_IMPLICIT_TOKEN="1")

AVAILABLE_LOCAL_MODELS = {
    "base": {
        "id": "base",
        "label": "Faster-Whisper Base (轻量极速 · ~145 MB)",
        "size_mb": 145,
        "desc": "CPU 秒出字，体积小，适合日常中文/英文断网应急兜底",
    },
    "small": {
        "id": "small",
        "label": "Faster-Whisper Small (高准确度 · ~480 MB)",
        "size_mb": 480,
        "desc": "中文和中英混说准确度更高，推荐内存 >= 8GB 用户",
    },
}


class LocalASRManager:
    """Optional on-demand local offline speech recognition fallback (zero download by default)."""

    def __init__(self):
        self._lock = threading.Lock()
        self._downloading = False
        self._progress_msg = ""
        self._last_error = ""
        self._loaded_model_name: Optional[str] = None
        self._loaded_model = None

    def is_supported(self) -> bool:
        """Whether this runtime can install and use the optional offline engine."""
        return not FROZEN

    @staticmethod
    def _unsupported_message() -> str:
        return "绿色版使用云端实时识别；源码版可一键安装离线引擎并作为兜底。"

    def _is_pkg_installed(self) -> bool:
        try:
            import faster_whisper  # noqa: F401
            return True
        except Exception:
            return False

    def _model_dir(self, model_name: str) -> Path:
        return LOCAL_MODELS_DIR / f"whisper-{model_name}"

    def is_model_downloaded(self, model_name: str) -> bool:
        return self._model_path(model_name) is not None

    def _model_path(self, model_name):
        if model_name not in AVAILABLE_LOCAL_MODELS:
            return None
        base = self._model_dir(model_name)
        for d in (base, *(file.parent for file in base.glob("models--*/snapshots/*/model.bin"))):
            if all((d / name).is_file() for name in ("model.bin", "config.json", "tokenizer.json")):
                return d
        return None

    def get_status(self, selected_model: str = "base") -> dict:
        if selected_model not in AVAILABLE_LOCAL_MODELS:
            selected_model = "base"
        supported = self.is_supported()
        pkg_ok = supported and self._is_pkg_installed()
        ready_models = (
            [m for m in AVAILABLE_LOCAL_MODELS if self.is_model_downloaded(m)]
            if supported else []
        )
        return {
            "supported": supported,
            "message": "" if supported else self._unsupported_message(),
            "pkg_installed": pkg_ok,
            "selected_model": selected_model,
            "model_ready": supported and pkg_ok and self.is_model_downloaded(selected_model),
            "ready_models": ready_models,
            "downloading": self._downloading,
            "progress_msg": self._progress_msg,
            "error": self._last_error,
            "catalog": list(AVAILABLE_LOCAL_MODELS.values()),
        }

    def start_download_async(self, model_name: str = "base") -> tuple[bool, str]:
        if not self.is_supported():
            return False, self._unsupported_message()
        if model_name not in AVAILABLE_LOCAL_MODELS:
            return False, f"不支持的本地模型：{model_name}"
        with self._lock:
            if self._downloading:
                return False, "正在下载中，请稍候…"
            self._downloading = True
            self._last_error = ""
            self._progress_msg = "正在准备安装环境…"

        threading.Thread(
            target=self._download_worker, args=(model_name,), daemon=True
        ).start()
        return True, "已开始后台下载"

    def _download_worker(self, model_name: str) -> None:
        try:
            if not self.is_supported():
                raise RuntimeError("offline_engine_unsupported")
            if not self._is_pkg_installed():
                if FROZEN:
                    raise RuntimeError("offline_engine_missing")
                self._progress_msg = "正在安装 faster-whisper 离线引擎…"
                python = DATA_DIR / ".venv/Scripts/python.exe"
                if not python.is_file():
                    python = Path(sys.executable).with_name("python.exe")
                subprocess.run(
                    [str(python), "-m", "pip", "install", "--no-input", "-q", "faster-whisper"],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True,
                    creationflags=subprocess.CREATE_NO_WINDOW, timeout=300,
                )
            self._progress_msg = f"正在下载 {AVAILABLE_LOCAL_MODELS[model_name]['label']}…"
            target_dir = self._model_dir(model_name)
            target_dir.mkdir(parents=True, exist_ok=True)
            from faster_whisper import WhisperModel, download_model

            model_path = self._model_path(model_name)
            if model_path is None:
                download_model(model_name, output_dir=str(target_dir), token=False)
                model_path = self._model_path(model_name)
            if model_path is None:
                raise RuntimeError("offline_model_missing")
            model = WhisperModel(str(model_path), device="cpu", compute_type="int8", local_files_only=True)
            with self._lock:
                self._loaded_model = model
                self._loaded_model_name = model_name
            self._progress_msg = "✓ 本地离线模型已就绪，可随时使用！"
            logger.info("Local Whisper model '%s' ready!", model_name)
        except Exception as e:
            self._last_error = "离线模型准备失败，请检查网络、剩余空间和程序安装。"
            self._progress_msg = ""
            logger.error("Local ASR download failed (%s)", type(e).__name__)
        finally:
            with self._lock:
                self._downloading = False

    def transcribe_pcm(self, pcm_bytes: bytes, model_name: str = "base") -> str:
        if not self.is_supported():
            raise RuntimeError(self._unsupported_message())
        if not self._is_pkg_installed() or not self.is_model_downloaded(model_name):
            raise RuntimeError("本地离线模型尚未下载，请先在设置中心「引擎与高级」中下载")

        with self._lock:
            if self._loaded_model is None or self._loaded_model_name != model_name:
                from faster_whisper import WhisperModel

                self._loaded_model = WhisperModel(
                    str(self._model_path(model_name)),
                    device="cpu",
                    compute_type="int8",
                    local_files_only=True,
                )
                self._loaded_model_name = model_name
            model = self._loaded_model

        wav_bytes = pcm16_to_wav_bytes(pcm_bytes, sample_rate=16000)
        segments, _ = model.transcribe(
            io.BytesIO(wav_bytes),
            language="zh",
            beam_size=3,
            vad_filter=not FROZEN,
        )
        raw_text = "".join(seg.text for seg in segments).strip()
        return clean_transcript_text(raw_text)
