"""Isolated device test only: safe stack locations, no values or exception messages."""
import json
import traceback

_originals = []
_failures = []


def begin():
    import android_bridge
    import mobile_storage_files
    if _originals:
        raise RuntimeError("trace_already_active")
    for owner, name in ((android_bridge, "_require_owner"), (mobile_storage_files.MobileStorageFiles, "request")):
        original = getattr(owner, name)

        def observe(*args, _original=original, _name=name, **kwargs):
            try:
                return _original(*args, **kwargs)
            except Exception as error:
                if len(_failures) < 4:
                    _failures.append({"entry": _name, "type": type(error).__name__, "frames": [
                        {"module": frame.filename.replace("\\", "/").rsplit("/", 1)[-1],
                         "function": frame.name, "line": frame.lineno}
                        for frame in traceback.extract_tb(error.__traceback__)[-8:]]})
                raise

        _originals.append((owner, name, original))
        setattr(owner, name, observe)


def finish():
    for owner, name, original in reversed(_originals):
        setattr(owner, name, original)
    _originals.clear()
    return json.dumps({"failures": _failures, "messages_or_values_recorded": False})
