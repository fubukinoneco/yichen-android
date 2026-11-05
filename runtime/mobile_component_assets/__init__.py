"""Read-only APK component defaults, not a caller-selected file import."""
import json
from pathlib import Path


def bundled_pages():
    return [json.loads((Path(__file__).parent / "journal.json").read_text(encoding="utf-8"))]
