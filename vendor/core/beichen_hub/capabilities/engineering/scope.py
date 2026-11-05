from __future__ import annotations

import fnmatch
import os
from dataclasses import dataclass
from pathlib import Path, PurePosixPath, PureWindowsPath

from ...contracts import ControlMode
from ...errors import (
    HUB_CAPABILITY_CONTROL_MODE_UNSUPPORTED,
    HUB_ENGINEERING_BINARY_FILE_DENIED,
    HUB_ENGINEERING_MANAGED_STATE_DENIED,
    HUB_ENGINEERING_PATH_INVALID,
    HUB_ENGINEERING_PATH_OUTSIDE_ROOT,
    HUB_ENGINEERING_REPARSE_POINT_DENIED,
    HubRuntimeError,
)
from .config import EngineeringConfig, default_project_root


@dataclass(frozen=True, slots=True)
class ResolvedEngineeringPath:
    root: Path
    path: Path
    relative_path: str
    control_mode: ControlMode


class EngineeringScopeResolver:
    def __init__(
        self,
        config: EngineeringConfig,
        *,
        project_root: str | Path | None = None,
        workspace_root: str | Path | None = None,
    ) -> None:
        self.config = config
        self.project_root = Path(
            project_root or default_project_root()
        ).resolve()
        if not self.project_root.exists() or not self.project_root.is_dir():
            raise HubRuntimeError(
                HUB_ENGINEERING_PATH_INVALID,
                "The engineering project root must be an existing directory.",
            )
        self.workspace_root = Path(
            workspace_root
            or self.project_root / config.workspace_directory
        ).resolve()
        self._assert_within(self.workspace_root, self.project_root)

    def ensure_workspace(self) -> None:
        self.workspace_root.mkdir(parents=True, exist_ok=True)
        self._validate_existing_chain(
            self.workspace_root,
            self.project_root,
        )

    def active_root(self, control_mode: ControlMode) -> Path:
        if control_mode == ControlMode.WORKSPACE:
            self.ensure_workspace()
            return self.workspace_root
        if control_mode == ControlMode.PROJECT:
            return self.project_root
        raise HubRuntimeError(
            HUB_CAPABILITY_CONTROL_MODE_UNSUPPORTED,
            "Full-system engineering access is not available.",
        )

    def resolve(
        self,
        relative_path: str,
        control_mode: ControlMode,
        *,
        for_write: bool = False,
    ) -> ResolvedEngineeringPath:
        normalized = self._normalize_relative(relative_path)
        root = self.active_root(control_mode)
        lexical = root.joinpath(*PurePosixPath(normalized).parts)
        self._validate_existing_chain(lexical, root)
        resolved = lexical.resolve(strict=False)
        self._assert_within(resolved, root)
        relative = resolved.relative_to(root).as_posix()
        if relative == ".":
            relative = "."
        if for_write:
            self._validate_write_boundary(
                resolved,
                relative,
                control_mode,
            )
        else:
            self._validate_read_boundary(
                resolved,
                relative,
                control_mode,
            )
        return ResolvedEngineeringPath(
            root=root,
            path=resolved,
            relative_path=relative,
            control_mode=control_mode,
        )

    def revalidate(
        self,
        resolved_path: ResolvedEngineeringPath,
        *,
        for_write: bool = False,
    ) -> ResolvedEngineeringPath:
        return self.resolve(
            resolved_path.relative_path,
            resolved_path.control_mode,
            for_write=for_write,
        )

    def is_sensitive_write(self, relative_path: str) -> bool:
        normalized = relative_path.replace("\\", "/").casefold()
        path = PurePosixPath(normalized)
        for pattern in self.config.sensitive_write_globs:
            folded = pattern.casefold()
            basename_pattern = (
                folded[3:] if folded.startswith("**/") else folded
            )
            if (
                path.match(folded)
                or fnmatch.fnmatchcase(normalized, folded)
                or fnmatch.fnmatchcase(path.name, basename_pattern)
            ):
                return True
        return False

    def is_default_excluded(self, name: str) -> bool:
        folded = name.casefold()
        return any(
            folded == item.casefold()
            for item in self.config.excluded_directory_names
        )

    @staticmethod
    def _normalize_relative(relative_path: str) -> str:
        if not isinstance(relative_path, str):
            raise HubRuntimeError(
                HUB_ENGINEERING_PATH_INVALID,
                "Engineering paths must be strings.",
            )
        value = relative_path.strip()
        if not value:
            value = "."
        if "\x00" in value:
            raise HubRuntimeError(
                HUB_ENGINEERING_PATH_INVALID,
                "Engineering paths cannot contain NUL characters.",
            )
        windows = PureWindowsPath(value)
        posix = PurePosixPath(value.replace("\\", "/"))
        if (
            windows.is_absolute()
            or windows.drive
            or windows.root
            or posix.is_absolute()
            or value.startswith(("\\\\", "//"))
            or ":" in value
        ):
            raise HubRuntimeError(
                HUB_ENGINEERING_PATH_INVALID,
                "Engineering paths must be relative to the active root.",
            )
        parts = posix.parts
        if any(part == ".." for part in parts):
            raise HubRuntimeError(
                HUB_ENGINEERING_PATH_INVALID,
                "Parent path traversal is not allowed.",
            )
        normalized = PurePosixPath(*(
            part for part in parts if part not in {"", "."}
        )).as_posix()
        return normalized or "."

    def _validate_write_boundary(
        self,
        path: Path,
        relative: str,
        control_mode: ControlMode,
    ) -> None:
        parts = [part.casefold() for part in PurePosixPath(relative).parts]
        if ".git" in parts:
            raise HubRuntimeError(
                HUB_ENGINEERING_MANAGED_STATE_DENIED,
                "The .git directory is read-only to engineering tools.",
            )
        if control_mode != ControlMode.PROJECT:
            return
        managed = self.resolve(
            self.config.managed_state_directory,
            ControlMode.PROJECT,
        ).path
        if not self._is_within(path, managed):
            return
        if self._is_within(path, self.workspace_root):
            return
        raise HubRuntimeError(
            HUB_ENGINEERING_MANAGED_STATE_DENIED,
            "System-managed Beichen runtime state cannot be edited directly.",
        )

    def _validate_read_boundary(
        self,
        path: Path,
        relative: str,
        control_mode: ControlMode,
    ) -> None:
        if control_mode != ControlMode.PROJECT:
            return
        managed = self.resolve(
            self.config.managed_state_directory,
            ControlMode.PROJECT,
            for_write=False,
        ).path if relative != self.config.managed_state_directory else path
        if not self._is_within(path, managed):
            return
        name = path.name.casefold()
        if (
            ".sqlite" in name
            or name.endswith((".db", ".db-wal", ".db-shm"))
        ):
            raise HubRuntimeError(
                HUB_ENGINEERING_BINARY_FILE_DENIED,
                "SQLite runtime databases are not ordinary text files.",
            )

    @classmethod
    def _validate_existing_chain(cls, path: Path, root: Path) -> None:
        cls._assert_within(path.resolve(strict=False), root)
        current = root
        try:
            relative_parts = path.relative_to(root).parts
        except ValueError as exc:
            raise HubRuntimeError(
                HUB_ENGINEERING_PATH_OUTSIDE_ROOT,
                "The engineering path escaped its active root.",
            ) from exc
        for part in relative_parts:
            current = current / part
            if not current.exists() and not current.is_symlink():
                continue
            if cls._is_reparse_point(current):
                raise HubRuntimeError(
                    HUB_ENGINEERING_REPARSE_POINT_DENIED,
                    "Symbolic links and junctions are not traversed.",
                )

    @staticmethod
    def _is_reparse_point(path: Path) -> bool:
        is_junction = getattr(os.path, "isjunction", None)
        return path.is_symlink() or bool(
            is_junction is not None and is_junction(path)
        )

    @classmethod
    def _assert_within(cls, path: Path, root: Path) -> None:
        if not cls._is_within(path, root):
            raise HubRuntimeError(
                HUB_ENGINEERING_PATH_OUTSIDE_ROOT,
                "The engineering path escaped its active root.",
            )

    @staticmethod
    def _is_within(path: Path, root: Path) -> bool:
        try:
            common = os.path.commonpath(
                [
                    os.path.normcase(str(path)),
                    os.path.normcase(str(root)),
                ]
            )
        except ValueError:
            return False
        return common == os.path.normcase(str(root))
