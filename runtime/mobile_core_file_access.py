"""Android platform facts supplement, never replace, the original core authority."""
import json
from pathlib import Path


def platform_file_grant(identity, port):
    port = getattr(port, "documents_port", port)
    method = getattr(port, "coreStorageGrantJson", None)
    if not callable(method):
        raise PermissionError("mobile.core_files.platform_permission_required")
    with identity.authenticated_operation() as snapshot:
        raw = str(method(snapshot["auth_session_id"], snapshot["generation"]))
        if len(raw.encode("utf-8")) > 8192:
            raise PermissionError("mobile.core_files.platform_response_invalid")
        result = json.loads(raw)
        data = result.get("data") if isinstance(result, dict) and result.get("ok") is True else None
        if not isinstance(data, dict) or data.get("all_files_access") is not True:
            raise PermissionError("mobile.core_files.platform_permission_required")
        app = Path(data["application_data_root"])
        runtime = Path(data["runtime_root"])
        if (not app.is_absolute() or not runtime.is_absolute() or app != app.resolve()
                or runtime != runtime.resolve() or not runtime.is_relative_to(app) or runtime == app):
            raise PermissionError("mobile.core_files.platform_response_invalid")
        return {"application_root": app, "runtime_root": runtime,
                "auth_session_id": snapshot["auth_session_id"], "generation": snapshot["generation"]}
