"""Release version and opt-in update configuration."""
import os

VERSION = "1.1.0"
APP_NAME = "Gemini Voice Input"
DEFAULT_GITHUB_REPO = "Fuku2020/gemini-voice-input"


def update_settings():
    configured_repo = os.environ.get("UPDATE_REPO", "").strip()
    repo = configured_repo or DEFAULT_GITHUB_REPO
    return (
        repo,
        os.environ.get("UPDATE_FEED_URL", "").strip(),
    )
