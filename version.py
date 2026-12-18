"""Release version and opt-in update configuration."""
import os

VERSION = "1.0.0"
APP_NAME = "Gemini Voice Input"
DEFAULT_GITHUB_REPO = ""


def update_settings():
    return (
        os.environ.get("UPDATE_REPO", DEFAULT_GITHUB_REPO).strip(),
        os.environ.get("UPDATE_FEED_URL", "").strip(),
    )
