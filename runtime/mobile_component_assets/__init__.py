"""Read-only APK component defaults, not a caller-selected file import."""
import json
from pathlib import Path


# Canonical component publication refs from the signed Android release APKs.
# These select migration sources only; they do not grant journal APIs.
JOURNAL_PREDECESSORS = frozenset({
    "page:1bc8ee998bb671d6ed52cdd7dc4c42401ba8056ad93dec3a62b68bd583324ae7",  # 0.2.0-0.2.3
    "page:20b65997ed78214383ede4b2eac9610dc77dc043e837745f96ac1fdbe8e4cc8f",  # 0.2.4
})


def bundled_pages():
    return [json.loads((Path(__file__).parent / "journal.json").read_text(encoding="utf-8"))]
