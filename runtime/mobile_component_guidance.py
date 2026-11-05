"""Frozen standalone component material, now included by the Android manual.

The shipped protocol used version 1.0.0 despite the material version below.
Preserve its bytes; current-only refinements belong in mobile_operating_guidance.
"""

COMPONENT_GUIDE_ID = "beichen.android.component_authoring_guide"
COMPONENT_GUIDE_VERSION = "1.1.0"
COMPONENT_GUIDE = """# 安卓组件编写指南

组件是当前个人工作区内按需打开的一页本地工具，不是桌面多实例、常驻后台服务或北辰提示词扩展。每身份每组件只有一个现场；重新打开复用现场。隐藏停止展示订阅，不停止已被工作台接纳的任务，不自动重放未知调用。材料发布不授予网络、文件、凭据、手机或管理权限。

## 编写、保存、发布
使用真实注册工具 android_component_pages_list/read/save/publish/receipt；先通过当前工具目录精读其 schema。北辰使用真实 Run 的构建权限，人工使用现有作者授权；模型不得填写角色、owner、授权标记或文件系统路径。
read 不指定file时返回草稿manifest、文件清单(path/utf8_bytes/sha256)和当前revision，清单不是源码。读取某文件须给file和同一expected_revision，从byte_offset=0沿next_offset读取不超过8KiB的UTF-8分块，直到完整；中途revision变化先重新核对，不能把截断内容写回。save 接受完整manifest/files、expected_revision、request_id；新组件revision=0，改已有组件必须先读且保留未要求修改的内容。保存只生成被动草稿，不执行代码。publish 使用component_id、刚读取的expected_revision与另一个稳定request_id，发布冻结的完整材料并返回publication_ref和新revision。重复同一request_id必须是同一内容；CAS冲突须先核对状态，不盲目覆盖。
超时或 commit_unknown 先用 receipt 查询同一 request_id；found=false 不是无效果证明，不换新ID自动重做。历史发布材料保持不变，发布新版不销毁旧现场或重启有任务的工作台 owner；来源授权尚未激活时，真实调用报告不可用/待激活，不伪装成功。

manifest 必填 schema_version=1、component_id、title、entry、apis，可选 icon；不接受其他字段。icon 仅可为 file/notebook/lightbulb/calendar/check/layers，缺省使用文档图标，由宿主绘制原生Lucide图标；不可填网址、路径、SVG或执行代码。component_id 形如 user.my_tool，仅小写字母数字下划线及分段点号；不能覆盖 inspiration/planning 或其他系统模块。title 最多64字且不含控制字符。entry 是 files 中的 .html 相对路径。files 是路径到UTF-8文本的字典，最多16文件、每文件256KiB、总计1MiB；仅 .html/.css/.js，路径只用ASCII字母数字下划线连字符及目录分隔符，不含点段、编码路径、绝对路径、反斜线或大小写别名。
HTML使用外置JS文件，例如 <script type="module" src="main.js"></script>；不能使用内联脚本、eval、远端脚本、iframe、worker或外部网络。CSS使用本地文件或内联样式。没有任意本机文件、图库、剪贴板、密钥或管理API。发布校验通过仅证明材料合同，不代表页面业务执行测试通过。

## 注册、图标和入口验收
页面文件或dist/materials.json存在，不代表已经注册！开发完成必须对目标身份的组件目录完成save与publish，读取list中的published_manifest和publication_ref，核对component_id/title/icon以及load取得的冻结文件。save草稿不会产生可打开入口；发布失败/未知时先查原receipt，不宣称交付。
主页“组件”自动读取同一已发布目录，使用title与icon生成可打开入口，不应逐组件硬编码；设置“模块功能预览”的组件区读取同一目录，仅预览，不可点击跳转。新发布和返回页面后的刷新应自动出现条目。入口加载必须仍通过宿主load与当前身份/发布版本围栏，不拼接文件路径或只贴静态按钮。
平台随APK提供默认组件时，构建流程必须同时带入完整冻结材料，并由受信宿主在各身份目录初始化时原子注册。只补不存在的ID，绝不覆盖该身份已有草稿/发布/用户修改，目录满时不挤掉用户组件。日志user.journal是该路径的范例；普通北辰自编组件仍走已有save/publish工具，不开放平台初始化接口。
交付验收至少包括：新身份自动注册、旧身份补缺且重开幂等、既有同ID不被覆盖、未发布草稿无入口、主页有正确标题图标且可load、设置预览同源且不可跳转。记录源码/合同测试、SDK编译和设备实际点击分别证明了什么，不能以材料测试冒充入口实际存在。

## 页面接口与任务归属
从 /host/bridge.js 导入 invokeHost 和 onForegroundChange。SDK随APK提供，不是用户材料文件；调用形式为 await invokeHost(operation,payload)。宿主收到的消息只接受主frame、当前页面独立origin、当前身份epoch及声明API。scope、来源组件、publication和任务端口由宿主绑定，不由JS传入。
apis 为空可编写纯本地工具；有工作台功能时只能声明下面五个真实接口。未知接口拒绝，不把北辰工具、身份管理、目录发布或文件操作加进页面bridge。
- workbench.task.submit: caller_idempotency_key（1至200个可见ASCII字符）、goal、acceptance_contract 必填；可给 external_task_ref、context、business_input。acceptance_contract={summary,criteria}，criteria为非空字符串数组，可补 forbidden_outcomes、output_schema_ref。原schema_version、operation、task_port_ref由宿主填入；自编页不接受 task_files/asset_bindings。工作台独立渠道未设置、未启用或来源未激活时保持真实错误，不借北辰或灵感的来源运行。
- workbench.task.get: {execution_ref}，只能查本组件已接纳的精确任务。
- workbench.task.cancel: {caller_idempotency_key,execution_ref,reason}，必须来自明确停止动作；取消申请不等于物理执行已终止。
- workbench.terminal_report.pull: {execution_ref,limit:1}，不能拉其他组件或北辰的结果队列。
- workbench.terminal_report.ack: {caller_idempotency_key,report_ref,disposition,reason?}；业务完成解析、校验并实际采用后才以accepted确认精确报告，拒绝结果须给真实原因。观察和预览不能代替消费者确认。
返回值是原StandardTask结构，不是虚构的文本completion。submit检查 admitted/disposition/execution_ref/error；admitted只表示接纳。后续跟踪精确execution_ref，终态读取报告并核对来源。读错误、超时、响应丢失或身份切换均不能推断“没有执行”；不换幂等键自动重投。宿主会隔离不同组件的键和执行归属，组件不能自行挑选别人的端口。新版发布后旧现场不得新提交，但原任务查询、明确取消与精确回执处理保留其原归属。

## 展示生命周期与标准范本
onForegroundChange(active=>...) 返回取消订阅函数；隐藏时停止无关计时器、动画和渲染监听，恢复时读取现有状态。不要在隐藏、dispose、返回或失焦时调用task.cancel。任务执行、身份关闭、进程真实死亡是不同边界；不承诺杀进程后自动续跑。页面保留用户草稿与结果，不用重新进入伪造新任务。
SDK把显示档写入 document.documentElement.dataset.displayPercent，支持50/75/100/125/150；CSS按固定档设角色尺寸，不以视口宽度缩小字体。使用语义按钮、明确标签、可滚动布局和至少48dp目标，不叠加应用外层标题导航。
内置灵感生成是业务范本：原模板/多轮/重生成/组合controller与view保留，Android host adapter只提供显式范围接口；独立workbench提交、精确轮询、报告业务校验、状态采用后ACK的顺序不变。其scene.status元数据只是安全状态投影，不是任意业务文档或跨进程完整恢复存储。只有该内置组件有受信图片选择扩展，自编页不继承该权限。

最小本地页面使用三文件：index.html 引用 styles.css 和 main.js；main.js 从 /host/bridge.js 导入需要的函数，绑定已有DOM按钮；apis=[] 时不调用工作台。完整任务组件必须另测参数校验、真实受理、来源隔离、取消/未知结果以及报告采用后ACK，不能以能显示HTML代替完整验证。
"""
