"""Non-interactive frozen dependency and resource smoke test."""
import tempfile
from zoneinfo import ZoneInfo

from paths import DATA_DIR, FROZEN, RESOURCE_DIR


def verify_bundle():
    if not FROZEN or DATA_DIR == RESOURCE_DIR:
        return 2
    import av
    import ctranslate2
    import faster_whisper
    import numpy
    import onnxruntime
    import sounddevice
    from google import genai
    from PIL import Image

    ZoneInfo("America/Los_Angeles")
    with Image.open(RESOURCE_DIR / "voice_input.ico") as image:
        image.load()
    if not (RESOURCE_DIR / "settings_ui.html").is_file():
        return 3
    if not hasattr(sounddevice, "InputStream") or not hasattr(genai, "Client"):
        return 4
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
