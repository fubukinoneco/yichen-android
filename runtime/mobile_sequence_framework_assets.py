"""Append-only framework guidance pins, separate from authored user material."""
from contextlib import closing
import json
import sqlite3

from core.beichen_hub.contracts import AbilityProtocol, ProtocolNodeType, sequence_canonical_hash
from mobile_sequence_guidance import SEQUENCE_GUIDE_ID, XINGSHI_GUIDE_ID
from mobile_expression_guidance import PET_GUIDE_ID, SPEECH_GUIDE_ID
from mobile_phone_guidance import PHONE_GUIDE_ID
from mobile_component_guidance import COMPONENT_GUIDE_ID
from mobile_operating_guidance import BEICHEN_GUIDE_ID, YICHEN_GUIDE_ID


STANDARD_GUIDE_IDS = frozenset({SEQUENCE_GUIDE_ID, XINGSHI_GUIDE_ID, PHONE_GUIDE_ID,
    BEICHEN_GUIDE_ID, YICHEN_GUIDE_ID})
RETAINED_GUIDE_IDS = STANDARD_GUIDE_IDS | {SPEECH_GUIDE_ID, PET_GUIDE_ID, COMPONENT_GUIDE_ID}
MAX_DEFINITION_BYTES = 256 * 1024


def _key(protocol):
    return (protocol.protocol_id, protocol.version,
        sequence_canonical_hash(protocol.model_dump(mode="json")))


def _guidance(protocol):
    return (protocol.protocol_id in RETAINED_GUIDE_IDS
        and protocol.entry_node == "guide" and not protocol.bindings
        and len(protocol.nodes) == 1 and protocol.nodes[0].node_id == "guide"
        and protocol.nodes[0].node_type == ProtocolNodeType.OUTPUT
        and protocol.nodes[0].interface_ref is None
        and protocol.allowed_node_types == (ProtocolNodeType.OUTPUT,)
        and protocol.metadata.get("publication") == "android_standard_guidance_v1")


def retain_framework_guidance(project_root, protocols):
    """Capture actual release definitions; never repair or replace retained rows."""
    supplied = {}
    for protocol in protocols:
        if not _guidance(protocol):
            raise ValueError("Only bundled read-only guides are framework assets")
        supplied[_key(protocol)] = protocol.model_copy(deep=True)
    retained, rejected = {}, []
    path = project_root / "runtime_state" / "beichen_hub" / "framework_sequence_guidance.sqlite3"
    try:
        for parent in path.parents:
            if parent == project_root:
                break
            if parent.is_symlink():
                raise OSError("Retained framework guidance parent is not owned")
        if path.is_symlink():
            raise OSError("Retained framework guidance is not an ordinary file")
        if path.exists():
            with path.open("rb") as stream:
                if path.stat().st_size < 100 or stream.read(16) != b"SQLite format 3\x00":
                    raise OSError("Retained framework guidance is not a valid SQLite store")
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(path, timeout=10)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS framework_guidance_versions ("
                "protocol_id TEXT NOT NULL, version TEXT NOT NULL, definition_hash TEXT NOT NULL, "
                "definition_json TEXT NOT NULL, PRIMARY KEY(protocol_id,version,definition_hash))")
            rows = db.execute("SELECT protocol_id,version,definition_hash,CASE WHEN typeof(definition_json)='text' "
                "AND length(CAST(definition_json AS BLOB))<=? THEN definition_json END "
                "FROM framework_guidance_versions ORDER BY protocol_id,version,definition_hash", (MAX_DEFINITION_BYTES,)).fetchall()
            for identifier, version, definition_hash, definition_json in rows:
                try:
                    if (not isinstance(definition_json, str)
                            or len(definition_json.encode("utf-8")) > MAX_DEFINITION_BYTES):
                        raise ValueError("Framework guidance size invalid")
                    definition = json.loads(definition_json)
                    protocol = AbilityProtocol.model_validate(definition)
                    if (not _guidance(protocol) or _key(protocol) != (identifier, version, definition_hash)
                            or protocol.model_dump(mode="json") != definition):
                        raise ValueError("Framework guidance pin invalid")
                    retained[_key(protocol)] = protocol
                except Exception:
                    rejected.append({"protocol_id": identifier if identifier in RETAINED_GUIDE_IDS else None,
                        "version": version[:256] if isinstance(version, str) else None,
                        "reason": "mobile.sequence.assets.retained_guidance_invalid"})
            for key, protocol in supplied.items():
                encoded = protocol.model_dump_json()
                if len(encoded.encode("utf-8")) > MAX_DEFINITION_BYTES:
                    raise ValueError("Framework guidance size invalid")
                db.execute("INSERT OR IGNORE INTO framework_guidance_versions VALUES (?,?,?,?)", (*key, encoded))
    except (OSError, sqlite3.Error):
        rejected.append({"protocol_id": None, "version": None,
            "reason": "mobile.sequence.assets.retained_guidance_store_unavailable"})
    # Release source is authoritative for its own exact pins, including an old
    # pin whose on-disk row is damaged. The damaged row itself remains untouched.
    retained.update(supplied)
    return tuple(retained.values()), {"retained_versions": len(retained), "rejected": rejected,
        "authored_material_changed": False}
