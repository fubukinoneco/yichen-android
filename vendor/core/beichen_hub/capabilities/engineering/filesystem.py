from __future__ import annotations

import hashlib
import os
import stat
import tempfile
from pathlib import Path
from typing import Any

from ...contracts import ControlMode
from ...errors import (
    HUB_ENGINEERING_BINARY_FILE_DENIED,
    HUB_ENGINEERING_FILE_EXISTS,
    HUB_ENGINEERING_HASH_MISMATCH,
    HUB_ENGINEERING_PATH_NOT_FOUND,
    HUB_ENGINEERING_PATH_TYPE_INVALID,
    HUB_ENGINEERING_READ_LIMIT_EXCEEDED,
    HUB_ENGINEERING_REPLACEMENT_MISMATCH,
    HUB_ENGINEERING_WRITE_LIMIT_EXCEEDED,
    HubRuntimeError,
)
from .config import EngineeringConfig
from .scope import EngineeringScopeResolver, ResolvedEngineeringPath


class EngineeringFileService:
    def __init__(
        self,
        resolver: EngineeringScopeResolver,
        config: EngineeringConfig,
    ) -> None:
        self.resolver = resolver
        self.config = config

    def list_directory(
        self,
        *,
        path: str,
        offset: int,
        limit: int,
        control_mode: ControlMode,
    ) -> dict[str, Any]:
        target = self.resolver.resolve(path, control_mode)
        if not target.path.exists():
            raise self._not_found()
        if not target.path.is_dir():
            raise self._wrong_type("The requested path is not a directory.")
        actual_limit = min(limit, self.config.max_directory_entries)
        entries = sorted(
            target.path.iterdir(),
            key=lambda item: (item.name.casefold(), item.name),
        )
        selected = entries[offset : offset + actual_limit]
        has_more = offset + actual_limit < len(entries)
        return {
            "path": target.relative_path,
            "entries": [
                self._directory_entry(item, target.root)
                for item in selected
            ],
            "offset": offset,
            "next_offset": (
                offset + len(selected) if has_more else None
            ),
            "outcome": "limit_exceeded" if has_more else "complete",
            "limit_reached": has_more,
        }

    def read_text(
        self,
        *,
        path: str,
        start_line: int,
        max_lines: int,
        control_mode: ControlMode,
    ) -> dict[str, Any]:
        target = self.resolver.resolve(path, control_mode)
        if not target.path.exists():
            raise self._not_found()
        if not target.path.is_file():
            raise self._wrong_type("The requested path is not a file.")
        if self._contains_nul(target.path):
            raise HubRuntimeError(
                HUB_ENGINEERING_BINARY_FILE_DENIED,
                "Binary files cannot be read through read_text.",
            )
        digest = self._sha256(target.path)
        selected: list[str] = []
        selected_bytes = 0
        next_start_line: int | None = None
        current_line = 0
        try:
            with target.path.open(
                "r",
                encoding="utf-8-sig",
                newline="",
            ) as handle:
                for line in handle:
                    current_line += 1
                    if current_line < start_line:
                        continue
                    encoded_size = len(line.encode("utf-8"))
                    if encoded_size > self.config.max_read_bytes:
                        raise HubRuntimeError(
                            HUB_ENGINEERING_READ_LIMIT_EXCEEDED,
                            "A single text line exceeded the read limit.",
                        )
                    if (
                        len(selected) >= max_lines
                        or selected_bytes + encoded_size
                        > self.config.max_read_bytes
                    ):
                        next_start_line = current_line
                        break
                    selected.append(line)
                    selected_bytes += encoded_size
        except UnicodeDecodeError as exc:
            raise HubRuntimeError(
                HUB_ENGINEERING_BINARY_FILE_DENIED,
                "The file is not valid UTF-8 text.",
            ) from exc
        return {
            "path": target.relative_path,
            "content": "".join(selected),
            "start_line": start_line,
            "end_line": (
                start_line + len(selected) - 1 if selected else None
            ),
            "next_start_line": next_start_line,
            "outcome": (
                "limit_exceeded"
                if next_start_line is not None
                else "complete"
            ),
            "limit_reached": next_start_line is not None,
            "size_bytes": target.path.stat().st_size,
            "sha256": digest,
        }

    def write_text(
        self,
        *,
        path: str,
        content: str,
        expected_sha256: str | None,
        create_parents: bool,
        control_mode: ControlMode,
    ) -> dict[str, Any]:
        encoded = content.encode("utf-8")
        self._check_write_size(encoded)
        target = self.resolver.resolve(
            path,
            control_mode,
            for_write=True,
        )
        if target.path.exists():
            if not target.path.is_file():
                raise self._wrong_type("The write target is not a file.")
            if expected_sha256 is None:
                raise HubRuntimeError(
                    HUB_ENGINEERING_FILE_EXISTS,
                    "Overwriting an existing file requires expected_sha256.",
                )
            self._check_hash(target.path, expected_sha256)
            created = False
        else:
            if expected_sha256 is not None:
                raise HubRuntimeError(
                    HUB_ENGINEERING_HASH_MISMATCH,
                    "The target does not exist for the supplied hash.",
                )
            created = True
        if not target.path.parent.exists():
            if not create_parents:
                raise self._not_found(
                    "The target parent directory does not exist."
                )
            target.path.parent.mkdir(parents=True, exist_ok=True)
        self.resolver.revalidate(target, for_write=True)
        self._atomic_write(
            target,
            encoded,
            expected_sha256=expected_sha256,
            expect_absent=created,
        )
        validated = self.resolver.revalidate(target, for_write=True)
        return {
            "path": validated.relative_path,
            "created": created,
            "size_bytes": len(encoded),
            "sha256": self._sha256(validated.path),
        }

    def write_text_current(
        self,
        *,
        path: str,
        content: str,
        create_parents: bool,
        control_mode: ControlMode,
    ) -> dict[str, Any]:
        target = self.resolver.resolve(path, control_mode, for_write=True)
        expected_sha256: str | None = None
        if target.path.exists():
            if not target.path.is_file():
                raise self._wrong_type("The write target is not a file.")
            expected_sha256 = self._sha256(target.path)
        return self.write_text(
            path=path,
            content=content,
            expected_sha256=expected_sha256,
            create_parents=create_parents,
            control_mode=control_mode,
        )

    def replace_text(
        self,
        *,
        path: str,
        expected_sha256: str,
        replacements: list[dict[str, Any]],
        control_mode: ControlMode,
    ) -> dict[str, Any]:
        target = self.resolver.resolve(
            path,
            control_mode,
            for_write=True,
        )
        if not target.path.exists():
            raise self._not_found()
        if not target.path.is_file():
            raise self._wrong_type("The replace target is not a file.")
        self._check_hash(target.path, expected_sha256)
        try:
            original_bytes = target.path.read_bytes()
            has_bom = original_bytes.startswith(b"\xef\xbb\xbf")
            original = original_bytes.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise HubRuntimeError(
                HUB_ENGINEERING_BINARY_FILE_DENIED,
                "The file is not valid UTF-8 text.",
            ) from exc
        updated = original
        applied: list[dict[str, Any]] = []
        for index, replacement in enumerate(replacements):
            old = str(replacement["old"])
            new = str(replacement["new"])
            expected_count = int(replacement["expected_count"])
            actual_count = updated.count(old)
            if actual_count != expected_count:
                raise HubRuntimeError(
                    HUB_ENGINEERING_REPLACEMENT_MISMATCH,
                    "A replacement did not match its expected count.",
                    details={
                        "replacement_index": index,
                        "expected_count": expected_count,
                        "actual_count": actual_count,
                    },
                )
            updated = updated.replace(old, new)
            applied.append(
                {
                    "replacement_index": index,
                    "count": actual_count,
                }
            )
        encoded = updated.encode("utf-8")
        if has_bom:
            encoded = b"\xef\xbb\xbf" + encoded
        self._check_write_size(encoded)
        self.resolver.revalidate(target, for_write=True)
        self._check_hash(target.path, expected_sha256)
        self._atomic_write(
            target,
            encoded,
            expected_sha256=expected_sha256,
            expect_absent=False,
        )
        validated = self.resolver.revalidate(target, for_write=True)
        return {
            "path": validated.relative_path,
            "replacements": applied,
            "size_bytes": len(encoded),
            "sha256": self._sha256(validated.path),
        }

    def replace_text_current(
        self,
        *,
        path: str,
        replacements: list[dict[str, Any]],
        control_mode: ControlMode,
    ) -> dict[str, Any]:
        target = self.resolver.resolve(path, control_mode, for_write=True)
        if not target.path.exists():
            raise self._not_found()
        if not target.path.is_file():
            raise self._wrong_type("The replace target is not a file.")
        return self.replace_text(
            path=path,
            expected_sha256=self._sha256(target.path),
            replacements=replacements,
            control_mode=control_mode,
        )

    def _atomic_write(
        self,
        target: ResolvedEngineeringPath,
        content: bytes,
        *,
        expected_sha256: str | None,
        expect_absent: bool,
    ) -> None:
        temporary: Path | None = None
        original_mode: int | None = None
        if target.path.exists():
            original_mode = stat.S_IMODE(target.path.stat().st_mode)
        try:
            with tempfile.NamedTemporaryFile(
                "wb",
                dir=target.path.parent,
                prefix=f".{target.path.name}.",
                suffix=".tmp",
                delete=False,
            ) as handle:
                temporary = Path(handle.name)
                handle.write(content)
                handle.flush()
                os.fsync(handle.fileno())
            if original_mode is not None:
                os.chmod(temporary, original_mode)
            self.resolver.resolve(
                temporary.relative_to(target.root).as_posix(),
                target.control_mode,
                for_write=True,
            )
            self.resolver.revalidate(target, for_write=True)
            if expect_absent:
                if target.path.exists():
                    raise HubRuntimeError(
                        HUB_ENGINEERING_FILE_EXISTS,
                        "The target appeared before the atomic write.",
                    )
            elif expected_sha256 is not None:
                self._check_hash(target.path, expected_sha256)
            os.replace(temporary, target.path)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    def _check_write_size(self, encoded: bytes) -> None:
        if len(encoded) > self.config.max_write_bytes:
            raise HubRuntimeError(
                HUB_ENGINEERING_WRITE_LIMIT_EXCEEDED,
                "The text write exceeded the configured size limit.",
            )

    @staticmethod
    def _check_hash(path: Path, expected_sha256: str) -> None:
        if not path.exists() or not path.is_file():
            raise HubRuntimeError(
                HUB_ENGINEERING_HASH_MISMATCH,
                "The file disappeared or changed type since it was read.",
            )
        actual = EngineeringFileService._sha256(path)
        if actual != expected_sha256.casefold():
            raise HubRuntimeError(
                HUB_ENGINEERING_HASH_MISMATCH,
                "The file changed since it was read.",
                details={"actual_sha256": actual},
            )

    @staticmethod
    def _sha256(path: Path) -> str:
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(64 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()

    @staticmethod
    def _contains_nul(path: Path) -> bool:
        with path.open("rb") as handle:
            return b"\x00" in handle.read(8192)

    @staticmethod
    def _directory_entry(path: Path, root: Path) -> dict[str, Any]:
        reparse = EngineeringScopeResolver._is_reparse_point(path)
        if reparse:
            kind = "reparse_point"
        elif path.is_dir():
            kind = "directory"
        elif path.is_file():
            kind = "file"
        else:
            kind = "other"
        return {
            "name": path.name,
            "path": path.relative_to(root).as_posix(),
            "kind": kind,
            "size_bytes": (
                path.stat().st_size if kind == "file" else None
            ),
        }

    @staticmethod
    def _not_found(
        message: str = "The requested engineering path does not exist.",
    ) -> HubRuntimeError:
        return HubRuntimeError(HUB_ENGINEERING_PATH_NOT_FOUND, message)

    @staticmethod
    def _wrong_type(message: str) -> HubRuntimeError:
        return HubRuntimeError(HUB_ENGINEERING_PATH_TYPE_INVALID, message)
