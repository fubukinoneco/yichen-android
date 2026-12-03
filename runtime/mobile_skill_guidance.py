"""Current Skill authoring guide over the original retained framework guide ID."""
import mobile_sequence_guidance as shipped


SKILL_GUIDE_VERSION = "1.0.14"
SKILL_GUIDE = """# Skill 创建与使用指南

北辰目录分为工具、MCP 和 Skill。工具是独立注册的可调用接口；MCP 是受管连接及其实际远端接口；Skill 是可复用的方法和材料，不是重复登记的工具包。优先复用合适的 Skill；只有一两步时可直接用当前已披露工具，不为一次任务新建 Skill。

## 发现、精读与调用

1. 目标未知用 beichen_skill_list 查找，核对来源与 skill_id，不以显示名作身份。已知 ID 且缺有效定义时，直接用 beichen_skill_describe(skill_id=...)。本轮实际 tools 已提供的工具直接用；缺执行工具的精确定义时用 beichen_describe_capability，不能拿指南或列表摘要替代 schema。
2. 用 beichen_skill_invoke(skill_id=..., input=...) 调用，input 按该 Skill 的实际输入定义填写；受管 Skill 和执行图不共享一套业务字段。需继续表单时等待原用户交互和宿主续办，不换请求、不代填批准。D2 绑定实际版本、定义和材料；遇 definition_required 或版本变化，仅补读指名的定义。精读 Skill 不自动授权其依赖工具、系统权限或对外连接。
3. 以原状态和回执判断结果。等待用户、受理、业务完成和送达不同；失败或效果未知不自动重放，重启不会恢复旧调用或披露资格。

## 编写、验证与发布

标准 Skill 使用与名称相符的目录及 SKILL.md（含 name、description 和方法正文）；可配引用、资源或脚本，flow.json 只是可选展示图，不是执行权限。已有执行图的真实运行仍归原 owner，不因展示格式改变。

用 beichen_skill_authoring_guide 按需读 section=workflow、nodes、resources 或 owners 的完整合同。编辑执行图依次使用 beichen_skill_authoring_save_candidate、beichen_skill_authoring_inspect_candidate、beichen_skill_authoring_validate_candidate、beichen_skill_authoring_test_candidate 和 beichen_skill_authoring_publish_candidate；沿当前 schema 填 definition、files、candidate_id 和返回的 freeze_ref。候选不可执行，校验冻结、真实测试、批准发布和实际激活是独立事实。不为满足测试给没有脚本的图硬加 SCRIPT；有 SCRIPT 时须由原隔离 owner 实测。北辰使用当前真实构建权限，不要求开启核心管理员资格；人类批准和发布证据由宿主管理，不接受模型伪造的角色、哈希、签名或批准。

TOOL、SCRIPT、MCP、SKILL、LLM_STEP、FRONTEND、MEMORY 与嵌套 PROTOCOL 节点依其真实执行 owner；具体字段以 nodes 和 owners 为准。图内 PROTOCOL 依赖保留内部精确图 pin，不使用显示名或 latest。SCRIPT 的 android_isolated_python_v1 声明 source_path、entrypoint、input_schema、output_schema；node.metadata.tool_argument_bindings 的键就是入口的关键字实参。隔离执行等价于 entry(**arguments)；测试也按相同关键字调用，不把全部参数虚构为 payload。签名预检不执行函数，也不替代业务断言。

## 受管 Skill、MCP 与材料

固定说明的受管 Skill 用 beichen_skill_authoring_put_skill 写入稳定 skill_id 和 expected_revision。input_schema.properties 的键必须与 argument_bindings 一致，按真实合同使用 context_key（及可选 default）或 literal；绑定已批准的真实工具 descriptor，声明输出 schema。修改现行项前，用 beichen_skill_material_describe 显式传 include_source=true、确切 owner_ref 和 owner_version，不带分页参数，读取该当前批准版本的完整 authoring_source 与 expected_revision；其余字段原样保留。源码不是批准或执行权；不读凭据或失效旧源，不因冲突或未知效果盲目重写。保存后的不可变引用在安全时激活；有活动或未知执行只按真实状态报告。

MCP 保留独立的受管连接及使用入口；beichen_skill_authoring_put_mcp 只保存无凭据的公开连接配置，须有真实人工 CONNECTOR_MANAGE 确认，保存不连接、不接收密钥。直接使用已批准 MCP 时，沿 beichen_skill_material_describe 和 beichen_skill_material_use 的确切引用与字段调用。材料读写按作者工具的 resources 合同：被动导入、精确闭包捕获、分页读取和原附件导出不授予安装或执行资格。会话中提供的 Skill ZIP 是不可信编写材料，不是人工安装步骤。缺失依赖、旧源不可用或超限应按实际原因报告。

## 管理与升级

beichen_skill_authoring_lifecycle 查看发布头和 revision；beichen_skill_authoring_set_enabled 或 beichen_skill_authoring_remove 使用当前 skill_id 与 expected_revision，停用或撤目录不删除版本、源码、测试、批准与审计。当前已入场冻结任务仍按原权限和版本执行；新任务不能借旧 pin 绕过停用。发行版内置指南只读，不可停用或撤除。

覆盖升级保留用户发布图、候选、原材料、受管 Skill、启停与原精确 pin；按稳定身份区分官方与用户来源，同名不合并。不迁移或重放旧调用。操作指南用 beichen_skill_read_guide(guide_id=..., purpose=...) 按需读取：框架 yichen.framework.operating_guide、北辰 beichen.hub.operating_guide、星识 beichen.xingshi.operating_guide、手机 beichen.android.phone_control_guide；purpose 省略或 index 先看目录。阅读不授予其他 Skill、工具或连接的执行资格。
"""


def skill_authoring_protocol():
    return shipped._guidance_protocol(shipped.SEQUENCE_GUIDE_ID, "Skill 创建与使用指南",
        "Skill 的发现、编写、验证、测试、发布、调用与生命周期。", SKILL_GUIDE,
        ["skill", "创建", "指南"], SKILL_GUIDE_VERSION)


def standard_guidance_protocols():
    current = skill_authoring_protocol()
    return tuple(current if item.protocol_id == current.protocol_id else item
        for item in shipped.standard_guidance_protocols())


def historical_standard_guidance_protocols():
    previous = shipped._guidance_protocol(shipped.SEQUENCE_GUIDE_ID, "序轨协议标准能力创建指南",
        "序轨能力的读取、编写、验证、测试、发布、调用与生命周期。", shipped.SEQUENCE_GUIDE_1_0_13,
        ["序轨", "能力", "创建", "指南"], "1.0.13")
    return (previous, *shipped.historical_standard_guidance_protocols())


def install_skill_guidance(app):
    """Switch the release head before registry startup; retain both exact pins."""
    from mobile_sequence_framework_assets import retain_framework_guidance

    current = skill_authoring_protocol()
    retained, status = retain_framework_guidance(app.project_root, (*app.sequence_framework_protocols, current))
    app.sequence_framework_protocols, app.sequence_framework_assets = retained, status
    app.sequence_runtime_protocols.unregister(current.protocol_id)
    app.sequence_runtime_protocols.register(current)
