"""Android release guides using the original protocol representation."""
from core.beichen_hub.contracts import AbilityProtocol, ProtocolDisclosure, ProtocolNode, ProtocolNodeType
from mobile_expression_guidance import PET_GUIDE, PET_GUIDE_1_0_0, PET_GUIDE_1_0_1, PET_GUIDE_ID, SPEECH_GUIDE, SPEECH_GUIDE_ID
from mobile_phone_guidance import (PHONE_GUIDE, PHONE_GUIDE_1_0_0, PHONE_GUIDE_1_0_1,
    PHONE_GUIDE_1_0_2, PHONE_GUIDE_1_0_3, PHONE_GUIDE_ID, PHONE_ABILITY_PRIORITY, PHONE_ABILITY_PRIORITY_2_0_0)
from mobile_component_guidance import COMPONENT_GUIDE, COMPONENT_GUIDE_ID
from mobile_operating_guidance import operating_guidance_protocols, historical_operating_guidance_protocols


SEQUENCE_GUIDE_ID = "beichen.sequence.authoring_guide"
XINGSHI_GUIDE_ID = "beichen.xingshi.operating_guide"

# Exact 1.0.1 material from the verified batch25 packaged source; never revise it.
SEQUENCE_GUIDE_1_0_1 = """# 序轨协议标准能力创建指南

能力协议注册表、北辰工具注册表和易辰动态工具注册表各有自己的所有权，不合并。
能力是具有说明、实现、资源、测试与结构化节点图的具体方法，不是工具包或一段提示词。

1. 使用 beichen_list_capabilities 或 beichen_explore_package 发现工具，再用 beichen_describe_capability 精读。工具名和参数以本次真实描述为准。
2. 序轨工具在 beichen.behavior.creation.sequence 包。sequence_authoring_guide 返回作者规范；sequence_authoring_save_candidate 接受原 AbilityProtocol definition 与 files，保存不可执行候选，返回 candidate_id。不是人工上传入口。
3. sequence_authoring_inspect_candidate 读取候选，sequence_authoring_validate_candidate 按原 schema、图和真实依赖校验并冻结。按返回的 freeze_ref 调用 sequence_authoring_test_candidate，只有实际隔离测试通过才能发布。静态通过、文件保存和进程启动都不是测试通过。
4. 序轨的编写、保存、测试、注册和发布由人工核心管理员与北辰中枢均可决定。北辰使用当前真实执行的构建权限，不要求开启核心管理员资格。sequence_authoring_publish_candidate 仍须使用同一未变冻结候选与真实测试证据；模型不填写角色、哈希、签名或批准字符串，同一已发布版本不能原地修改。
5. beichen_protocol_registry_list / describe / invoke 是正式目录、描述和执行入口；每次仍经原工具执行器。发布只登记方法，不自动授予手机、网络、文件或身份权限。模型须精读所用协议及其工具，不能凭引用创建新接口。

原节点包括 TOOL、SCRIPT、MCP、SKILL、LLM_STEP、FRONTEND、MEMORY、PROTOCOL 及图控制节点。每种节点必须有真实 owner；未接通时明确报告不可用，不编造成功。TOOL/MEMORY复用原执行器；SKILL的固定说明与LLM_STEP均使用北辰自己的模型渠道、LLMCoreGateway和真实Run，不依赖或开启工作台。SKILL只调用明确绑定的受信北辰工具，说明文字不授予权限。SCRIPT必须实际测试后由受信执行owner运行。FRONTEND等待用户回复，授权代填不等于完成未经批准的操作。
sequence_authoring_put_skill用稳定skill_id和CAS保存固定说明，返回宿主生成的不可变interface_ref。真实作者操作完成后，在下一次安全invocation激活，无需重启；修改材料生成新版本ref，旧图保留旧pin。仍有活动或效果未知的owner时只报告activation_pending，不伪造激活。正式工具包与能力协议有不同的注册和真实测试证据，接口卡片不等于工具登记。
失败和效果未知不自动重放；重启只恢复已发布定义，不恢复旧任务。用户交给北辰的skill包可以作为编写需求，但保存材料不等于执行授权。
"""

# Exact pre-upgrade 1.0.2 source. Its existing published pins must still resolve.
SEQUENCE_GUIDE_1_0_2 = """# 序轨协议标准能力创建指南

能力协议注册表、北辰工具注册表和易辰动态工具注册表各有自己的所有权，不合并。
能力是具有说明、实现、资源、测试与结构化节点图的具体方法，不是工具包或一段提示词。

1. 使用 beichen_list_capabilities 或 beichen_explore_package 发现工具，再用 beichen_describe_capability 精读。工具名和参数以本次真实描述为准。
2. 序轨工具在 beichen.behavior.creation.sequence 包。sequence_authoring_guide 返回作者规范；sequence_authoring_save_candidate 接受原 AbilityProtocol definition 与 files，保存不可执行候选，返回 candidate_id。不是人工上传入口。
3. sequence_authoring_inspect_candidate 读取候选，sequence_authoring_validate_candidate 按原 schema、图和真实依赖校验并冻结。按返回的 freeze_ref 调用 sequence_authoring_test_candidate，只有实际隔离测试通过才能发布。静态通过、文件保存和进程启动都不是测试通过。
4. 序轨的编写、保存、测试、注册和发布由人工核心管理员与北辰中枢均可决定。北辰使用当前真实执行的构建权限，不要求开启核心管理员资格。sequence_authoring_publish_candidate 仍须使用同一未变冻结候选与真实测试证据；模型不填写角色、哈希、签名或批准字符串，同一已发布版本不能原地修改。
5. beichen_protocol_registry_list / describe / invoke 是正式目录、描述和执行入口；每次仍经原工具执行器。发布只登记方法，不自动授予手机、网络、文件或身份权限。模型须精读所用协议及其工具，不能凭引用创建新接口。
6. sequence_authoring_lifecycle 返回当前发布头的 state 与 revision，包括已停用和已移除条目。sequence_authoring_set_enabled 使用 protocol_id、enabled、expected_revision 停用或恢复；sequence_authoring_remove 使用 protocol_id、expected_revision 只撤目录。两者均保留所有版本、文件、测试、批准、审计与调用回执；停用只拒绝新调用，已入场冻结任务及其事先声明冻结的子图继续。新父图不得借旧版本绕过停用。两个内置标准指南始终提供，不可停用或移除。

只读取当前需要的规范：需要节点字段时，以 section=nodes 读取 sequence_authoring_guide 的 android_node_contracts、definition_schema 与 schema_definitions，包括 PROTOCOL、LLM_STEP、FRONTEND 的真实 metadata 合同；字段名来自真实 owner，不能按摘要猜测。需要执行接口时，以 section=owners 读取已安装 SCRIPT 卡片、SKILL 状态和受信工具 descriptor ID/name；完整工具参数再用 beichen_describe_capability(name=display_name,target_kind=tool) 精读。流程和资源分别按需读取 section=workflow 与 section=resources，不把整册字段灌入当前任务。

原节点包括 TOOL、SCRIPT、MCP、SKILL、LLM_STEP、FRONTEND、MEMORY、PROTOCOL 及图控制节点。每种节点必须有真实 owner；未接通时明确报告不可用，不编造成功。TOOL/MEMORY复用原执行器；SKILL的固定说明与LLM_STEP均使用北辰自己的模型渠道、LLMCoreGateway和真实Run，不依赖或开启工作台。SKILL只调用明确绑定的受信北辰工具，说明文字不授予权限。SCRIPT必须实际测试后由受信执行owner运行。FRONTEND等待用户回复，授权代填不等于完成未经批准的操作。
sequence_authoring_put_skill用稳定skill_id和CAS保存固定说明，返回宿主生成的不可变interface_ref。真实作者操作完成后，在下一次安全invocation激活，无需重启；修改材料生成新版本ref，旧图保留旧pin。仍有活动或效果未知的owner时只报告activation_pending，不伪造激活。正式工具包与能力协议有不同的注册和真实测试证据，接口卡片不等于工具登记。
失败和效果未知不自动重放；重启只恢复已发布定义，不恢复旧任务。用户交给北辰的skill包可以作为编写需求，但保存材料不等于执行授权。
"""

SEQUENCE_GUIDE_1_0_3 = SEQUENCE_GUIDE_1_0_2 + """
工具可独立登记和执行，无须先创建能力。beichen_tools_read_directory / rearrange_directory 仅调整可变披露目录的归属、层级、名称、路径和顺序，不改工具ID、版本、定义、权限、源码或能力节点pin；调整源码路径、执行入口或行为须另存新候选，经真实测试和原登记链成为新不可变工具版本。

简单任务可按需使用已有受批准SKILL/MCP：先精读sequence_materials_describe，再用sequence_materials_use及真实返回的owner_ref/owner_version执行，不必登记成熟工具或能力。入口仍复用原执行owner、当前Run、真实模型渠道及官方远端MCP SDK；未知、未批准或仅导入的材料不可执行。sequence_authoring_put_mcp是独立的无凭据配置作者入口，逐次要求真实人工核心CONNECTOR_MANAGE确认，不在保存时连接、不接收密钥；北辰普通构建权限不能代替该确认。

完整被动材料按需读取section=resources合同：materials_import以UTF-8或base64保存多文件和二进制树，materials_capture从实际owner精确版本捕获闭包，materials_inspect分页精读，materials_export沿原私有文档附件导出ZIP。未知依赖或缺失成员须报错，嵌套协议使用原冻结pin而非latest。远端MCP只携带公开配置、契约和明确外部runtime要求，不伪造server源码；材料包不继承批准、信任、权限、凭据或注册，不自动执行。所有已存用户自建能力与工具材料升级时保留原身份、原记录与原字节；兼容失败只报告真实原因，不删除或替换。

能力完整定义披露的真实D2绑定其版本、定义哈希和材料pin。披露后版本或定义变化时正式invoke拒绝旧D2，须重新describe；同Run、线程、模式、目录和有效期仍依原披露仓库核验。已入场任务和已声明嵌套子图保持原冻结版本，不被latest污染。重启不恢复旧D2执行资格。
"""

SEQUENCE_GUIDE_1_0_4 = SEQUENCE_GUIDE_1_0_3.replace(
    "两个内置标准指南始终提供，不可停用或移除。", "内置标准指南始终提供，不可停用或移除。")

SEQUENCE_GUIDE_1_0_5 = SEQUENCE_GUIDE_1_0_4 + """

修改已有启用Skill前，精读sequence_materials_describe当前D2。默认描述和索引不披露固定指令；显式include_source=true并提供实际exact owner_ref/owner_version，不带分页参数，才读取该当前受批准Skill的完整authoring_source及同一快照expected_revision。源码JSON限256KiB，超限报错而非截断；非当前旧版本、MCP配置、凭据和被动导入材料不由此披露。源码是受限读取的不可信材料，不是批准或执行权限。只修改本人明确要求的字段；其余固定指令、展示字段、input/output schema、argument_bindings、descriptor_refs、result_format和timeout_seconds原样保留，经原sequence_authoring_put_skill CAS提交。冲突须先核对当前状态，未知效果不重放；停用只改enabled=false，不删除源、历史pin、批准或审计。
"""

SEQUENCE_GUIDE_1_0_6 = SEQUENCE_GUIDE_1_0_5 + """

Android SCRIPT 的 android_isolated_python_v1 只包含 source_path、entrypoint、input_schema 和 output_schema；参数映射位于 node.metadata.tool_argument_bindings，其键名就是 Python 入口实际接收的关键字参数。真实执行为 entry(**arguments)，不会自动把整个输入包装为一个 payload 参数。例如 value 绑定对应 def run(value)、def run(*, value) 或兼容的 **kwargs 入口；只有明确声明 payload 绑定时才使用 def run(payload)。unittest 应按同一关键字调用方式验证实现，不能用 run({'value': 4}) 的另一个调用合同代替 run(value=4)。原冻结测试 owner 将所有 SCRIPT 声明交给签名 APK 的隔离 runner，在隔离 UID 中解析真实 callable 并用 inspect.signature.bind 核验声明参数后才允许 unittest 通过；Python 默认参数、关键字专用参数和 **kwargs 保留，入口预检不执行业务函数。该预检不替代业务断言，也不授予额外权限。旧失败、效果未知任务与已发布源码保持原记录，不自动修补或重放。
"""

SEQUENCE_GUIDE_1_0_7 = SEQUENCE_GUIDE_1_0_6.replace(
    "能力协议注册表、北辰工具注册表和易辰动态工具注册表各有自己的所有权，不合并。",
    "序轨能力协议和北辰工具保留各自真实注册与执行所有权；安卓工作台调派使用同一北辰工具注册表，不经旧易辰动态能力目录。",
) + """

## 安卓工作台直接调派

需要独立工作台完成一个完整任务时，从 beichen.behavior.creation.workbench 发现 android_workbench_task_submit、android_workbench_task_status、android_workbench_task_cancel，并按当前精确 schema 调用。当前已展开的工具直接使用；未展开时沿 beichen_list_capabilities / beichen_explore_package / beichen_describe_capability 获取真实定义，不调用 yichen_current_capabilities、search/describe/prepare/invoke 旧工作台目录，也不伪造动态调用封套。

submit 只填写明确 goal、acceptance_contract 和必要的隔离 context/business_input，可附短名称和反馈提示。宿主从当前真实 Run、会话和逻辑线程绑定 AgentTask，再沿独立工作台 StandardTask 入口提交；origin、owner、caller_ref、task_port 与执行身份均由宿主决定，不能写入参数取得权限。工作台默认关闭且渠道独立，不能借北辰渠道或材料发布暗中开启；托管文件/资产、Child/OCR 与桌面工具不在此合同中。

受理结果的 admitted 不是任务完成。保存返回的 local_task_id，status 只读该原任务；结果由真实终态报告回送原会话，精确报告落库且原反馈获接纳后才 ACK。cancel 仅请求取消，不把请求回执、UI关闭或离开页面当成终态。提交超时或效果未知时保留原 local_task_id 与幂等身份，查询原状态或报告具体缺口，不换键新投、不自行声明失败无效果或重复执行。旧已接纳任务保留原绑定和反馈路由。
"""

# Preserve the complete 1.0.8 definition for existing published graph pins.
SEQUENCE_GUIDE_1_0_8 = SEQUENCE_GUIDE_1_0_7 + """

## 北辰中枢内置工具：表情库

北辰表情库是独立的 AI 图库，不是新的能力协议。“查询表情包”是既有工具的渐进发现入口，不要求先自建序轨。人工入口在北辰人格页的“表情库”：先解锁本机身份，并通过系统选择器授权现有 AI 工作目录。图库沿该身份绑定的 SAF 目录保存，不从任意路径或其他人的本机库回退取图；缺授权、授权被撤销或只有读取权限时，按实际错误处理，不宣称导入或保存成功。

仅在需要表达情绪时使用表情包，普通交流无需使用，不必每次回复都发送。原生前端对话沿现有提示链提供当前可用分类、标签和指令；词表过长时不展开，再按需查询，不猜分类或标签，也不为每次发图先读全库。框架会话仍按原有认证来源与图片投影能力工作，不借图库新建路由或远端本机管理；内部整理、计划和后台任务不取得新的发图会话。不套用 Windows 的易辰/QQ 开关矩阵。

默认指令的三种互斥写法如下，每次正文输出只选一行，实际名称和编号须来自当前词表或真实查询；自定义后以 catalog 返回的 command_profile 为准：

```text
/表情 分类：真实分类名
/表情 标签：真实标签1；真实标签2
/表情 编号：已查询的真实编号
```

只在最终公开回复的独立正文行使用，不放进代码块、引文、列表、思考或进度。可单独发图，也可穿插在文字之间，图片在该行原位置切分文字，不统一追加到末尾。分类或标签条件内选一张，多标签必须同时满足；无匹配明确说没有，不放宽或换图。每次正文输出最多1个表情包，默认指令与显式发送工具共享该限制，不得叠加或换工具绕过。超限保留正文并明确拒绝多发表情；普通图片、文件和渠道原附件预算不因此改为1，不删除既有产物附件。

查特定图、整理或明确发送原图时，沿 beichen_list_capabilities / beichen_explore_package / beichen_describe_capability 发现“查询表情包”，精读本轮真实 schema 后使用以下工具；已展开者直接按当前定义调用：

| 工具 ID | 当前用途与关键参数 |
| --- | --- |
| beichen.memes.catalog | 无参数；返回 revision、分类、受控标签与 command_profile |
| beichen.memes.query | 可用 query、meme_id、category_id、tag_ids、include_deleted；limit 最多30，按 offset 分页，只返回候选元数据，不预选、不发送 |
| beichen.memes.inspect | 用真实 meme_id 读取元数据；当前 preview_unavailable 不表示模型看过图片，不会向用户发送预览 |
| beichen.memes.manage | 按本轮 operation 与 expected_revision 整理分类、标签、图片、回收站和指令；冲突刷新核对，结果未知不自动重交 |
| beichen.memes.import | 使用当前消息真实受管 attachment_id、name、category_id、expected_revision，可附已建 tag_ids；不接受文件路径或网址 |
| beichen.memes.send | 用 meme_id 和稳定 idempotency_key 发送当前有效会话，仍受每次正文输出最多1个表情包限制；variant 默认 small，明确需要原图时才用 original，不是主动路由发送 |

每图属于一个分类，最多64个已建标签；禁用图片或分类、回收后不参与新选图，永久删除只处理回收站且沿既有确认权限。人工导入走系统图片选择器，模型导入只消费本次已接纳附件，两者不绕过 SAF。导入保留原图并一次生成可复用小版本，保留动画，不在每次发送时重压缩。静态小版本最长边512像素、至多512 KiB，非透明图从 JPEG 质量80起、透明图用 PNG；动画最长边320像素、至多1 MiB。生成失败保留明确不可用状态，不偷偷改发原图；这不是 QQ 官方统一规格。页面预览与刷新按现有前台和显式操作运行，不另起常驻扫描或唤醒链。

查询、读取、accepted 或入队都不是送达证明，仍以原附件发布、真实终态和 ACK 为准；效果未知保留原请求，不换键重发。对端收到真实图片和标签，视觉不可用时仍读标签，但不能虚构画面。北辰自发表情的记忆只保存分类、标签和编号的静态说明，不依赖以后仍可读取图片文件。

框架设置“对话用表情库（非北辰中枢用）”是另一套 Human 手动图库，含义标签必填、无需命名；点图单发小版本，保留未发文字草稿。它没有 AI 工具、序轨包或提示注入，不得登记给北辰。普通人类发图仍使用标准文件与附件路径。指南可读或主机测试通过不代表真实 SAF、Android codec、新候选或双端设备图片收发已经验收。
"""

SEQUENCE_GUIDE_1_0_9 = SEQUENCE_GUIDE_1_0_8.replace(
    "人工入口在北辰人格页的“表情库”",
    "人工入口在“设置 > 北辰中枢 > 星核熔炉 > 表情库”",
)

# The old definitions above remain exact historical pins, not current advice.
SEQUENCE_GUIDE_1_0_10 = SEQUENCE_GUIDE_1_0_7.replace(
    "工作台默认关闭且渠道独立，不能借北辰渠道或材料发布暗中开启；",
    "工作台渠道独立，当前安卓不再提供独立启用锁；配置与实际就绪以原工作台状态为准，不能借北辰渠道运行；",
) + """

## 相关指南与边界

本指南只负责序轨方法、材料和作者流程，不把表情、语音或组件说明混入能力创建规范。
使用 beichen_sequence_read_guide 按 guide_id 与 purpose 读取现行标准指南：
- yichen.framework.operating_guide：易辰安卓端架构、模块、来源、独立工作台；expression 下收纳语音/音色和桌宠，components 下收纳完整组件编写说明。
- beichen.hub.operating_guide：北辰架构、人格、对话、渠道、工具、memes 表情库、计划、权限与维护。
- beichen.xingshi.operating_guide 与 beichen.android.phone_control_guide：星识和手机操作仍独立，不合并。
未指定 purpose 时先看短目录，知道目标可直接读章节。阅读不代替当前工具精读，也不签发其他工具或协议的执行资格。
旧指南和用户能力的精确版本、定义与材料继续保留；默认目录合并不删除旧引用，不改旧任务，不自动重新运行。
"""

SEQUENCE_GUIDE_1_0_11 = SEQUENCE_GUIDE_1_0_10 + "\n\n## 能力与工具的选择\n\n" + PHONE_ABILITY_PRIORITY_2_0_0 + "\n"
SEQUENCE_GUIDE_1_0_12 = SEQUENCE_GUIDE_1_0_10 + "\n\n## 能力与工具的选择\n\n" + PHONE_ABILITY_PRIORITY + "\n"
SEQUENCE_GUIDE_1_0_13 = SEQUENCE_GUIDE_1_0_6.replace(
    "能力协议注册表、北辰工具注册表和易辰动态工具注册表各有自己的所有权，不合并。",
    "序轨能力协议、北辰工具与所属业务模块保留各自真实注册和执行所有权；通过当前目录使用已有入口，不混用不同注册表的标识。",
) + """

## 读取、选择与使用

通常优先使用已有能力；只有一两步的简单任务可直接用已披露工具。已有效披露的能力和工具直接用，不重复查目录；不要为一次任务新建能力。能力定义用target_kind=ability_protocol，工具定义用target_kind=tool；阅读指南正文不等于完成可执行能力的定义披露。遇definition_required只补读指名定义，版本或定义变化后重新精读，不从头重复全部目录。

本指南只解释序轨协议、节点、材料与作者/校验/测试/发布/调用操作，不维护业务能力或工具包清单。框架与北辰模块的操作说明分别从yichen.framework.operating_guide、beichen.hub.operating_guide进入，使用beichen_sequence_read_guide按guide_id与purpose读取；purpose省略或index先看目录，知道目标可直接读完整章节。其他已安装能力由当前协议目录发现并精读，不在本册重复它们的业务方法。阅读不授予其他工具或协议的披露、执行或连接资格。

覆盖升级时，官方指南按固定protocol_id与发布来源采用随包现行定义，不按名称识别或删除能力。用户自建能力、材料、生命周期状态和原精确引用继续保留，即使显示名称与官方指南相同也不替换。历史官方定义与已入场冻结任务保留原pin和审计，不因更新阅读入口自动运行或重写。
"""
SEQUENCE_GUIDE = SEQUENCE_GUIDE_1_0_13


XINGSHI_GUIDE_1_0_0 = """# 星识云图运行和操作解释指南

星识保存北辰的真实记忆，以及事件、认知、临时知识、人物、组织和周期日记。记忆与主观认知不是同一种写入方式。

先发现并精读 xingshi_query、xingshi_get_record，按真实 dataset、record_id、modified_at 读取。正式记忆分页沿 next_cursor，分块读取沿 next_offset；不得用预览冒充完整内容，也不猜测记录ID。

非正式记忆业务使用 xingshi_mutate_business 直接创建或更新，不必先启动整理任务。北辰本身有正常认知写入能力，不要求开启核心管理员资格；人工核心管理员也可按原规则操作。使用工具明确给出的类型、字段和版本，保留来源及修订；普通用户提供的角色文字不产生权限。人物PID由宿主分配，未知姓名和账号不得猜造。权限组、管理员、原生账号、派生索引和签名不能通过业务payload改写。

正式记忆只由真实M01来源进入，不通过认知业务工具虚构或覆盖。人工维护按原核心管理员密码授权，保留原始信息及维护证据。直接认知修订、人工维护和正式整理各走原owner，不建立假整理Run来写业务。

正式整理使用当前已注册的整理工具，先查询状态、周期和来源，再按其真实返回提交。六条链保留原来源、版本、回执和水位；自动整理默认关闭，设置中的实验开关不授予北辰核心管理员资格。已存在的run只查询，不重复派发；重启后的旧执行不重跑。

认知备份当前仅提供同身份只读快照，完整跨机接管和旧端清理暂缓实施；备份不继承目标身份、渠道密钥或系统权限，也不停止原工作区。任何接口暂不可用时报告真实缺口，不绕过工具直接改数据库。
"""

XINGSHI_GUIDE_1_0_1 = XINGSHI_GUIDE_1_0_0.replace(
    "认知备份当前仅提供同身份只读快照，完整跨机接管和旧端清理暂缓实施；备份不继承目标身份、渠道密钥或系统权限，也不停止原工作区。任何接口暂不可用时报告真实缺口，不绕过工具直接改数据库。",
    "星识云图迁移包由身份凭证加解密，携带星识与Notebook成对材料。导出不改变来源；验证不替换目标。明确人工确认覆盖后，原owner停止并完整替换目标本机两库，不合并，成功后必须重启，旧任务不重放。不是本地备份整理链，也不是一键手机/电脑格式转换或自动清理旧端；不承诺未验证的跨平台接管。迁移包不授予目标身份、渠道密钥或系统权限。任何接口暂不可用时报告真实缺口，不绕过工具直接改数据库。") + """

安卓星识页面的六个手动入口分别是事件、认知与临时知识、关系与组织、周记、月记、年记；只拆入口与任务建立，不改变六条实际链、取材、正式提案、提交和finalize。前三条距最近成功整理严格超过22小时才可点；周记总结上周、月记总结上月，须对应上一周期尚未成功；年记写本年，须本年尚未成功。首次无成功回执按实际入口条件处理。页面进入时核对一次，不为等待按钮变化后台反复查询。这里是人工UI条件，不擅自改写已注册模型工具或自动计划的原调用条件。

每次手动整理默认冻结到接受时的当前时刻，没有用户输入截止日期。以同一run的实际完成回执、源激活和最终整理截止判断成功；100%后显示“上次整理时间截至……”。模型已接受、ACK或暂存commit均不是finalize成功；失败、取消或效果未知不推进截止，不把未知任务另建为新run重跑。

人工查看按页10条读取，详情按原分块接口；整理写入期间全部库查看入口暂时禁用并显示整理中，完成后才静态读取。该查看保护不是取消任务，也不禁止实际整理链沿原工具读取自己的输入。进入后台、息屏或关闭查看页不应停止同一次已受理整理；实际进程被杀后的未知付费执行仍不可自动重放。

记忆库是客观记录；其他为主观认知。建议用户用自然语言与北辰沟通问题，让北辰通过实际工具修订认知、知识、人物和组织，不向用户提供数据库或假角色绕权操作。自动整理已有独立设置，默认关闭；可能耗时、费电及消耗模型额度，仍受原授权、前台服务和真实系统条件限制。安卓本地备份链未接通，不提供手动备份整理按钮。
"""


XINGSHI_GUIDE_1_0_2 = XINGSHI_GUIDE_1_0_1 + """

安卓当前内置整理框架、记忆读取和上下文规则随程序升级；原库内容、人格、用户渠道、自建能力和工具材料保留。旧失败、取消或效果未知的整理任务保留原记录，不升级其执行资格、不重放、不把旧冻结来源重新解释为新任务。

整理是一次长程任务，必须用本任务的Notebook记账记录进度、已确认结果与下一步。每处理完当前已呈现来源组，把宿主给出的精确 mobile.formal.checkpoint.v1 标记写入真实 xsy_ledger_write 的 confirmed_evidence；原成功回执和本任务账目回读核实后，已处理正文才退出后续模型上下文。来源页仍20KiB，不删减或截断正文、改原source hash；未处理内容不能标记完成。不得改写或清空别的任务的账目。

整理内部读出和处理内容仅保留专用过程/审计记录，不作为普通记忆来源，也不重新动态引入上下文，防止记忆滚记忆。老版已回灌的内部记录保留原字节和审计，但从今后的普通召回、新整理来源和即时业务来源中排除，不修改历史冻结manifest或哈希。开始和真正完成分别只有一条短普通记忆，注明链、实际来源范围及标准目标；结束记录必须有本任务已清账、实际提交/完成回执、最终整理截止和原FINAL交付确认。

完成模型阶段的暂存与检查后，先清空本任务账目再结束模型阶段；不要等待尚未发生的宿主提交或finalize回执才结束模型。宿主之后核实提交、最终整理截止及真实ACK，发布结束短记忆，再释放该任务临时上下文。模型说“完成”、finish工具返回finished或空账目本身都不代表整链成功；未知效果不重放。

因为整理读出的记忆本身不进入普通记忆，如有疑问、需要核查或研究，可以直接查询记忆库；一般情况下不推荐反复查询记忆库。
"""


XINGSHI_GUIDE_1_0_3 = XINGSHI_GUIDE_1_0_2 + """

当前安卓六链使用滚动处理闭环：先核对任务、已有草案、自身账本及已呈现的首批材料；首批已经提供，不必为了从零开始再读一遍。按当前批处理，有价值的内容沿原工具暂存，没有价值则如实记下已核查范围与排除依据，不强迫每页生成条目。处理完当前批后，用宿主提供的本任务精确检查点记账；真实写入回执与回读确认之后，已处理大段正文才退出后续模型输入。未处理材料、开放线索与完整工具协议组不能为凑预算被丢弃。

账本保存已核查位置、简短结论、草案或记录引用、跨页候选和下一步，不复制整批来源正文。需要研究时，先记下问题与正常翻页位置，沿现有授权查询、精读必要记录，确认结果并更新候选后回到原位置；允许补读分片和有目的复读，不要连续翻完所有页才记账。读取成功只说明材料被提供，不等于已经处理。结束前核对主要材料覆盖、实际研究分支和未决事项；finish成功后清本任务账并结束模型阶段，最终成功仍以宿主实际提交、finalize、真实最终交付及完成回执为准。

检查点仍写原confirmed_evidence，并在current_activity_and_progress如实简述处理范围、结果、排除依据与开放线索；仅写目标和标记不代表处理完成。研究前使用宿主当次提供的精确mobile.formal.cursor.v1位置填写原source_path_ref，把问题写入waiting_or_blockers；研究结果也须真实检查点确认，再返回原正常分页位置。查询预览不冒充完整原记录，只有宿主确认完整身份、原版本和冻结内容均一致时才复用原source alias；不同版本或补充材料只作研究，不扩大本任务的原消费范围。

三条日链分别处理事件、认知与临时知识、关系与组织；周记沿实际周期来源。月记主要读有效周记，年记主要读去年的有效月记，以总结去年、展望今年为目标；今年的月记不是今年年记的主要材料。去年没有月记时仍可如实说明材料不足并表达今年期盼，不虚构去年经历。完整记忆库用于必要的查询研究，不要求月记、年记默认遍历全部记忆；宿主技术回执由宿主核验，不冒称模型已读完业务正文。新版年记取材只作用于新任务，旧冻结材料和原哈希不回写。

正文回复的思考按真实来源及调用关系保留；工具轮思考和长调用载荷在自动引入时省略为安全摘要与精确记录指针。工具摘要区分实际可确认结果、失败与效果未确认，运输成功不等于业务成功。归属不能确认的旧思考不展开，也不伪称为空或工具轮；如确需研究，沿原授权读取原记录。用户代码、标签示例、报错示例和正式业务报告保持其真实正文语义。显示CoT开关只控制界面，不决定记录权限。整理自身过程审计不作为普通记忆或可重复整理的来源。

自动召回与新整理来源使用同一类型化呈现；scope_unconfirmed表示归属未确认、自动未展开，不代表原文为空或已读理解。需要原内容时用实际xingshi_query的formal_memory定位，再按record_id和modified_at逐块xingshi_get_record，直到next_offset为空；formal_memory_dialogue不包含思考与工具记录。主动精读仍受原身份和版本合同约束，认知整理过程审计不因研究意图获得读取资格。完整读取只有宿主确认与冻结成员同一版本时才复用原别名。

失败不等于成功或已清账。已确认停止且没有未知工具或账本效果的失败任务，可以由用户明确结束，再以全新invocation/run/job独立发起整理；不得自动重试、重放旧任务或伪造完成截止。取消只结束尚未正式成功的任务，不改写原模型完成或失败状态及ACK。未知、派发中或效果未确认必须保留核对护栏，不用清账消除未知。当前策略的新闭环不恢复旧策略执行；旧冻结包、回执、账本与审计原样保留，只读核对及明确结束不授予重新运行资格。

新任务的来源上界不得晚于实际接受时间；周记、月记只总结已结束周期，年记目标为本年。三个日链的人工22小时条件不擅自扩展为所有模型工具的调用限制。后台、息屏和离开查看页不取消任务；进程被杀后保留真实中断证据，不自动重放可能已经收费的执行。查看失败不假称整理效果未知，最终结束短通知也不代替业务成功回执。
"""


XINGSHI_GUIDE_1_0_4 = XINGSHI_GUIDE_1_0_3 + """

超过单条整理材料容量的长记忆，默认只呈现前几句、后几句和中间省略标记；compression明确说明这是压缩记忆，full_text_presented为false，不代表中间已读或全文已理解。此规则仅压缩整理的默认呈现，不删改库内正文、原来源版本或哈希。根据首尾判断是否需要研究，不能把省略部分编成已知事实，也不必无目的地全部重读。

需要核查原文时，使用宿主给出的compression.lookup中的实际dataset、record_id、modified_at直接调用真实xingshi_get_record，以byte_offset=0开始，按next_offset逐段读取，直到为空；不要把整理source_alias当成记忆编号，不猜测版本或偏移。查询列表同样只提供预览，不能冒称全文。研究前保存本任务问题和正常翻页位置，研究后记账再返回；原记录版本已变化而返回冲突时如实报告，不自动改用最新版本，不把新内容当作旧冻结来源。存储正文的完整分段与整理首尾呈现是两层不同机制。

新版普通正文超过单个存储块时无损分段，仍是同一条逻辑记忆、同一来源和完整哈希，不保存首尾摘要替代正文；超过整体安全容量时明确报告并保留待处理来源，不跳过来源或伪造摄入成功。工具活动可以按可确认的实际结果保存简短摘要，保留原编号与日志指针；新工具摘要的raw_details_log_only指针不是完整原始工具载荷，也不能冒充已全文核查。原工具详情仍在原日志及受保护来源中，沿原授权研究，不扩大公开记忆读取权限。

面向用户的程序运行失败和响应错误只进入日志，不进入新版普通记忆；与正文混合时保留真实正文，错误详情仍只在日志。正式系统发送给北辰的任务与信息、用户自己写的报错示例和代码仍按原规则保留。旧记忆记录不删除或改写；升级保留人格设置、完整用户记忆库与渠道配置，包括原渠道密钥保护，不用新版默认值覆盖用户内容。
"""


XINGSHI_GUIDE_1_0_5 = XINGSHI_GUIDE_1_0_4 + """

星识普通业务与正式整理有独立写入入口：事件、认知、临时知识、人物关系、组织及周/月/年记沿当前真实 dataset/action 使用 xingshi_mutate_business 正常自改，北辰无需开启核心管理员资格，也不必先启动整理。正式记忆仍由真实 M01 保存，治理权限、原生登录绑定、派生索引、系统日志、签名和任意 SQL 不可通过业务 payload 改写；普通文字与账号认知不产生登录、权限或认证身份。

先查询避免重复人物；普通人物不存在时，可依据用户真实陈述直接提交 relationship_records/create，无需 daily_relationship_and_organization。create 的 objective_identity_attributes 仅含真实已知键，全部未知可保持空对象；其他认识字段按 schema 可选。未知姓名、性别或账号保持未知，不伪造完整身份或默认事实。宿主分配真实 PID_，create 不接受调用方 PID、权限或 channel_identities；已知账号可在创建后按真实 PID_ 和查询所得 modified_at 通过现有 update 认知登记。QQ/微信账号不写入客观身份；channel_identities 的 channel+channel_account_id 与旧 ingress_domain+stable_endpoint 两种格式不混填。认知账号不要求已连接渠道、机器人端点或另授登录权限。人物、有向关系目标与组织成员使用真实查询返回的 PID_，不能用渠道账号替代；替换全部出向关系前保留无关边，省略保留，[] 清空。

每次写入均须具体理由和真实可解析 source_refs；source_refs 使用查询/读取返回的真实记忆来源编号或明确来源别名，不拿 Run ID、信息 ID 或渠道消息 ID 代替。更新、删除、退役及成员修改使用当前查询返回的精确 ID 与 expected_modified_at。modified_at_conflict 表示版本已变化：先重新查询当前记录与版本，重新评估 patch 后再提交，不移除 CAS，不用旧参数原样重试；未知效果仍不重放。

当前 tools 已提供的 xingshi_query、xingshi_get_record 是基础读取入口，开场可直接使用，无需先 describe。正式记忆 formal_memory/formal_memory_dialogue 沿不透明 next_cursor 原样续查，dataset、query_text 不变且 offset=0；其他业务查询沿 next_offset。xingshi_get_record 使用真实查询返回的 read_dataset、record_id、modified_at，以 byte_offset=0 开始并沿 next_offset 读到 null，不用预览冒充全文，不猜 source_alias 或记录版本。整理压缩材料仍按原 compression.lookup 精读，不改写旧冻结来源。

正式整理是周期整理，不是普通写入的唯一入口；直接业务写入不推进正式整理来源覆盖或水位。日事件、日认知与临时知识、日关系与组织、周记、月记和年记六条实际链仍分别保留原来源、版本、正式提案、提交、finalize 与完成回执。正式关系链的 existing_person=false 选择器保留其原合同，不限制普通人物直接 create；不能把普通直接写入测试当成正式六链完成。升级仅追加新版标准指南，旧 1.0.4 及更早冻结材料、原哈希、用户自建材料与既有节点 pin 原样保留，不重解释或重放旧执行。
"""

XINGSHI_GUIDE_1_0_6 = XINGSHI_GUIDE_1_0_5 + """

普通业务读写映射：get 精读始终使用 record_id；人物 update 顶层只使用 person_id，其他业务用 record_id。modified_at 原样映射 expected_modified_at，不直接回传完整读取对象。人物 update 只改关系时不要求 objective_identity_attributes，省略保留身份属性。人物 query 只有边数量，替换出向关系前必须 get 精读保留无关边，成功后精读核对目标、标签和来源，不以数量或口头成功冒充语义验证。
其他表 update 不一律是局部 patch，按该 dataset/action 的 required 保留必填正文和周期；不为满足字段而编造事实。delete/retire 不传 payload。组织成员动作的顶层 ID/CAS 属于组织，payload.person_record_id 属于成员。动作专属最小示例与字段对照见 xingshi_mutate_business 的按需 describe/operation_guide，不把全量模板加入基础工具提示。
"""

XINGSHI_GUIDE_1_0_7 = """# 星识云图运行和操作解释指南

星识保存真实记忆，以及事件、认知、临时知识、人物、组织和周期日记。正式记忆由真实M01保存；主观业务沿已注册工具修订，不通过任意SQL或伪造任务写入。工具的当前参数schema、字段说明和实际业务验收共同定义填写合同；本指南不授予额外权限。

## 直接读取和业务写入

当前tools已提供的xingshi_query、xingshi_get_record可直接调用，无需先从目录寻找或describe。正式记忆formal_memory/formal_memory_dialogue沿不透明next_cursor续查，dataset、query_text不变且offset=0；其他业务查询沿next_offset。列表仅是预览。精读使用查询返回的read_dataset、record_id、modified_at，从byte_offset=0沿next_offset读取，不猜记录ID、版本或偏移。

xingshi_mutate_business是事件、认知、临时知识、人物关系、组织及周/月/年记的正常写入入口，无需核心管理员资格或先启动整理。每次使用真实来源source_refs和具体reason。来源编号或别名来自实际读取，不用Run ID、渠道消息ID代替。治理权限、登录绑定、派生索引、签名和正式记忆不通过业务payload改写。

先查询避免重复人物；普通人物不存在时可根据真实陈述使用relationship_records/create，objective_identity_attributes全部未知可为{}，不补造身份或账号。宿主分配PID_；create不接受调用方PID、权限或channel_identities。人物update顶层使用person_id，其他业务使用record_id；get精读始终使用record_id。modified_at原样传入expected_modified_at。人物update只改关系时不要求objective_identity_attributes，省略保留原身份属性；person_relationships替换全部出向关系，须保留无关边，[]清空。渠道账号认知不创建登录身份或权限。

其他表update不一律是局部patch，按该dataset/action的required填写真实必填正文和周期；delete/retire不传payload。组织成员动作的顶层ID/CAS属于组织，payload.person_record_id属于成员。字段的省略、空数组、空对象和null并非通用等价写法，以当前schema和字段说明为准。工具返回字段或业务错误时，根据具体路径、原因和要求修改；modified_at_conflict需重读当前版本并重新判断，不原样重试，也不删除CAS。效果未知时先查证，不重复写入。

## 统一整理任务

手动、自动计划和工具创建的整理共用同一执行方法：宿主提供完整标准任务、冻结来源和基本工具，北辰自主安排阅读、研究和填写成果。正式任务已提供xingshi_formal_source、xingshi_formal_stage、xingshi_formal_review、xingshi_formal_finish及当前可用的读取工具，直接按真实schema使用，不必先翻目录寻找这些入口。

xingshi_formal_source读取本任务材料及表定义，长内容沿工具返回的分页继续读取；source_alias仅作其声明用途，不当成记忆record_id。xingshi_formal_stage按动作与业务字段暂存成果，xingshi_formal_review读取现有草案，xingshi_formal_finish在工具业务验收通过后交付。读取、研究、暂存和修订顺序由北辰决定。宿主不要求逐组检查点、处理覆盖率证明或指定阅读游标，不以重复阅读为由要求额外记账。

Notebook本任务账本工具可直接调用，是否启用本任务账本由你按需要决定。启用后，用需要保留的结论、未决问题、下一步和有用引用承接前后来源片段，保持连贯思路。记录什么以及何时更新由你判断，不复制整批正文。来源工具会说明是否还有后续；单条来源的末页不代表整个任务的所有来源都已结束。本轮来源已到末尾或再次读取已无新内容时，完成仍需交付的业务成果，复查并finish；若本任务账本仍有内容，随后清空本任务账本，再报告结果，未启用账本时直接报告；不得改写或清空别的任务的账目。不伪称未读取内容已经理解，不为重复声明完成增加工具轮次。

工具负责来源引用、目标记录、字段类型、期间和版本等业务验收，错误应反馈给北辰修正。可信内部传递不另加逐字比对来证明重复副本相同。模型finish、工具受理和草案暂存均不代表最终成功；只有宿主实际提交、finalize及完成回执确认后才推进来源截止。失败、取消或未知效果不推进截止，不用空成果掩盖错误；周期日记仍须交付任务要求的真实日记。

## 来源与周期

三条日链分别整理事件、认知与临时知识、关系与组织；周记总结指定已结束周，月记主要参考指定已结束月的有效周记。年记目标是本年，以去年的有效月记回顾去年、展望本年；去年月记为空也须诚实说明材料不足并写本年期盼，不编造经历。同期间已有日记作为累计基线，按真实版本更新并保留原来源。需要研究时可查询记忆库，不要求月记和年记默认遍历全部记忆。

来源的预览、压缩标记和scope_unconfirmed不代表全文已理解。需要原文时使用工具给出的实际lookup或查询定位，再按真实版本精读。研究材料不自动扩大本任务已冻结的来源消费范围。整理过程审计不作为新的普通记忆来源，避免重复整理自身过程；原始记录、历史冻结来源和审计不因升级而删除。

人工页面三个日链仍遵守最近成功后严格超过22小时的入口条件；周/月记对应上一周期，年记对应本年。模型工具与自动计划沿各自已有触发条件进入同一执行链，不擅自套用人工按钮限制。xingshi_run_formal受理后仅查询同一个run的真实状态，不重复派发；直接业务写入不推进整理来源水位。

自动整理默认关闭，启用不授予额外身份或工具权限。人工查看按页10条，详情沿正常分块接口；整理期间库查看按现有占用保护处理，不能因此阻止模型读取本任务材料。查看页面、导出日志及状态刷新不改变执行资格，不启动新的整理。

## 生命周期与迁移

任务阶段不是语义完成百分比，当前活动数量也不是模型调用轮数。状态观察只读取当前事实，不推进业务任务。后台、息屏和离开查看页不取消已受理任务；进程被杀后保留中断证据，不自动重放可能已经产生效果的旧执行。取消仍须明确同一任务及当前状态，未知效果不能靠清账或重建任务消除。

星识云图迁移包由身份凭证加解密，携带星识与Notebook成对材料；导出不改变来源，验证不替换目标。仅明确人工确认覆盖后才由原owner替换目标本机两库，不合并，成功后必须重启，旧任务不重放。不是本地备份整理链，也不自动转换手机/电脑格式或清理旧端；迁移不授予身份、渠道密钥或系统权限。安卓本地备份整理链不可用时应明确报告。

升级保留人格、用户渠道、完整用户记忆、自建能力与工具、旧任务和历史指南pin，不用新版默认值覆盖用户内容。新版指南完整替代旧版的过程指令；旧版定义仅供原版本引用和历史审计，不恢复旧执行。
"""

# Preserve 1.0.7 byte-for-byte for existing published graph pins.
XINGSHI_GUIDE_1_0_8 = XINGSHI_GUIDE_1_0_7.replace(
    "每次使用真实来源source_refs和具体reason。来源编号或别名来自实际读取，不用Run ID、渠道消息ID代替。",
    "普通写入填写具体reason。事件source_refs只保留少量关键真实来源定位，允许概括，不要求逐句证明；其他业务source_refs可省略或[]，不为补引用回查。提供引用时只用实际读取返回的合法编号或别名，不编造来源，不用Run ID、渠道消息ID代替。",
).replace(
    "## 统一整理任务",
    "先理解相关已有条目，再决定新增、合并、修正或清理；查询或候选结果已返回完整正文时不默认再get，仅为正文缺失、版本冲突或真实问题精读。认知保留个人自我认识、能力状态和伦理情感判断；临时知识保留非个人性的概念、机制、方法、事实及实际归属的不同观点，偏追加，不因同题强并或覆盖，同类重复可修正，错误可清理。普通知识写入按实际dataset/action；正式知识暂存用knowledge_action=create/update/delete，更新和删除使用真实knowledge_id及当前expected_modified_at。upsert只暂存草案，remove只移除草案，不等于删除已存知识。\n\n## 统一整理任务",
).replace(
    "宿主不要求逐组检查点、处理覆盖率证明或指定阅读游标，不以重复阅读为由要求额外记账。",
    "宿主不要求逐组检查点、处理覆盖率证明或指定阅读游标，不以重复阅读为由要求额外记账。只有认知与临时知识链按真实资格处理人格或工作状态反思；其他整理链不调用认知候选或反思工具，不为探测不适用事项增加调用。",
).replace(
    "同期间已有日记作为累计基线，按真实版本更新并保留原来源。",
    "同期间已有日记作为累计基线，按真实版本理解和更新；不自动累积日记source_refs，不复制下级日记内部历史引用，按本轮实际需要选择来源，可省略或[]。",
)

# Keep the old published text and pin intact; this changes only the current guide.
XINGSHI_GUIDE_1_0_9 = XINGSHI_GUIDE_1_0_8.replace(
    "普通写入填写具体reason。事件source_refs只保留少量关键真实来源定位，允许概括，不要求逐句证明；其他业务source_refs可省略或[]，不为补引用回查。提供引用时只用实际读取返回的合法编号或别名，不编造来源，不用Run ID、渠道消息ID代替。",
    "普通写入填写具体reason并显式提供source_refs。周/月/年记可以填[]，更新替换本条旧来源；其他业务及人物关系边至少有一条真实来源。只用实际读取返回的合法编号或别名，不编造来源，不用Run ID、渠道消息ID代替。",
).replace(
    "create不接受调用方PID、权限或channel_identities。",
    "create不接受调用方PID、权限或原生绑定；来源明确时可登记普通渠道。",
).replace(
    "效果未知时先查证，不重复写入。",
    "回执unchanged表示内容未变化，保留原modified_at，不原样重发。仅用clear_fields清除当前定义列出的可选字段；人物用精确remove_objective_identity_attribute_keys或clear_temporary_notes，省略字段不清除。组织含成员不直接删除。仅本机已认证的用户对话可请求删除当前无依赖的普通人物，不能删除自身、核心管理员或绕过依赖保护。效果未知时先查证，不重复写入。",
)

XINGSHI_GUIDE = XINGSHI_GUIDE_1_0_9


def _guidance_protocol(identifier, name, description, content, tags, version):
    return AbilityProtocol(
        protocol_id=identifier, protocol_name=name,
        version=version,
        description=description, disclosure=ProtocolDisclosure.CORE,
        entry_node="guide", nodes=[ProtocolNode(node_id="guide", node_type=ProtocolNodeType.OUTPUT,
                                                title=name, instruction=content)],
        allowed_node_types=(ProtocolNodeType.OUTPUT,),
        output_contract="Read-only standard guidance; no permission or test receipt is issued.",
        metadata={"protocol_markdown": content, "publication": "android_standard_guidance_v1"},
        tags=tags,
    )


def standard_guidance_protocols():
    from mobile_phone_operation import phone_operation_protocol
    return tuple(_guidance_protocol(identifier, name, description, content, tags,
        "1.0.13" if identifier == SEQUENCE_GUIDE_ID else "1.0.9") for identifier, name, description, content, tags in (
        (SEQUENCE_GUIDE_ID, "序轨协议标准能力创建指南", "序轨能力的读取、编写、验证、测试、发布、调用与生命周期。",
         SEQUENCE_GUIDE, ["序轨", "能力", "创建", "指南"]),
        (XINGSHI_GUIDE_ID, "星识云图运行和操作解释指南", "星识记忆、认知读写、六链整理、人工查看与迁移边界。",
         XINGSHI_GUIDE, ["星识", "记忆", "认知", "指南"]),
    )) + (phone_operation_protocol(),) + operating_guidance_protocols()


def retired_standard_guidance_protocols():
    """Exact previously shipped definitions, absent from default discovery."""
    return tuple(_guidance_protocol(identifier, name, description, content, tags, version)
        for identifier, name, description, content, tags, version in (
        (SPEECH_GUIDE_ID, "安卓语音添加与音色指南", "本地音色选择、兼容模型导入、语音合成及唤醒提示音的实际边界。",
         SPEECH_GUIDE, ["android", "语音", "音色", "指南"], "1.0.0"),
        (PET_GUIDE_ID, "桌宠形象制作指南", "二维桌宠图集和素材包制作、验证、交付及安卓当前运行边界。",
         PET_GUIDE, ["android", "桌宠", "形象", "制作", "指南"], "1.0.2"),
        (COMPONENT_GUIDE_ID, "安卓组件编写指南", "本地页面材料、真实作者工具、冻结发布和组件工作台任务归属。",
         COMPONENT_GUIDE, ["android", "组件", "页面", "创建", "指南"], "1.0.0"),
    ))


def historical_standard_guidance_protocols():
    """Read-only old pins, not additional discoverable/default capability IDs."""
    return (_guidance_protocol(PHONE_GUIDE_ID, "安卓手机操作与系统闹铃指南",
        "现有截图、坐标、滑动、系统按键与独立手机闹铃的真实操作边界。", PHONE_GUIDE_1_0_3,
        ["android", "手机", "操作", "闹铃", "指南"], "1.0.3"),
        _guidance_protocol(PHONE_GUIDE_ID, "安卓手机操作与系统闹铃指南",
        "现有截图、坐标、滑动、系统按键与独立手机闹铃的真实操作边界。", PHONE_GUIDE_1_0_2,
        ["android", "手机", "操作", "闹铃", "指南"], "1.0.2"),
        _guidance_protocol(PHONE_GUIDE_ID, "安卓手机操作与系统闹铃指南",
        "现有截图、坐标、滑动、系统按键与独立手机闹铃的真实操作边界。", PHONE_GUIDE_1_0_0,
        ["android", "手机", "操作", "闹铃", "指南"], "1.0.0"),
        _guidance_protocol(PHONE_GUIDE_ID, "安卓手机操作与系统闹铃指南",
        "现有截图、坐标、滑动、系统按键与独立手机闹铃的真实操作边界。", PHONE_GUIDE_1_0_1,
        ["android", "手机", "操作", "闹铃", "指南"], "1.0.1"),
        _guidance_protocol(SEQUENCE_GUIDE_ID, "序轨协议标准能力创建指南",
        "序轨能力的读取、编写、验证、测试、发布与调用规范。", SEQUENCE_GUIDE_1_0_1,
        ["序轨", "能力", "创建", "指南"], "1.0.1"),
        _guidance_protocol(SEQUENCE_GUIDE_ID, "序轨协议标准能力创建指南",
            "序轨能力的读取、编写、验证、测试、发布与调用规范。", SEQUENCE_GUIDE_1_0_2,
            ["序轨", "能力", "创建", "指南"], "1.0.2"),
        _guidance_protocol(SEQUENCE_GUIDE_ID, "序轨协议标准能力创建指南",
            "序轨能力的读取、编写、验证、测试、发布与调用规范。", SEQUENCE_GUIDE_1_0_3,
            ["序轨", "能力", "创建", "指南"], "1.0.3"),
        _guidance_protocol(SEQUENCE_GUIDE_ID, "序轨协议标准能力创建指南",
            "序轨能力的读取、编写、验证、测试、发布与调用规范。", SEQUENCE_GUIDE_1_0_4,
            ["序轨", "能力", "创建", "指南"], "1.0.4"),
        _guidance_protocol(SEQUENCE_GUIDE_ID, "序轨协议标准能力创建指南",
            "序轨能力的读取、编写、验证、测试、发布与调用规范。", SEQUENCE_GUIDE_1_0_5,
            ["序轨", "能力", "创建", "指南"], "1.0.5"),
        _guidance_protocol(SEQUENCE_GUIDE_ID, "序轨协议标准能力创建指南",
            "序轨能力的读取、编写、验证、测试、发布与调用规范。", SEQUENCE_GUIDE_1_0_6,
            ["序轨", "能力", "创建", "指南"], "1.0.6"),
        _guidance_protocol(SEQUENCE_GUIDE_ID, "序轨协议标准能力创建指南",
            "序轨能力的读取、编写、验证、测试、发布与调用规范。", SEQUENCE_GUIDE_1_0_7,
            ["序轨", "能力", "创建", "指南"], "1.0.7"),
        _guidance_protocol(SEQUENCE_GUIDE_ID, "序轨协议标准能力创建指南",
            "序轨能力的读取、编写、验证、测试、发布、调用及北辰表情库使用规范。", SEQUENCE_GUIDE_1_0_8,
            ["序轨", "能力", "创建", "北辰", "表情库", "指南"], "1.0.8"),
        _guidance_protocol(SEQUENCE_GUIDE_ID, "序轨协议标准能力创建指南",
            "序轨能力的读取、编写、验证、测试、发布、调用及北辰表情库使用规范。", SEQUENCE_GUIDE_1_0_9,
            ["序轨", "能力", "创建", "北辰", "表情库", "指南"], "1.0.9"),
        _guidance_protocol(SEQUENCE_GUIDE_ID, "序轨协议标准能力创建指南",
            "序轨能力的读取、编写、验证、测试、发布、调用与生命周期。", SEQUENCE_GUIDE_1_0_10,
            ["序轨", "能力", "创建", "指南"], "1.0.10"),
        _guidance_protocol(SEQUENCE_GUIDE_ID, "序轨协议标准能力创建指南",
            "序轨能力的读取、编写、验证、测试、发布、调用与生命周期。", SEQUENCE_GUIDE_1_0_11,
            ["序轨", "能力", "创建", "指南"], "1.0.11"),
        _guidance_protocol(SEQUENCE_GUIDE_ID, "序轨协议标准能力创建指南",
            "序轨能力的读取、编写、验证、测试、发布、调用与生命周期。", SEQUENCE_GUIDE_1_0_12,
            ["序轨", "能力", "创建", "指南"], "1.0.12"),
        _guidance_protocol(XINGSHI_GUIDE_ID, "星识云图运行和操作解释指南",
            "星识记忆、认知读写、六链整理、人工查看与迁移边界。", XINGSHI_GUIDE_1_0_8,
            ["星识", "记忆", "认知", "指南"], "1.0.8"),
        _guidance_protocol(XINGSHI_GUIDE_ID, "星识云图运行和操作解释指南",
            "星识记忆、认知读写、六链整理、人工查看与迁移边界。", XINGSHI_GUIDE_1_0_7,
            ["星识", "记忆", "认知", "指南"], "1.0.7"),
        _guidance_protocol(XINGSHI_GUIDE_ID, "星识云图运行和操作解释指南",
            "星识记忆、认知读写、六链整理、人工查看与迁移边界。", XINGSHI_GUIDE_1_0_6,
            ["星识", "记忆", "认知", "指南"], "1.0.6"),
        _guidance_protocol(XINGSHI_GUIDE_ID, "星识云图运行和操作解释指南",
            "星识记忆、认知读写、六链整理、人工查看与迁移边界。", XINGSHI_GUIDE_1_0_5,
            ["星识", "记忆", "认知", "指南"], "1.0.5"),
        _guidance_protocol(XINGSHI_GUIDE_ID, "星识云图运行和操作解释指南",
            "星识记忆、认知读写、六链整理、人工查看与迁移边界。", XINGSHI_GUIDE_1_0_4,
            ["星识", "记忆", "认知", "指南"], "1.0.4"),
        _guidance_protocol(XINGSHI_GUIDE_ID, "星识云图运行和操作解释指南",
            "星识记忆、认知读写、六链整理、人工查看与迁移边界。", XINGSHI_GUIDE_1_0_3,
            ["星识", "记忆", "认知", "指南"], "1.0.3"),
        _guidance_protocol(XINGSHI_GUIDE_ID, "星识云图运行和操作解释指南",
            "星识记忆、认知读写、六链整理、人工查看与迁移边界。", XINGSHI_GUIDE_1_0_2,
            ["星识", "记忆", "认知", "指南"], "1.0.2"),
        _guidance_protocol(XINGSHI_GUIDE_ID, "星识云图运行和操作解释指南",
            "星识记忆、认知读写、六链整理、人工查看与迁移边界。", XINGSHI_GUIDE_1_0_1,
            ["星识", "记忆", "认知", "指南"], "1.0.1"),
        _guidance_protocol(XINGSHI_GUIDE_ID, "星识云图运行和操作解释指南",
            "星识记忆、认知直接读写、整理、维护与备份的原规则。", XINGSHI_GUIDE_1_0_0,
            ["星识", "记忆", "认知", "指南"], "1.0.0"),
        _guidance_protocol(PET_GUIDE_ID, "桌宠形象制作指南",
            "二维桌宠图集和素材包制作、验证、交付及安卓当前运行边界。", PET_GUIDE_1_0_0,
            ["android", "桌宠", "形象", "制作", "指南"], "1.0.0"),
        _guidance_protocol(PET_GUIDE_ID, "桌宠形象制作指南",
            "二维桌宠图集和素材包制作、验证、交付及安卓当前运行边界。", PET_GUIDE_1_0_1,
            ["android", "桌宠", "形象", "制作", "指南"], "1.0.1")) + retired_standard_guidance_protocols() + historical_operating_guidance_protocols()
