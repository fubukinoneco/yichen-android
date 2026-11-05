"""Exact Android 0.1.73 media ability pin, independent of current tool schemas."""
from core.beichen_hub.contracts import (AbilityProtocol, ProtocolBinding, ProtocolDisclosure,
    ProtocolInterfaceKind, ProtocolInterfaceRef, ProtocolNode, ProtocolNodeType)


def historical_multimedia_protocols():
    request = {"type": "object", "properties": {
        "action": {"type": "string", "enum": ["navigate", "inspect"]},
        "branch": {"type": "string", "enum": ["video_detailed", "video_brief", "audio_detailed", "audio_brief"]},
        "source_ref": {"type": "string", "pattern": "^media_[0-9a-f]{32}$"},
        "url": {"type": "string", "minLength": 1, "maxLength": 4096},
        "path": {"type": "string", "minLength": 1, "maxLength": 512,
            "description": "当前Run附件uploads/引用、已有workfolder:文件引用或当前Run android-resource-引用；不接受手机原路径"}},
        "required": ["action"], "additionalProperties": False}
    return (AbilityProtocol(protocol_id="beichen.multimedia.read", protocol_name="音视频研究和阅读", version="1.0.0",
        description="四分支：视频详细解读、视频简要阅读、音频详细解读、音频简要阅读。先invoke本能力request={action:'navigate',branch:'video_detailed'}一次取得完整工具指导；字幕优先确定性准备材料，原harness研究/回答，默认文字，可选现行制图。",
        disclosure=ProtocolDisclosure.CORE, entry_node="navigate",
        nodes=[ProtocolNode(node_id="navigate", node_type=ProtocolNodeType.TOOL, title="完整导航与材料工具指导",
            interface_ref=ProtocolInterfaceRef(kind=ProtocolInterfaceKind.TOOL, ref_id="beichen.multimedia.inspect"),
            metadata={"tool_argument_bindings": {"request": {"context_key": "request"}}}),
            ProtocolNode(node_id="output", node_type=ProtocolNodeType.OUTPUT, title="返回完整阅读方法")],
        bindings=[ProtocolBinding(from_node="navigate", to_node="output")],
        when_to_use="用户明确交给北辰研究或阅读音视频；已注册方法优先，不另建总结agent。",
        when_not_to_use="普通短问答、非音视频或无访问权的来源；不因上传自动启动。",
        output_contract="一次完整导航、四个标准材料工具定义与真实D2；不生成任务、不启动模型；后续沿当前Run阅读研究。",
        repair_notes="精读当前能力与依赖工具inspect再invoke导航，读能力不自动授权子工具。四分支均使用相同材料管线；按next_index/next_start_ms覆盖范围，抽样不冒充全片。URL格式/登录/JS/codec缺口如实报告。",
        tags=["android", "media", "reading"], metadata={"publication": "android_multimedia_v1", "model_calls": False,
            "input_schema": {"type": "object", "properties": {"request": request},
                "required": ["request"], "additionalProperties": False}, "default_output": "text"}),)
