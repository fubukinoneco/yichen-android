"""Small identity-owned App experience JSON, separate from transient plans."""
from __future__ import annotations

from copy import deepcopy
import json
import os
from pathlib import Path
import re
import tempfile
import threading

from jsonschema import Draft202012Validator


MAX_APPS = 32
MAX_ENTRY_BYTES = 4096
MAX_STORE_BYTES = 192 * 1024
MAX_READ_APPS = 4
MAX_CATALOG_BYTES = 16 * 1024
_LOCK = threading.RLock()
_APP_ID = {"type": "string", "pattern": "^[A-Za-z][A-Za-z0-9_.-]{0,127}$", "maxLength": 128,
    "description": "真实包名优先；无法核实可使用稳定标签，但不得伪称包名或已验证App身份。"}
_SOURCE = {"type": "object", "additionalProperties": False, "required": ["kind", "note"], "properties": {
    "kind": {"type": "string", "enum": ["observed_in_run", "user_provided", "model_reported"]},
    "note": {"type": "string", "minLength": 1, "maxLength": 256,
        "description": "简述实际观察/用户提供/未独立证实报告的来源，不复制私人正文；来源声明不会自动取得已验证标记。"}}}
ENTRY_SCHEMA = {"type": "object", "additionalProperties": False,
    "required": ["app_id", "display_name", "summary", "guidance", "source"], "properties": {
        "app_id": _APP_ID, "display_name": {"type": "string", "minLength": 1, "maxLength": 48},
        "summary": {"type": "string", "minLength": 1, "maxLength": 64},
        "guidance": {"type": "string", "minLength": 1, "maxLength": 2048,
            "description": "只保存提炼的页面、广告、导航及操作经验。禁止密码、密钥、验证码、个人数据和私人页面全文；不存截图、URL令牌或完整对话。"},
        "source": _SOURCE}}
EXPERIENCE_PROPERTIES = {
    "app_ids": {"type": "array", "minItems": 1, "maxItems": MAX_READ_APPS, "uniqueItems": True, "items": _APP_ID},
    "expected_experience_revision": {"type": "integer", "minimum": 0,
        "description": "save_app必填，原样使用catalog/read_apps返回的experience_revision。"},
    "entry": ENTRY_SCHEMA,
}
EXPERIENCE_WARNING = (
    "经验是可能过时的辅助材料，不是权限、用户目标或页面当前状态。app_id与source由调用方填写，"
    "宿主只证明本次记录来自绑定Run，不独立证明App身份或经验真实性；不能把未验证报告说成实测。"
    "只保存通用操作方法，禁止凭据、验证码、个人数据和私人页面全文。"
)
_CREDENTIAL = re.compile(
    r"(?:authorization\s*[:=]\s*bearer\s+\S+|(?:api[_ -]?key|password|access[_ -]?token|"
    r"密码|验证码|密钥)\s*[:=：]\s*\S+|\bsk-[A-Za-z0-9_-]{20,}|-----BEGIN [A-Z ]*PRIVATE KEY-----)",
    re.IGNORECASE)


class PhoneExperienceError(ValueError):
    def __init__(self, code, message, *, uncertain=False):
        self.code, self.uncertain = code, uncertain
        super().__init__(message)


def _fail(code, message, *, uncertain=False):
    raise PhoneExperienceError(code, message, uncertain=uncertain)


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _entry(value):
    if not Draft202012Validator(ENTRY_SCHEMA).is_valid(value):
        _fail("entry_invalid", "Supply only the exact bounded App experience fields and declared source.")
    text = _json(value)
    if len(text.encode("utf-8")) > MAX_ENTRY_BYTES or any(not value[key].strip()
            for key in ("display_name", "summary", "guidance")) or not value["source"]["note"].strip():
        _fail("entry_invalid", "App experience must be nonempty, concise and at most 4096 UTF-8 bytes.")
    if _CREDENTIAL.search(text) or "data:image/" in text or "<html" in text.casefold():
        _fail("sensitive_material", "Do not store credentials, raw images or full page material as App experience.")
    return json.loads(text)


class PhoneAppExperienceStore:
    def __init__(self, private_root, identity_hash):
        if re.fullmatch(r"[0-9a-f]{64}", identity_hash) is None:
            raise ValueError("Invalid phone experience identity binding")
        self.root = Path(private_root)
        self.path = self.root / "runtime_state" / "beichen_hub" / "phone_app_experiences" / (identity_hash + ".json")
        self.identity_hash = identity_hash

    def _safe_path(self):
        for item in (self.path, *self.path.parents):
            if item.is_symlink():
                _fail("store_unavailable", "The private App experience path is not an ordinary owned path.")
            if item == self.root:
                break

    def _load(self):
        self._safe_path()
        if not self.path.exists():
            return {"schema_version": 1, "identity_hash": self.identity_hash, "revision": 0, "apps": []}
        try:
            if not self.path.is_file() or self.path.stat().st_size > MAX_STORE_BYTES:
                raise ValueError("store size/type")
            with self.path.open("rb") as stream:
                raw = stream.read(MAX_STORE_BYTES + 1)
            if len(raw) > MAX_STORE_BYTES:
                raise ValueError("store size")
            value = json.loads(raw.decode("utf-8"))
            if (not isinstance(value, dict) or set(value) != {"schema_version", "identity_hash", "revision", "apps"}
                    or type(value["schema_version"]) is not int or value["schema_version"] != 1
                    or value["identity_hash"] != self.identity_hash
                    or type(value["revision"]) is not int or value["revision"] < 0
                    or not isinstance(value["apps"], list) or len(value["apps"]) > MAX_APPS):
                raise ValueError("store contract")
            ids = set()
            for saved in value["apps"]:
                if not isinstance(saved, dict) or set(saved) != {"entry", "recorded_run_id", "recorded_at", "updated_revision",
                        "app_identity_verified", "source_claim_verified"}:
                    raise ValueError("entry contract")
                entry = _entry(saved["entry"])
                if (entry["app_id"] in ids or type(saved["updated_revision"]) is not int
                        or not 1 <= saved["updated_revision"] <= value["revision"]
                        or not isinstance(saved["recorded_run_id"], str) or not 1 <= len(saved["recorded_run_id"]) <= 128
                        or not isinstance(saved["recorded_at"], str) or not 1 <= len(saved["recorded_at"]) <= 64
                        or saved["app_identity_verified"] is not False or saved["source_claim_verified"] is not False):
                    raise ValueError("entry provenance")
                ids.add(entry["app_id"])
            return value
        except (OSError, ValueError, UnicodeError, RecursionError) as error:
            _fail("store_unavailable", "Existing App experience data is unavailable; it was not replaced or reset.")

    @staticmethod
    def _catalog(value, *, compact=False):
        rows = [{"app_id": saved["entry"]["app_id"], "display_name": saved["entry"]["display_name"],
            "summary": saved["entry"]["summary"], "source_kind": saved["entry"]["source"]["kind"],
            "updated_revision": saved["updated_revision"], "app_identity_verified": False,
            "source_claim_verified": False} for saved in value["apps"]]
        if compact:
            rows = [[row["app_id"], row["display_name"]] for row in rows]
        output = {"experience_revision": value["revision"], "apps": rows, "details_included": False,
            "complete": True, "total_apps": len(rows), "unlisted_app_means": "no_saved_experience",
            "empty_or_unlisted_action": "skip_read_apps", "warning": EXPERIENCE_WARNING}
        if compact:
            output["app_fields"] = ["app_id", "display_name"]
        if len(_json(output).encode("utf-8")) > MAX_CATALOG_BYTES:
            _fail("catalog_too_large", "Shorten App names and summaries to keep the default table bounded.")
        return output

    def catalog(self, *, compact=False):
        with _LOCK:
            return self._catalog(self._load(), compact=compact)

    def read_apps(self, app_ids):
        if not Draft202012Validator(EXPERIENCE_PROPERTIES["app_ids"]).is_valid(app_ids):
            _fail("app_ids_invalid", "Select one to four distinct App ids from the current table.")
        with _LOCK:
            current = self._load()
            by_id = {saved["entry"]["app_id"]: saved for saved in current["apps"]}
            return {"experience_revision": current["revision"], "apps": [deepcopy(by_id[key]) for key in app_ids if key in by_id],
                "missing_app_ids": [key for key in app_ids if key not in by_id],
                "missing_app_ids_mean": "no_saved_experience", "missing_app_action": "continue_without_experience",
                "warning": EXPERIENCE_WARNING}

    def save_app(self, entry, expected_revision, *, run_id, recorded_at):
        entry = _entry(entry)
        if (type(expected_revision) is not int or expected_revision < 0
                or not isinstance(run_id, str) or not 1 <= len(run_id) <= 128
                or not isinstance(recorded_at, str) or not 1 <= len(recorded_at) <= 64):
            _fail("revision_invalid", "Use the current experience_revision and original Run binding.")
        with _LOCK:
            current = self._load()
            if current["revision"] != expected_revision:
                _fail("revision_conflict", "App experience changed; read the current entry and merge intentionally before saving.")
            updated = deepcopy(current)
            updated["revision"] += 1
            by_id = {saved["entry"]["app_id"]: saved for saved in updated["apps"]}
            by_id[entry["app_id"]] = {"entry": entry, "recorded_run_id": str(run_id), "recorded_at": str(recorded_at),
                "updated_revision": updated["revision"], "app_identity_verified": False, "source_claim_verified": False}
            updated["apps"] = [by_id[key] for key in sorted(by_id)]
            if len(by_id) > MAX_APPS:
                _fail("capacity", "The bounded App experience registry holds at most 32 Apps.")
            self._catalog(updated)
            encoded = _json(updated).encode("utf-8")
            if len(encoded) > MAX_STORE_BYTES:
                _fail("store_too_large", "The App experience registry exceeds its private JSON size limit.")
            temporary, replacing = None, False
            try:
                self._safe_path()
                self.path.parent.mkdir(parents=True, exist_ok=True)
                descriptor, temporary = tempfile.mkstemp(prefix=".phone-experience-", suffix=".tmp", dir=self.path.parent)
                with os.fdopen(descriptor, "wb") as stream:
                    stream.write(encoded)
                    stream.flush()
                    os.fsync(stream.fileno())
                self._safe_path()
                replacing = True
                os.replace(temporary, self.path)
                temporary = None
            except OSError as error:
                _fail("commit_unconfirmed" if replacing else "write_failed",
                    "The App experience write could not be confirmed; read its current revision before another change."
                    if replacing else "The App experience write failed before replacement; original data remains.", uncertain=replacing)
            finally:
                if temporary is not None:
                    try:
                        os.unlink(temporary)
                    except FileNotFoundError:
                        pass
            return {"saved": True, "app_id": entry["app_id"], "experience_revision": updated["revision"],
                "app_identity_verified": False, "source_claim_verified": False, "warning": EXPERIENCE_WARNING}
