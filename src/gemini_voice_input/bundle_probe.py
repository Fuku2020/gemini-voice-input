"""Non-interactive frozen dependency and resource smoke test."""
from importlib.util import find_spec
import tempfile
from zoneinfo import ZoneInfo

from .paths import DATA_DIR, FROZEN, RESOURCE_DIR, get_icon_path, get_settings_html_path


def verify_bundle():
    if not FROZEN or DATA_DIR == RESOURCE_DIR:
        return 2
    import numpy
    import sounddevice
    from google import genai
    from PIL import Image
    from .local_asr import LocalASRManager

    ZoneInfo("America/Los_Angeles")
    with Image.open(get_icon_path(RESOURCE_DIR)) as image:
        image.load()
    if not get_settings_html_path(RESOURCE_DIR, RESOURCE_DIR).is_file():
        return 3
    assets = RESOURCE_DIR / "assets"
    with Image.open(assets / "wechat_yuanshan.jpg") as qr:
        if qr.format != "JPEG":
            return 3
        qr.verify()
    with Image.open(assets / "shensuan_logo.png") as logo:
        if (logo.format != "PNG" or logo.size != (256, 256) or logo.mode != "RGBA"
                or logo.info or (assets / "shensuan_logo.png").stat().st_size > 80_000):
            return 3
        logo.load()
        if logo.getchannel("A").getextrema() != (0, 255):
            return 3
    if (not hasattr(sounddevice, "InputStream") or not hasattr(genai, "Client")
            or numpy.zeros(1, dtype=numpy.float32).item() != 0):
        return 4
    forbidden = {"faster_whisper", "ctranslate2", "av", "onnxruntime",
                 "huggingface_hub", "tokenizers", "hf_xet"}
    if any(find_spec(module) is not None for module in forbidden):
        return 9
    for path in RESOURCE_DIR.rglob("*"):
        name = path.name.lower()
        if (name in forbidden or name in {"av.libs", "libiomp5md.dll"}
                or (path.is_file() and (path.suffix.lower() in {".onnx", ".bin"}
                    or name.startswith(("ctranslate", "onnxruntime", "avcodec-", "avutil-", "avformat-",
                                        "avfilter-", "avdevice-", "swscale-", "swresample-"))))):
            return 9
    local_asr = LocalASRManager()
    status = local_asr.get_status()
    if status["supported"] or not status["message"] or status["ready_models"]:
        return 6
    if local_asr.start_download_async()[0]:
        return 7
    try:
        local_asr.transcribe_pcm(b"")
    except RuntimeError:
        pass
    else:
        return 8
    with tempfile.TemporaryFile(dir=DATA_DIR) as file:
        file.write(b"synthetic")
        file.seek(0)
        if file.read() != b"synthetic":
            return 5
    return 0
