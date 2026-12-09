[返回首页](../README.md) · [自行构建](./build.md) · [三星对应源码重建说明](../native/journal-sdocx/BUILD.md)

# 日志原页与三星转换器

文本日志和引用式日志本都按页阅读。照片或笔记由 Android 文件选择器逐文件授权；日志清单不存原件副本。支持静态 PNG/JPEG 和可识别的部分 Samsung Notes、华为笔记页，不按扩展名承诺所有厂商版本。源缺失、权限撤销、离线、内容变化或页面不能还原时保留原页位置并明确提示。机械渲染不调用模型或 OCR，也不自动处理图片方向；云文件仍受其提供方的可用性限制。

明确选择页面并发起北辰整理时，只有该本当前版本和所选页面进入独立整理会话。使用的是用户当前已配置的模型，服务商的资料处理规则仍适用。整理稿和独立审阅单写到授权工作区的 `beichendata/documents`；不改原件，也不覆盖同名文件。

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
