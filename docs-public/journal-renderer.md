[返回首页](../README.md) · [自行构建](./build.md) · [三星对应源码重建说明](../native/journal-sdocx/BUILD.md)

# 手写笔记：看原页，留新稿

文本日志和引用式日志本都按页阅读。照片或笔记由 Android 文件选择器逐文件授权；日志清单不存原件副本。支持静态 PNG/JPEG 和可识别的部分 Samsung Notes、华为笔记页，不按扩展名承诺所有厂商版本。源缺失、权限撤销、离线、内容变化或页面不能还原时保留原页位置并明确提示。机械渲染不调用模型或 OCR，也不自动处理图片方向；云文件仍受其提供方的可用性限制。

## 两种用法

| 你想做什么 | 从哪里开始 | 最后得到什么 |
| --- | --- | --- |
| 问一张纸上的内容，或让北辰把几行手写字整理成提纲 | 北辰对话 →「+」→ 选照片或导出的页图 → 在同一条消息写要求，点发送。例如：「请先读这张图，保留各项数字和单位，看不清的地方标出来。」 | 回复留在当前聊天。模型需能读图，并实际读取本次上传的图片；这条路径不会自动建日志或生成一对 Word 文件。三星、华为原生笔记请走下一行的入口。 |
| 把多页照片或平板原件保存为可编辑的正式稿 | 日志 →「导入原件」→ 选照片或一份受支持的厂商笔记 →「编订日志」核对页序 →「保存日志」。打开日志，在「整理设置」选格式，点「AI 整理」。 | 另开北辰对话，依次处理这本日志**当前版本的全部页面**，并分别写出整理稿与审阅单。只想整理部分页，可先将所需页编为一本。 |

原页读取与放大在设备上完成，不用模型。点「AI 整理」后，模型才会按任务和授权读取所需内容；使用外部模型时，所读内容受所选服务商的数据处理规则约束。新稿默认写到已授权工作文件夹下的 `beichendata/documents`，不会改写原件或覆盖同名文件。0.2.4 的聊天回复显示可选中的文件名和相对路径，取文件请用系统文件管理器，没有聊天附件下载按钮。

**整理手写图页时不用另配一个视觉模型。** 日志要求北辰的主对话模型本身支持并声明图像输入，而且直接看原图，而不是把另一个模型的文字转述当原稿。已配置视觉辅助转述时，在北辰模型设置中将「视觉辅助模型」选为「不使用」，并选用能读图的主对话模型。纯文本日志不需要视觉模型。

## 0.2.5：从普通对话继续整理

从 0.2.5 起，发过图片后，可以在同一北辰对话中明确指定要整理的历史图，例如「请把我在这个对话里最后发的三张手写图整理成一份 Word 正稿和一份审阅单」。使用已经发送、仍可读取的本机图片，按发送顺序逐页核对。范围不清时先确认；原图过期、内容看不清或当前主模型不支持直接看图时，请重新发送清晰原图或调整模型，不用其他图片顶替。

- **本机普通聊天**：单独交付一份 DOCX 整理稿和一份 DOCX 审阅单，在已授权工作文件夹的 `beichendata/documents` 中查找，不需要另建日志。
- **日志阅读页**：选中日志本并发起「AI 整理」，与普通聊天的取材范围分开；默认同样分别导出两个 DOCX，需要原生格式时在发起前选择。不改写日志本及导入的原件。
- **查看聊天附件**：单击图片看详情，再点图片可切换全屏；可交给系统处理的文件可直接打开。长按附件按实际可用性打开、另存或查详情。只有用户执行相应操作时才交给选定的外部应用；若已失权或原件不可用，应用会提示。

## 一个实测案例

0.2.4 的正式版验收使用了一本两页合成日志：第一页写了 2030 年的两个日期，第二页写了 42 元预算。测试在 Google Android 14 模拟器上从阅读页发起一次真实整理，整理稿和审阅单均以 DOCX 保存并重新打开；稿件中能找到原文的年份和金额。这个例子说明从原文到文件的交付，不代表所有手写内容都能正确识别，也不是 0.2.5 普通对话入口的验收。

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
