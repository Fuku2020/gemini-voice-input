"""Non-interactive frozen dependency and resource smoke test."""
import tempfile
from zoneinfo import ZoneInfo

from paths import DATA_DIR, FROZEN, RESOURCE_DIR


def verify_bundle():
    if not FROZEN or DATA_DIR == RESOURCE_DIR:
        return 2
    import numpy
    import sounddevice
    from google import genai
    from PIL import Image
    from local_asr import LocalASRManager

    ZoneInfo("America/Los_Angeles")
    with Image.open(RESOURCE_DIR / "voice_input.ico") as image:
        image.load()
    if not (RESOURCE_DIR / "settings_ui.html").is_file():
        return 3
    if not (RESOURCE_DIR / "assets" / "wechat_yuanshan.jpg").is_file():
        return 3
    if not hasattr(sounddevice, "InputStream") or not hasattr(genai, "Client"):
        return 4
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
    model_path = DATA_DIR / "local_models/whisper-small"
    if (model_path / "model.bin").is_file():
        model = faster_whisper.WhisperModel(str(model_path), device="cpu", compute_type="int8",
                                           local_files_only=True)
        segments, _ = model.transcribe(numpy.zeros(16000, dtype=numpy.float32), language="zh",
                                       beam_size=1, vad_filter=False)
        list(segments)
    return 0
