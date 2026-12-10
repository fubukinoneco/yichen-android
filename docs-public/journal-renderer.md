[返回首页](../README.md) · [自行构建](./build.md) · [三星对应源码重建说明](../native/journal-sdocx/BUILD.md)

# 手写笔记：看原页，留新稿

文本日志和引用式日志本都按页阅读。照片或笔记由 Android 文件选择器逐文件授权；日志清单不存原件副本。支持静态 PNG/JPEG 和可识别的部分 Samsung Notes、华为笔记页，不按扩展名承诺所有厂商版本。源缺失、权限撤销、离线、内容变化或页面不能还原时保留原页位置并明确提示。机械渲染不调用模型或 OCR，也不自动处理图片方向；云文件仍受其提供方的可用性限制。

## 两种用法

| 你想做什么 | 从哪里开始 | 最后得到什么 |
| --- | --- | --- |
| 让北辰整理已发送的笔记 | 北辰对话 →「+」→ 选照片、页图或受支持的三星 `.sdocx`、华为 `.hinote` 原件。发送时写要求，或稍后在同一对话指定刚发的材料。 | 不用先建日志。仅发送附件不会自动整理；明确要求转换为正式文档时，分别保存 Word 整理稿和审阅单。 |
| 把多页照片或平板原件保存为可编辑的正式稿 | 日志 →「导入原件」→ 选照片或一份受支持的厂商笔记 →「编订日志」核对页序 →「保存日志」。打开日志，在「整理设置」选格式，点「AI 整理」。 | 另开北辰对话，依次处理这本日志**当前版本的全部页面**，并分别写出整理稿与审阅单。只想整理部分页，可先将所需页编为一本。 |

机械转页与局部渲染在设备上完成，不调用模型。发起整理后，模型才会按任务和授权读取所需内容。使用外部模型时，读取的页图可能进入服务商请求；不应把不宜外发的材料交给外部模型。新稿写到已授权工作文件夹下的 `beichendata/documents`，不会改写原件或覆盖同名文件。可按回复里核实的文件名和相对位置去系统文件管理器取稿。

**整理手写图页可直读，也可用视觉转述。** 在 0.2.7 中，未开启视觉转述时原页图发给支持读图的主模型，不要求渠道另行标注图像输入。开启后，选定的视觉辅助模型获得实际页图，主模型收到带页号的转述而不是原页。转述失败不会改发给主模型；转述也不等于已经辨认每个字。重要内容请核对原件。纯文本日志不需要视觉模型。

## 0.2.6：在同一对话继续整理

0.2.5 的同会话历史图整理保留；0.2.6 接受受支持的三星、华为原件。例如发完原件后说「请把我刚发的那份三星笔记按原页顺序整理成一份 Word 正稿，另给我一份待核对清单」。多份材料按发送顺序读取，每份厂商原件按可见页序展开；需要时读取同页局部。按扩展名识别的任意 ZIP 并不是受支持原件。范围不清时先确认，找不到时请重选或重发，不用其他图片顶替。

- **本机普通聊天**：分别保存 DOCX 整理稿与 DOCX 审阅单，不需要另建日志。同一次整理中的两份新稿均保存并核验后，默认作为聊天附件回发，无需另行指定交付；不会打开或替换同名旧稿。附件仍未出现时，按本次保存回执给出的文件名，在已授权工作文件夹的 `beichendata/documents` 中核对。
- **日志阅读页**：选中日志本并发起「AI 整理」，与普通聊天的取材范围分开；默认同样分别导出两个 DOCX，需要原生格式时在发起前选择。不改写日志本及导入的原件。
- **查看聊天附件**：单击图片看详情，再点图片可切换全屏；可交给系统处理的文件可直接打开。长按附件按实际可用性打开、另存或查详情。只有用户执行相应操作时才交给选定的外部应用；若已失权或原件不可用，应用会提示。
- **重开本次 DOCX 附件**：退出后重新打开应用，即使临时附件快照已清理，只要系统文件授权仍有效，且原稿的文件标识和内容都没变，新交付的 DOCX 卡仍可打开或另存。遇到授权撤回、文件被替换或删除时，不从同名文件顶替；按当次保存回执核对。
- **保留旧日志**：更新后重新打开或刷新读不到页的旧记录，仍能访问且未改变的原件不需要重新导入。刷新不覆盖已保存内容或未保存草稿。若权限已经失效，需重新授权。
- **三星原页提示**：可读取的高密度笔迹页范围扩大，但页复杂度、处理时间和输出尺寸仍有限。链接文字可保留为可见文字，不保留链接跳转。遇到文字近似或缺字，尤其留意中文、特殊字体、表情和重叠文字；可以用 Samsung Notes 导出的 PDF 或清晰页图复核。没有近似提示也不是逐字保真保证，读不到的页不会当成空白继续。
- **华为内嵌 PDF**：受支持的华为笔记在查看内嵌 PDF 页时，页尺寸和画面从同一次打开的页获取，避免重复开页导致无法渲染。局部、翻页和旧日志重开仍受原件权限和格式支持范围限制。

### 长笔记与失败回执

按页整理时，先看整页，再按需看小字所在区域。已看清的区域无需反复读取。为下一批腾出空间时，当前待读的授权页图会与对应的工具回执一起保留；如果无法成对保留，就停止并提示，而不是继续生成缺页稿。上下文不足时，可缩小页段或来源范围，在同一北辰对话说「继续整理刚才那份笔记的第 3 至 5 页，已经保存的稿件不用重写」。重新发起后仍须核对材料是否可读，不能假定上次的全部内容都在上下文里。

同一次整理中，如果同一页的同一范围和尺寸的图像已送达且原件仍可读，相同请求默认只提示「没有新图」，不再次送入相同像素。需辨认小字，可以指定新的局部；确需复核相同画面，可以明确要求重看。送达回执只能证明图曾送入，不代表模型已经辨认每个字。

本机按可识别的原页图尺寸估算上下文占用，不把图片编码当成大段文本，也不因此降低图像清晰度。这是本地估算，不保证服务端接受每一页；处理长笔记仍需留意模型限制、回执和实际可读范围。

多页笔记可以边读边留稿：在同一次整理里，将这一页看清的文字、数字、列表与表格留作可编辑内容，疑点归入独立审阅内容，再翻下一页。留存在当前整理中的内容还不是已保存的文档；要用最终回执确认两份稿件。重新开始整理时，不要假定上一次暂留的内容还能读到。

准备下一次模型请求时，某项临时工具说明自然到期，应用可重新确认当前可用的工具，而不是沿用过期授权。权限被撤回、原件失效或工具范围变化时，仍需看回执或重新授权，不是所有中断都能自行恢复。

只有整理确实等你提供缺少的决定且等待过期时，才提示补充。模型服务拒绝请求、模型或工具超时及运行额度停止不是同一种情况；按实际提示处理，不要把这些情况当成需要重发原件。工具参数被拒且回执明确未写入时，可按提示纠正；已成功保存的文件无需再写。若回执无法确认是否写入，先到已授权的工作文件夹核对，再决定如何继续，不要直接重试写入。

这两处整理入口不包含独立工作台对话。视觉辅助转述和 OCR 不是这一流程的原页像素输入。

## 一个实测案例

0.2.4 的正式版验收使用了一本两页合成日志：第一页写了 2030 年的两个日期，第二页写了 42 元预算。测试在 Google Android 14 模拟器上从阅读页发起一次真实整理，整理稿和审阅单均以 DOCX 保存并重新打开；稿件中能找到原文的年份和金额。这是旧版日志阅读页的用法示例，不代表新版聊天原件整理或所有手写内容均通过验证。

<a href="./images/journal/android-reading.png"><img src="./images/journal/android-reading.png" width="224" alt="合成日志第一页及 AI 整理按钮"></a>
<a href="./images/journal/android-fullscreen.png"><img src="./images/journal/android-fullscreen.png" width="224" alt="同一日志第二页全屏，显示原文 42 元预算和底部翻页控件"></a>

*两张均为正式 APK 的原生截屏，展示的是整理前的日志，不是 Word 稿的预览图。* 三星和华为的公开原件另外做了离线导入、翻页及局部放大验收，没有把那些原件发给模型，也没有在这里展示第三方笔记正文。

## 三星组件、许可和来源

三星转换器作为独立 Android 可执行文件运行，不作为 JNI 加载。它和 Android 适配器采用 [GPL-3.0](../native/journal-sdocx/COPYING)；独立应用和其他组件仍分别适用各自的许可。

- 上游：[sdocx-cli v1.0.1](https://github.com/twangodev/sdocx/releases/tag/sdocx-cli-v1.0.1)，其中的 `sdocx` 库为 `1.1.0`。
- [固定上游源码 ZIP](https://codeload.github.com/twangodev/sdocx/zip/refs/tags/sdocx-cli-v1.0.1) 的 SHA-256：`0445861f257cad676a09184e66add1f7978b33d362a96142ca92db29f76d797e`。
- 仓库保留[适配器](../native/journal-sdocx/src/main.rs)、[依赖锁](../native/journal-sdocx/Cargo.lock)和[构建脚本](../scripts/journal_sdocx_dist.py)。该脚本会核对上游与每个 crate 的 SHA-256；本仓库不跟踪上游样本、缓存或构建过的三星可执行文件。
- APK 内的 `assets/third_party/journal_sdocx/source.zip` 提供对应源码、依赖源包、许可证和可离线重建的脚本；其旁有 `distribution.json` 和 `LICENSE`。不需要私有仓库、维护者专用目录或正式 APK 签名密钥。

## 为开发 APK 构建三星转换器

延续 [Windows 源码构建指南](./build.md)中的 `$Source`、`$PythonPath` 和 `$AndroidSdk` 变量。使用官方 [Rustup](https://rustup.rs/) 和 [Android SDK Manager](https://developer.android.com/studio/command-line/sdkmanager) 准备 Rust 1.95.0、两个 Android target 和 NDK r27c（`27.2.12479018`）。如果已备好这些工具，不必重复安装。

```powershell
rustup toolchain install 1.95.0 --profile minimal --target aarch64-linux-android --target x86_64-linux-android
$Rust = (& rustup run 1.95.0 rustc --print sysroot).Trim()
$Ndk = Join-Path $AndroidSdk 'ndk/27.2.12479018'
Set-Location -LiteralPath $Source
$Inputs = Join-Path $Source '.cache/journal-inputs'
New-Item -ItemType Directory -Path $Inputs -Force | Out-Null
$Upstream = Join-Path $Inputs 'sdocx-cli-1.0.1-source.zip'
if (-not (Test-Path -LiteralPath $Upstream)) {
    $Partial = "$Upstream.$([Guid]::NewGuid().ToString('N')).partial"
    curl.exe --fail --location --output $Partial 'https://codeload.github.com/twangodev/sdocx/zip/refs/tags/sdocx-cli-v1.0.1'
    if ($LASTEXITCODE -ne 0) { throw 'Upstream source download failed.' }
    if ((Get-FileHash -LiteralPath $Partial -Algorithm SHA256).Hash.ToLowerInvariant() -cne '0445861f257cad676a09184e66add1f7978b33d362a96142ca92db29f76d797e') {
        throw 'Upstream source SHA-256 mismatch.'
    }
    Move-Item -LiteralPath $Partial -Destination $Upstream
}
& $PythonPath -B .\scripts\journal_sdocx_dist.py --upstream-zip $Upstream --toolchain $Rust --ndk $Ndk --sysroot $Rust --fetch-missing
if ($LASTEXITCODE -ne 0) { throw 'Samsung renderer build failed.' }
```

同时构建 arm64-v8a 和 x86_64，产物及源码包都写入 `.cache/journal-sdocx/package`。后续 Android 构建只把所选 ABI 打进 APK；若已有锁定源包，可省略 `--fetch-missing` 进行离线重建。确认准备完成后回到[开发 APK 构建步骤](./build.md#4-构建开发-apk)。
