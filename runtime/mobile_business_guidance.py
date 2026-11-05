"""Android disclosure text over unchanged vendor registries and write owners."""
from core.beichen_hub.capabilities.packages import (
    capability_operation_guide as _vendor_capability_guide,
    package_operation_guide as _vendor_package_guide,
)


BUSINESS_READ_GUIDE = (
    "当前 tools 已提供的 xingshi_query、xingshi_get_record 是基础读取入口，可直接调用，无需先 describe。"
    "正式记忆 formal_memory/formal_memory_dialogue 续页原样传不透明 next_cursor，"
    "保持 dataset、query_text 不变且 offset=0；其他业务数据集沿 next_offset 续查。"
    "查询只有预览，不能冒充全文。xingshi_get_record 使用真实查询返回的 read_dataset、record_id、"
    "modified_at，从 byte_offset=0 沿 next_offset 分块读到 null，不猜编号、版本或 source_alias。"
)
BUSINESS_WRITE_SUMMARY = (
    "事件、认知、临时知识、人物关系、组织及周/月/年记使用 xingshi_mutate_business 正常自改，"
    "无需核心管理员资格或先启动整理；普通人物可依据真实陈述直接 create，未知字段保持未知。"
    "正式记忆仍由真实 M01 保存，治理、登录及派生索引不可业务修改。"
)
BUSINESS_MUTATION_GUIDE = BUSINESS_WRITE_SUMMARY + (
    "按当前 dataset/action schema 提交具体理由。事件 source_refs 至少一项；其他业务可省略或用[]，"
    "不为凑引用搜索或回查。填写时只用真实可解析来源，不猜来源编号。"
    "更新、删除、退役和成员修改使用当前真实记录；人物更新顶层只用 person_id，其他业务只用 record_id，"
    "可复用当前上下文中 query/get 或上次成功修改回执的 ID 和 modified_at，"
    "把 modified_at 原样填入 expected_modified_at，不能移除 CAS。"
    "get 精读始终用 record_id；不要将 query/get 的完整返回对象原样作为写入参数。"
    "modified_at_conflict 表示版本已变化，必须重新查询当前记录与版本，重新评估 patch 后再提交，"
    "不拿旧参数原样重试。没有具体新疑点时不重复同一查询或最后核实。"
    "本工具 status=succeeded 且返回与请求动作匹配的 disposition、mutation_id 的真实成功回执表示该次动作已落库，不是准备中；"
    "这不等于新增记录，按 disposition 区分该次新增、更新、删除或退役等结果。"
    "据此推进后续或报告，不重放同一成功写入，也不把口头计划当作已执行。"
    "失败或效果未知按真实错误处理，不能冒称成功。直接业务写入不推进正式整理的来源覆盖或水位。"
)
PERSON_CREATE_GUIDE = (
    "先查询避免重复；已有真实 PID_ 用 relationship_records/update。普通人物不存在时，"
    "可根据用户真实陈述用 relationship_records/create，无需 daily_relationship_and_organization。"
    "create 的 objective_identity_attributes 仅含真实已知键，全部未知可保持空对象；其他认识字段按当前 schema 可选，"
    "未知姓名、性别、账号等省略，不伪造完整身份或默认事实；姓名未知时不补造 real_name。"
    "宿主分配 PID_；create 不接受调用方 PID、权限或 channel_identities。"
    "创建后可直接按成功回执的真实 PID_ 和 modified_at 使用现有 update 认知已知账号，不必为取得同一版本再查询。"
    "update 是人物局部更新：只改关系时 payload 不要求 objective_identity_attributes；省略该字段保留原客观身份。"
    "姓名、性别、住址等客观身份按键合并；QQ/微信账号不放入 objective_identity_attributes。"
    "channel_identities 可用 channel、channel_account_id；旧 ingress_domain+stable_endpoint 仍兼容，"
    "两种形式不混填。账号认知不要求已连接渠道或机器人端点，不产生登录、权限或认证身份。"
    "人物、有向关系目标和组织成员使用已获得的真实 PID_，缺少时再查询，不能用渠道账号代替。"
    "person_relationships 替换全部出向关系，保留无关边；省略保留，[] 清空。"
    "人物 query 只给出向关系数量，不能确认目标或标签；整体替换前须已有完整边，缺少时 get 精读并保留无关边。"
    "成功后按真实回执推进，只有具体内容疑点才 get 核对目标、标签和来源，不固定追加回查。"
)
BUSINESS_WRITE_SHAPES = (
    "写入形状按 dataset/action 区分，不是一律局部 patch。create 不传目标 ID 或 expected_modified_at；"
    "其他动作保留精确目标 ID、CAS、reason，source_refs 按数据集的必填或可选合同处理。delete/retire 不传 payload。"
    "create/update 必填 payload：event_records 为 summary+occurred_week；cognition_records/temporary_knowledge 为 content；"
    "social_organizations 为 organization_kind+title；weekly_journals/monthly_journals/yearly_journals 为 title+content+period_start+period_end。"
    "日记日期必须对应真实规范周期，update 不更换记录周期。未改的必填值从精读保留，不能编造补齐；可选字段省略保留。"
    "relationship_records/create 必填 objective_identity_attributes（未知为{}）；update 至少一个真实可写字段。"
    "social_organizations 的 membership_* 顶层 record_id 和 CAS 属于组织，payload.person_record_id 才是成员 PID："
    "attach 还需 relation_label，update 至少给 relation_label 或 notes，detach 仅给 person_record_id。"
    "空值不是通用删除指令；不以 null 或空字符串代替省略。清人物临时备注用 clear_temporary_notes:true，不能同时传 temporary_notes；"
    "数组是否可为空依当前 schema，person_relationships:[] 会清空全部出向边。"
)
BUSINESS_WRITE_EXAMPLES = (
    '\n最小形状示例（尖括号换成对应真实值，正文按真实内容填写，不可照抄占位符；人物示例省略可选来源）：'
    '\n人物创建 {"dataset":"relationship_records","action":"create","reason":"<真实理由>",'
    '"payload":{"objective_identity_attributes":{}}}'
    '\n人物关系更新 {"dataset":"relationship_records","action":"update","person_id":"<真实person_id>",'
    '"expected_modified_at":"<真实modified_at>","reason":"<真实理由>",'
    '"payload":{"person_relationships":[{"target_person_id":"<目标person_id>","relation_labels":["<真实关系>"]}]}}'
    '。此例只有一条边；有其他旧边时须一并保留。'
    '\n事件删除 {"dataset":"event_records","action":"delete","record_id":"<查询的record_id>",'
    '"expected_modified_at":"<查询的modified_at>","reason":"<真实理由>","source_refs":["<真实记忆来源>"]}'
    '\n组织成员更新沿组织 ID/CAS 的同一外层，action="membership_update"，'
    'payload={"person_record_id":"<成员person_id>","relation_label":"<真实成员关系>"}。'
)
FORMAL_RUN_GUIDE = (
    "正式整理是周期整理，不是普通业务写入的唯一入口。先 action=status 读取真实时区、规则、"
    "来源进度和已有 run，仅对真实无冲突周期提交一次 action=run；已有 run_id 只查询状态，"
    "不能把受理当作完成或重放未知效果。六条实际链保留各自来源、版本、提案、提交、"
    "finalize 和水位；普通业务修订使用 xingshi_mutate_business，不推进来源覆盖。"
    "daily_relationship_and_organization 的宿主 existing_person=false 选择器仍用于该正式链，"
    "不限制普通人物的直接 create；整理的真实来源与消费范围不得用直接写测试代替。"
)

_LEGACY_MAINTENANCE_PREFIX = (
    "这里集中提供整理、审慎修订、恢复和认知诊断工具。修改业务表前先查询目标记录、"
    "核对人物 ID 与 modified_at，并使用唯一的通用 xingshi_mutate_business；不要伪造来源或"
    "用渠道专属工具复制写入路径。"
    "需要主动或手动整理时使用 xingshi_run_formal：先 action=status 读取真实时区、"
    "来源进度和既有 run；只对无冲突的真实周期执行一次 action=run，之后仅凭 run_id"
    "查询到终态，不要重复提交或猜测来源水位。"
)
_LEGACY_FORMAL_PERSON_SENTENCE = (
    "写社会关系前先查真实 PID_，不得用 QQ 号或渠道账号代替；人物不存在时，"
    "daily_relationship_and_organization 通过宿主 existing_person=false 选择器暂存完整关系行，"
    "成功后查询实际 PID_ 再更新。"
)


def capability_operation_guide(capability_id):
    if capability_id.startswith("beichen.workbench.task_"):
        return ("按当前精确schema直接submit/status/cancel，不经旧工作台能力目录。submit先建立真实本地等待绑定；"
            "保存local_task_id，受理不等于完成。状态只读，取消只是请求，结果回送原会话。未知效果保留原任务和幂等身份，不换键新投。")
    if capability_id.startswith("beichen.android.component_pages."):
        return ("先读安卓组件创建指南和当前材料。新建expected_revision=0；修改先read真实版本，save完整manifest/files；"
            "publish使用原版本CAS，request_id同键异内容拒绝。源码按file/expected_revision/next_offset精读。"
            "保存/发布不执行或授权，未知只查原request_id回执，缺回执不等于无效果。")
    if capability_id in {"beichen.xingshi.query_business", "beichen.xingshi.get_business"}:
        return BUSINESS_READ_GUIDE
    if capability_id == "beichen.xingshi.mutate_business":
        return BUSINESS_MUTATION_GUIDE + PERSON_CREATE_GUIDE + BUSINESS_WRITE_SHAPES + BUSINESS_WRITE_EXAMPLES
    if capability_id == "beichen.xingshi.run_formal":
        return FORMAL_RUN_GUIDE
    if capability_id.startswith(("beichen.xingshi.relationship.", "beichen.social_relationship.",
            "beichen.relationship.")):
        return PERSON_CREATE_GUIDE + BUSINESS_MUTATION_GUIDE
    return _vendor_capability_guide(capability_id)


def package_operation_guide(package_id):
    if package_id == "beichen.behavior.creation.workbench":
        return capability_operation_guide("beichen.workbench.task_submit")
    if package_id == "beichen.behavior.creation.component_pages":
        return capability_operation_guide("beichen.android.component_pages.save")
    if package_id in {"beichen.behavior.memory", "beichen.behavior.memory.events",
            "beichen.behavior.memory.cognition"}:
        return BUSINESS_WRITE_SUMMARY + BUSINESS_READ_GUIDE
    if package_id == "beichen.behavior.memory.formal":
        return BUSINESS_READ_GUIDE
    if package_id == "beichen.behavior.memory.people":
        return PERSON_CREATE_GUIDE + BUSINESS_MUTATION_GUIDE
    if package_id == "beichen.behavior.memory.organizations":
        return ("先查询真实组织 ID 和成员 PID_；组织成员不能用 QQ/微信账号替代。"
            + BUSINESS_MUTATION_GUIDE + PERSON_CREATE_GUIDE)
    if package_id == "beichen.behavior.memory.maintenance":
        original = _vendor_package_guide(package_id)
        if not original.startswith(_LEGACY_MAINTENANCE_PREFIX):
            raise RuntimeError("mobile.business_guidance.maintenance_contract_changed")
        # Preserve diagnostic and recovery instructions outside the business overlay.
        return BUSINESS_MUTATION_GUIDE + FORMAL_RUN_GUIDE + original[len(_LEGACY_MAINTENANCE_PREFIX):]
    return _vendor_package_guide(package_id)


def formal_run_description(description):
    if _LEGACY_FORMAL_PERSON_SENTENCE not in description:
        raise RuntimeError("mobile.business_guidance.formal_description_contract_changed")
    return description.replace(_LEGACY_FORMAL_PERSON_SENTENCE,
        "人物与组织目标仍使用真实 PID_，不能用渠道账号替代。"
        "普通人物认知可通过 xingshi_mutate_business 的 relationship_records/create 直接创建，"
        "无需正式整理；该正式关系链仍保留宿主 existing_person=false 选择器与完整关系行合同。")
