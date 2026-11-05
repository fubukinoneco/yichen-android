"""Offline wake-word preparation, not microphone or permission authority."""
from __future__ import annotations

import re
import json
from pathlib import Path
import threading
import unicodedata
from dataclasses import dataclass
from typing import Mapping
from uuid import uuid4


MANDARIN_WORD = re.compile(r"[\u4e00-\u9fff]{2,12}\Z")
MODEL_ID = "sherpa-onnx-kws-zipformer-wenetspeech-3.3M-2024-01-01-mobile"
_SETTINGS_LOCK = threading.RLock()


class MobileVoiceWakeError(ValueError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class VoiceWakeSettings:
    enabled: bool = False
    custom_word: str = ""

    @classmethod
    def from_mapping(cls, value: Mapping):
        if set(value) - {"enabled", "custom_word"}:
            raise ValueError("mobile.wake.setting_invalid")
        enabled, word = value.get("enabled", False), value.get("custom_word", "")
        if type(enabled) is not bool or not isinstance(word, str):
            raise ValueError("mobile.wake.setting_invalid")
        if word and MANDARIN_WORD.fullmatch(word) is None:
            raise ValueError("mobile.wake.mandarin_word_required")
        return cls(enabled, word)

    def effective_word(self, beichen_name: str) -> str:
        word = self.custom_word or beichen_name
        if not isinstance(word, str) or MANDARIN_WORD.fullmatch(word) is None:
            raise ValueError("mobile.wake.mandarin_word_required")
        return word


def prepare_keyword(word: str, token_table: str) -> dict:
    """Pinned sherpa ppinyin algorithm, stricter OOV and control-marker fence.

    Changing name/word requires revoking the old native service generation.
    Pronunciation is dictionary-derived; polyphonic names need user review.
    """
    if MANDARIN_WORD.fullmatch(word) is None:
        raise ValueError("mobile.wake.mandarin_word_required")
    if not isinstance(token_table, str) or len(token_table.encode("utf-8")) > 32768:
        raise ValueError("mobile.wake.tokens_invalid")
    table: dict[str, int] = {}
    for line in token_table.splitlines():
        parts = line.split()
        if len(parts) != 2 or parts[0] in table or not parts[1].isdigit():
            raise ValueError("mobile.wake.tokens_invalid")
        table[parts[0]] = int(parts[1])
    if not table:
        raise ValueError("mobile.wake.tokens_invalid")
    try:
        from pypinyin import pinyin
        from pypinyin.contrib.tone_convert import to_initials, to_finals_tone
    except ImportError as error:
        raise RuntimeError("mobile.wake.tokenizer_unavailable") from error
    pronunciation = [item[0] for item in pinyin(word)]
    if len(pronunciation) != len(word):
        raise ValueError("mobile.wake.pronunciation_unavailable")
    tokens: list[str] = []
    for syllable in pronunciation:
        initial = to_initials(syllable, strict=False)
        final = to_finals_tone(syllable, strict=False)
        if not initial and not final:
            raise ValueError("mobile.wake.pronunciation_unavailable")
        tokens.extend(part for part in (initial, final) if part)
    if any(token not in table or not token or len(token) > 16 or any(
        not char.isalpha() or "LATIN" not in unicodedata.name(char, "") for char in token
    ) for token in tokens):
        raise ValueError("mobile.wake.keyword_oov")
    return {"model_id": MODEL_ID, "word": word, "tokens": tokens,
            "pronunciation_review_required": True, "network_fallback": False}


def request_voice_wake_settings(root, formal_host, operation, payload, *, owner=None, speech_port=None):
    """Local authenticated configuration only; JSON cannot start a microphone FGS."""
    if not isinstance(payload, dict) or formal_host is None:
        raise MobileVoiceWakeError("mobile.wake.setting_invalid")
    root = Path(root).resolve()
    if root != formal_host.database.path.resolve().parent:
        raise MobileVoiceWakeError("mobile.wake.settings_root_invalid")
    scope = formal_host.scope
    def authorize():
        formal_host.governance.authorize(scope, action="beichen.speech.wake_settings")
    try:
        with _SETTINGS_LOCK, formal_host.identity.authenticated_operation():
            authorize()
            path = root / "voice_wake_preferences.json"
            if path.exists():
                if path.stat().st_size > 2048:
                    raise ValueError("mobile.wake.setting_invalid")
                settings = VoiceWakeSettings.from_mapping(json.loads(path.read_text(encoding="utf-8")))
            else:
                settings = VoiceWakeSettings()
            if operation == "wake.set_preferences" and set(payload) == {"enabled", "custom_word"}:
                settings = VoiceWakeSettings.from_mapping(payload)
                temporary = path.with_name(path.name + "." + uuid4().hex + ".tmp")
                try:
                    authorize()
                    temporary.write_text(json.dumps({"enabled": settings.enabled, "custom_word": settings.custom_word}, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
                    authorize()
                    temporary.replace(path)
                finally:
                    temporary.unlink(missing_ok=True)
            elif operation not in {"wake.status", "wake.prepare"} or payload:
                raise MobileVoiceWakeError("mobile.wake.operation_invalid")
            authorize()
        name = ""
        owner_ready = bool(owner is not None and owner.formal_host is formal_host and owner._started and owner._configuration_active)
        if owner_ready:
            state, _ = owner.app.persona_store.snapshot_with_static_revision()
            appearance = state.appearance.model_dump(mode="json") if state.appearance is not None else owner.app.hub_settings.load_legacy_appearance()
            name = appearance.get("ai_name", "") if isinstance(appearance, dict) else ""
        value = {"preferences": {"enabled": settings.enabled, "custom_word": settings.custom_word},
            "beichen_name": name, "effective_word": settings.custom_word or name,
            "model_id": MODEL_ID, "native_user_start_required": True, "network_fallback": False,
            "supported_word_kind": "mandarin_2_to_12_dictionary_chars", "owner_ready": owner_ready}
        if operation == "wake.prepare":
            if not owner_ready or speech_port is None or speech_port is not owner.speech_port or not callable(getattr(speech_port, "voiceWakeTokenTable", None)):
                raise MobileVoiceWakeError("mobile.wake.owner_unavailable")
            configuration = prepare_keyword(settings.effective_word(name), str(speech_port.voiceWakeTokenTable()))
            with formal_host.identity.authenticated_operation():
                authorize()
            value["configuration"] = configuration
        return value
    except MobileVoiceWakeError:
        raise
    except (ValueError, TypeError, KeyError, OSError) as error:
        code = str(error) if str(error).startswith("mobile.wake.") else "mobile.wake.setting_invalid"
        raise MobileVoiceWakeError(code) from error
