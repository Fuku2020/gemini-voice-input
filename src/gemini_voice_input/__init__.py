"""Gemini Voice Input — Windows global AI voice input method."""
from .version import APP_NAME, VERSION

__all__ = ["APP_NAME", "VERSION", "main"]


def main() -> None:
    """Run startup guards before any heavy imports, logging, UI, or network startup."""
    import sys

    if "--verify-bundle" in sys.argv:
        from .bundle_probe import verify_bundle

        sys.exit(verify_bundle())

    from .instance import Instance

    instance = Instance()
    if not instance.first:
        sys.exit(0)
    if "--mutex-probe" in sys.argv:
        instance.close()
        sys.exit(42)

    from .handoff import pending_start

    permitted, restart_stage = pending_start()
    if not permitted:
        instance.close()
        sys.exit(0)

    try:
        from .app import run_app

        run_app(restart_stage=restart_stage)
    finally:
        instance.close()
