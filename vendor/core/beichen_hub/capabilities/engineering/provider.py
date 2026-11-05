from __future__ import annotations

from typing import Any

from ...contracts import (
    CapabilityDefinition,
    CapabilityFailurePolicy,
    CapabilitySideEffect,
    ControlMode,
)
from ..provider import CapabilityRegistration, ToolExecutionContext
from .commands import EngineeringCommandService
from .config import (
    EngineeringConfig,
    EngineeringConfigStore,
)
from .filesystem import EngineeringFileService
from .policy import SensitiveEngineeringWriteGuard
from .process import ControlledProcessRunner
from .scope import EngineeringScopeResolver
from .search import EngineeringSearchService
from .test_profiles import EngineeringTestService


_OBJECT_OUTPUT_SCHEMA = {"type": "object"}
_PATH_PROPERTY = {"type": "string", "minLength": 1, "maxLength": 4096}


def _model_file_result(result: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in result.items() if key != "sha256"}


class _ListDirectoryHandler:
    def __init__(self, service: EngineeringFileService) -> None:
        self.service = service

    def execute(
        self,
        arguments: dict[str, Any],
        context: ToolExecutionContext,
    ) -> Any:
        return self.service.list_directory(
            path=str(arguments.get("path", ".")),
            offset=int(arguments.get("offset", 0)),
            limit=int(arguments.get("limit", 100)),
            control_mode=context.control_mode,
        )


class _ReadTextHandler:
    def __init__(self, service: EngineeringFileService) -> None:
        self.service = service

    def execute(
        self,
        arguments: dict[str, Any],
        context: ToolExecutionContext,
    ) -> Any:
        return _model_file_result(self.service.read_text(
            path=str(arguments["path"]),
            start_line=int(arguments.get("start_line", 1)),
            max_lines=int(arguments.get("max_lines", 500)),
            control_mode=context.control_mode,
        ))


class _WriteTextHandler:
    def __init__(self, service: EngineeringFileService) -> None:
        self.service = service

    def execute(
        self,
        arguments: dict[str, Any],
        context: ToolExecutionContext,
    ) -> Any:
        return _model_file_result(self.service.write_text_current(
            path=str(arguments["path"]),
            content=str(arguments["content"]),
            create_parents=bool(arguments.get("create_parents", False)),
            control_mode=context.control_mode,
        ))


class _ReplaceTextHandler:
    def __init__(self, service: EngineeringFileService) -> None:
        self.service = service

    def execute(
        self,
        arguments: dict[str, Any],
        context: ToolExecutionContext,
    ) -> Any:
        return _model_file_result(self.service.replace_text_current(
            path=str(arguments["path"]),
            replacements=list(arguments["replacements"]),
            control_mode=context.control_mode,
        ))


class _SearchPathsHandler:
    def __init__(self, service: EngineeringSearchService) -> None:
        self.service = service

    def execute(
        self,
        arguments: dict[str, Any],
        context: ToolExecutionContext,
    ) -> Any:
        return self.service.search_paths(
            root=str(arguments.get("root", ".")),
            pattern=str(arguments["pattern"]),
            kind=str(arguments.get("kind", "any")),
            limit=int(arguments.get("limit", 200)),
            control_mode=context.control_mode,
        )


class _SearchTextHandler:
    def __init__(self, service: EngineeringSearchService) -> None:
        self.service = service

    def execute(
        self,
        arguments: dict[str, Any],
        context: ToolExecutionContext,
    ) -> Any:
        return self.service.search_text(
            root=str(arguments.get("root", ".")),
            text=str(arguments["text"]),
            case_sensitive=bool(arguments.get("case_sensitive", True)),
            file_globs=list(arguments.get("file_globs", ["**/*"])),
            limit=int(arguments.get("limit", 200)),
            control_mode=context.control_mode,
        )


class _CommandHandler:
    def __init__(self, service: EngineeringCommandService) -> None:
        self.service = service

    def execute(
        self,
        arguments: dict[str, Any],
        context: ToolExecutionContext,
    ) -> Any:
        return self.service.run(
            str(arguments["command_profile"]),
            dict(arguments.get("parameters", {})),
            context,
        )


class _TestHandler:
    def __init__(self, service: EngineeringTestService) -> None:
        self.service = service

    def execute(
        self,
        arguments: dict[str, Any],
        context: ToolExecutionContext,
    ) -> Any:
        return self.service.run(
            str(arguments["test_profile"]),
            dict(arguments.get("parameters", {})),
            context,
        )


class EngineeringCapabilityProvider:
    provider_id = "beichen.engineering"

    def __init__(
        self,
        *,
        config: EngineeringConfig | None = None,
        config_dir: str | None = None,
        project_root: str | None = None,
        workspace_root: str | None = None,
    ) -> None:
        self.config = config or EngineeringConfigStore(config_dir).load()
        self.resolver = EngineeringScopeResolver(
            self.config,
            project_root=project_root,
            workspace_root=workspace_root,
        )
        self.files = EngineeringFileService(self.resolver, self.config)
        self.search = EngineeringSearchService(self.resolver, self.config)
        self.runner = ControlledProcessRunner(self.config)
        self.commands = EngineeringCommandService(
            self.resolver,
            self.runner,
            self.config,
        )
        self.tests = EngineeringTestService(
            self.resolver,
            self.runner,
            self.config,
        )
        self.sensitive_write_guard = SensitiveEngineeringWriteGuard(
            self.resolver
        )

    def load(self) -> tuple[CapabilityRegistration, ...]:
        file_modes = (ControlMode.WORKSPACE, ControlMode.PROJECT)
        project_mode = (ControlMode.PROJECT,)
        return (
            CapabilityRegistration(
                definition=CapabilityDefinition(
                    capability_id="engineering.fs.list_directory",
                    llm_name="engineering_fs_list_directory",
                    description=(
                        "列出当前工程根目录内的目录内容，采用稳定排序和明确分页。"
                    ),
                    input_schema={
                        "type": "object",
                        "properties": {
                            "path": _PATH_PROPERTY,
                            "offset": {
                                "type": "integer",
                                "minimum": 0,
                            },
                            "limit": {
                                "type": "integer",
                                "minimum": 1,
                                "maximum": 10000,
                            },
                        },
                        "additionalProperties": False,
                    },
                    output_schema=_OBJECT_OUTPUT_SCHEMA,
                    strict=False,
                    side_effect=CapabilitySideEffect.READ,
                    allowed_control_modes=file_modes,
                ),
                handler=_ListDirectoryHandler(self.files),
            ),
            CapabilityRegistration(
                definition=CapabilityDefinition(
                    capability_id="engineering.fs.read_text",
                    llm_name="engineering_fs_read_text",
                    description=(
                        "读取当前工程根目录内的 UTF-8 文本。"
                    ),
                    input_schema={
                        "type": "object",
                        "properties": {
                            "path": _PATH_PROPERTY,
                            "start_line": {
                                "type": "integer",
                                "minimum": 1,
                            },
                            "max_lines": {
                                "type": "integer",
                                "minimum": 1,
                                "maximum": 10000,
                            },
                        },
                        "required": ["path"],
                        "additionalProperties": False,
                    },
                    output_schema=_OBJECT_OUTPUT_SCHEMA,
                    strict=False,
                    side_effect=CapabilitySideEffect.READ,
                    allowed_control_modes=file_modes,
                ),
                handler=_ReadTextHandler(self.files),
            ),
            CapabilityRegistration(
                definition=CapabilityDefinition(
                    capability_id="engineering.fs.search_paths",
                    llm_name="engineering_fs_search_paths",
                    description=(
                        "在当前工程根目录内按相对 glob 确定性查找文件或目录。"
                    ),
                    input_schema={
                        "type": "object",
                        "properties": {
                            "root": _PATH_PROPERTY,
                            "pattern": {
                                "type": "string",
                                "minLength": 1,
                                "maxLength": 1024,
                            },
                            "kind": {
                                "type": "string",
                                "enum": ["any", "file", "directory"],
                            },
                            "limit": {
                                "type": "integer",
                                "minimum": 1,
                                "maximum": 10000,
                            },
                        },
                        "required": ["pattern"],
                        "additionalProperties": False,
                    },
                    output_schema=_OBJECT_OUTPUT_SCHEMA,
                    strict=False,
                    side_effect=CapabilitySideEffect.READ,
                    allowed_control_modes=file_modes,
                ),
                handler=_SearchPathsHandler(self.search),
            ),
            CapabilityRegistration(
                definition=CapabilityDefinition(
                    capability_id="engineering.fs.search_text",
                    llm_name="engineering_fs_search_text",
                    description=(
                        "按字面文本搜索 UTF-8 工程文件，采用稳定排序和明确结果上限。"
                    ),
                    input_schema={
                        "type": "object",
                        "properties": {
                            "root": _PATH_PROPERTY,
                            "text": {
                                "type": "string",
                                "minLength": 1,
                                "maxLength": 4096,
                            },
                            "case_sensitive": {"type": "boolean"},
                            "file_globs": {
                                "type": "array",
                                "items": {
                                    "type": "string",
                                    "minLength": 1,
                                    "maxLength": 1024,
                                },
                                "maxItems": 50,
                            },
                            "limit": {
                                "type": "integer",
                                "minimum": 1,
                                "maximum": 10000,
                            },
                        },
                        "required": ["text"],
                        "additionalProperties": False,
                    },
                    output_schema=_OBJECT_OUTPUT_SCHEMA,
                    strict=False,
                    side_effect=CapabilitySideEffect.READ,
                    allowed_control_modes=file_modes,
                ),
                handler=_SearchTextHandler(self.search),
            ),
            CapabilityRegistration(
                definition=CapabilityDefinition(
                    capability_id="engineering.fs.write_text",
                    llm_name="engineering_fs_write_text",
                    canonical_action_ref="workspace.write",
                    description=(
                        "新建或原子覆盖 UTF-8 文件；覆盖前由宿主绑定现有文件的当前状态。"
                    ),
                    input_schema={
                        "type": "object",
                        "properties": {
                            "path": _PATH_PROPERTY,
                            "content": {"type": "string"},
                            "create_parents": {"type": "boolean"},
                        },
                        "required": ["path", "content"],
                        "additionalProperties": False,
                    },
                    output_schema=_OBJECT_OUTPUT_SCHEMA,
                    strict=False,
                    side_effect=CapabilitySideEffect.WRITE,
                    allowed_control_modes=file_modes,
                ),
                handler=_WriteTextHandler(self.files),
                guard=self.sensitive_write_guard,
            ),
            CapabilityRegistration(
                definition=CapabilityDefinition(
                    capability_id="engineering.fs.replace_text",
                    llm_name="engineering_fs_replace_text",
                    canonical_action_ref="workspace.write",
                    description=(
                        "精确替换文本并原子保存；宿主先绑定当前文件，再核验每项预期匹配次数。"
                    ),
                    input_schema={
                        "type": "object",
                        "properties": {
                            "path": _PATH_PROPERTY,
                            "replacements": {
                                "type": "array",
                                "minItems": 1,
                                "maxItems": 100,
                                "items": {
                                    "type": "object",
                                    "properties": {
                                        "old": {
                                            "type": "string",
                                            "minLength": 1,
                                        },
                                        "new": {"type": "string"},
                                        "expected_count": {
                                            "type": "integer",
                                            "minimum": 1,
                                        },
                                    },
                                    "required": [
                                        "old",
                                        "new",
                                        "expected_count",
                                    ],
                                    "additionalProperties": False,
                                },
                            },
                        },
                        "required": [
                            "path",
                            "replacements",
                        ],
                        "additionalProperties": False,
                    },
                    output_schema=_OBJECT_OUTPUT_SCHEMA,
                    strict=False,
                    side_effect=CapabilitySideEffect.WRITE,
                    allowed_control_modes=file_modes,
                ),
                handler=_ReplaceTextHandler(self.files),
                guard=self.sensitive_write_guard,
            ),
            CapabilityRegistration(
                definition=CapabilityDefinition(
                    capability_id="engineering.command.run",
                    llm_name="engineering_command_run",
                    canonical_action_ref="process.control",
                    description=(
                        "不经过 shell 执行一个只读 Git 命令配置，仅支持 git_status、git_diff、git_log、git_show。"
                    ),
                    input_schema=self._command_schema(),
                    output_schema=_OBJECT_OUTPUT_SCHEMA,
                    strict=False,
                    side_effect=CapabilitySideEffect.PROCESS,
                    failure_policy=CapabilityFailurePolicy.STOP,
                    timeout_seconds=(
                        self.config.command_timeout_seconds + 10
                    ),
                    allowed_control_modes=project_mode,
                ),
                handler=_CommandHandler(self.commands),
            ),
            CapabilityRegistration(
                definition=CapabilityDefinition(
                    capability_id="engineering.test.run",
                    llm_name="engineering_test_run",
                    canonical_action_ref="process.control",
                    description=(
                        "不经过 shell 执行受控测试配置：pytest、ruff、mypy、compileall 或 full。测试可能创建工程缓存。"
                    ),
                    input_schema=self._test_schema(),
                    output_schema=_OBJECT_OUTPUT_SCHEMA,
                    strict=False,
                    side_effect=CapabilitySideEffect.PROCESS,
                    failure_policy=CapabilityFailurePolicy.STOP,
                    timeout_seconds=(
                        self.config.full_test_timeout_seconds + 10
                    ),
                    allowed_control_modes=project_mode,
                ),
                handler=_TestHandler(self.tests),
            ),
        )

    @staticmethod
    def _command_schema() -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "command_profile": {
                    "type": "string",
                    "enum": [
                        "git_status",
                        "git_diff",
                        "git_log",
                        "git_show",
                    ],
                },
                "parameters": {
                    "type": "object",
                    "properties": {
                        "include_untracked": {"type": "boolean"},
                        "staged": {"type": "boolean"},
                        "context_lines": {
                            "type": "integer",
                            "minimum": 0,
                            "maximum": 20,
                        },
                        "revision": {
                            "type": "string",
                            "minLength": 1,
                            "maxLength": 128,
                        },
                        "paths": {
                            "type": "array",
                            "items": _PATH_PROPERTY,
                            "maxItems": 100,
                        },
                        "max_count": {
                            "type": "integer",
                            "minimum": 1,
                            "maximum": 100,
                        },
                        "path": _PATH_PROPERTY,
                    },
                    "additionalProperties": False,
                },
            },
            "required": ["command_profile"],
            "additionalProperties": False,
        }

    @staticmethod
    def _test_schema() -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "test_profile": {
                    "type": "string",
                    "enum": [
                        "pytest",
                        "ruff",
                        "mypy",
                        "compileall",
                        "full",
                    ],
                },
                "parameters": {
                    "type": "object",
                    "properties": {
                        "targets": {
                            "type": "array",
                            "items": _PATH_PROPERTY,
                            "maxItems": 100,
                        },
                        "max_failures": {
                            "type": "integer",
                            "minimum": 1,
                            "maximum": 100,
                        },
                        "stop_on_failure": {"type": "boolean"},
                    },
                    "additionalProperties": False,
                },
            },
            "required": ["test_profile"],
            "additionalProperties": False,
        }
