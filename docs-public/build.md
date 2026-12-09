# Windows PowerShell 源码构建

适用版本：`0.2.4`，`versionCode = 87`。源码仓库为 [fubukinoneco/yichen-android](https://github.com/fubukinoneco/yichen-android)，与 Windows 桌面端主仓库 `fubukinoneco/yichen` 独立维护。

只想安装使用时，优先在本仓库的 [Releases](https://github.com/fubukinoneco/yichen-android/releases) 下载完整签名 APK。完整 APK 包含语音识别、语音合成和唤醒模型，不需要另行下载模型。下面的步骤面向需要自行构建的开发者；开发签名包不能直接覆盖官方正式签名安装。

源码不包含任何模型权重。词表、词典、FST、模型清单和第三方许可保留在源码中；权重由你从固定上游地址下载到本机。不要把下载的 `.onnx`、构建缓存、签名文件或个人配置提交到仓库。

## 1. 准备 Windows 与下载源码

使用 Windows 10/11 x64 和系统自带的 Windows PowerShell 5.1，或 Windows 上的 PowerShell 7。以下示例在同一个 PowerShell 窗口中依次执行。工具目录可修改，但应选择你有写入权限的目录；源码建议使用较短路径。

先从 [Git 官方 Windows 下载页](https://git-scm.com/install/windows) 下载并安装 x64 Git for Windows。安装时保留从命令行使用 Git 的选项。再从 [GitHub CLI 官方页面](https://cli.github.com/) 下载 Windows MSI，安装完成后重新打开 PowerShell，确认 `git --version` 和 `gh --version` 可执行。已有可访问私有仓库的 Git 凭据时，可跳过 GitHub CLI 安装与登录步骤。

首次使用 GitHub CLI 时，通过浏览器授权登录有仓库权限的账号；不要把 token 写进 URL、命令、脚本或文档。[GitHub CLI 登录说明](https://cli.github.com/manual/gh_auth_login)

```powershell
gh auth login --hostname github.com --git-protocol https --web
if ($LASTEXITCODE -ne 0) { throw 'GitHub login failed.' }
gh auth setup-git
if ($LASTEXITCODE -ne 0) { throw 'Git credential setup failed.' }

$Source = 'C:\src\yichen-android'
git -c core.longpaths=true clone --branch v0.2.4 --depth 1 https://github.com/fubukinoneco/yichen-android.git $Source
if ($LASTEXITCODE -ne 0) { throw 'Clone failed. Check repository access and the release tag.' }
git -C $Source config core.longpaths true
if ($LASTEXITCODE -ne 0) { throw 'Local Git configuration failed.' }
Set-Location -LiteralPath $Source
```

上面的命令在 `v0.2.4` 标签发布后可用。如果不用 Git，可在浏览器选择对应源码版本，再使用 `Code > Download ZIP`，解压后把 `$Source` 设为包含 `settings.gradle.kts` 的目录。

## 2. 安装明确版本的构建工具

| 工具 | 本版本要求 |
| --- | --- |
| JDK | 17，包含 `java.exe` 与 `javac.exe` |
| Node.js | `24.22.1`，使用同一分发包里的 npm |
| Gradle | `8.13` |
| Android SDK | `platforms;android-35`、`build-tools;36.0.0`；安装设备时另用 `platform-tools` |
| 构建机 Python | 标准 CPython `3.13.x`，不要使用 3.14/3.15 或仅有最小标准库的 embeddable ZIP |
| 项目插件 | AGP `8.13.2`、Kotlin `2.2.21`、Chaquopy `17.0.0`，已在源码中固定，不需全局安装 |

以下示例使用独立工具目录，不修改系统 `PATH` 或系统 SDK。已有满足要求的工具时，不必重复下载，直接在第 4 节填写其绝对路径即可。首次执行前阅读脚本和各工具的许可条款；Android SDK 许可由你交互确认。

### 2.1 设置下载目录与校验函数

```powershell
$ErrorActionPreference = 'Stop'
[Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
$Tools = Join-Path $env:USERPROFILE 'yichen-tools'
$Downloads = Join-Path $Tools 'downloads'
New-Item -ItemType Directory -Path $Downloads -Force | Out-Null

function Get-ToolArchive([string]$Url, [string]$Name, [string]$Sha256) {
    $File = Join-Path $Downloads $Name
    if (Test-Path -LiteralPath $File) {
        if ((Get-FileHash -LiteralPath $File -Algorithm SHA256).Hash.ToLowerInvariant() -cne $Sha256) {
            throw "Existing download has the wrong SHA-256: $File"
        }
        return $File
    }
    $Partial = "$File.$([Guid]::NewGuid().ToString('N')).partial"
    try {
        Invoke-WebRequest -UseBasicParsing -Uri $Url -OutFile $Partial
        if ((Get-FileHash -LiteralPath $Partial -Algorithm SHA256).Hash.ToLowerInvariant() -cne $Sha256) {
            throw "Download SHA-256 mismatch: $Url"
        }
        [IO.File]::Move($Partial, $File)
    } finally {
        if (Test-Path -LiteralPath $Partial) { Remove-Item -LiteralPath $Partial -Force }
    }
    return $File
}
```

### 2.2 JDK 17、Node 与 Gradle

JDK 使用 [Microsoft 官方 OpenJDK 17 x64 ZIP](https://learn.microsoft.com/en-us/java/openjdk/download#openjdk-17)；Node 使用 [官方 24.22.1 归档](https://nodejs.org/en/download/archive/v24.22.1)，校验值来自其 [官方 SHASUMS](https://nodejs.org/dist/v24.22.1/SHASUMS256.txt.asc)；Gradle 使用 [官方分发](https://gradle.org/releases/)及 [8.13 SHA-256](https://downloads.gradle.org/distributions/gradle-8.13-bin.zip.sha256)。这些是独立工具下载，不是修改项目插件版本。

```powershell
$JdkZip = Get-ToolArchive 'https://aka.ms/download-jdk/microsoft-jdk-17.0.21.0.2-windows-x64.zip' 'microsoft-jdk-17.0.21.0.2-windows-x64.zip' '49154292866386b2f4f09a3ecf3be07ab80a419149c84ec1d4419b9eec9e4b64'
Expand-Archive -LiteralPath $JdkZip -DestinationPath (Join-Path $Tools 'jdk17')
$JdkDirectories = @(Get-ChildItem -LiteralPath (Join-Path $Tools 'jdk17') -Directory | Where-Object { Test-Path -LiteralPath (Join-Path $_.FullName 'bin/java.exe') })
if ($JdkDirectories.Count -ne 1) { throw 'Cannot locate the extracted JDK. Set JavaHome manually.' }
$JavaHome = $JdkDirectories[0].FullName

$NodeZip = Get-ToolArchive 'https://nodejs.org/dist/v24.22.1/node-v24.22.1-win-x64.zip' 'node-v24.22.1-win-x64.zip' 'd2046d28c2c3dcd211ac5145c0bf30e2047ef9dfb306693c8c6e2eccd8b95fa5'
Expand-Archive -LiteralPath $NodeZip -DestinationPath $Tools
$NodePath = Join-Path $Tools 'node-v24.22.1-win-x64/node.exe'

$GradleZip = Get-ToolArchive 'https://downloads.gradle.org/distributions/gradle-8.13-bin.zip' 'gradle-8.13-bin.zip' '20f1b1176237254a6fc204d8434196fa11a4cfb387567519c61556e8710aed78'
Expand-Archive -LiteralPath $GradleZip -DestinationPath $Tools
$GradleHome = Join-Path $Tools 'gradle-8.13'
```

`Expand-Archive` 未使用 `-Force`。如果目标目录已有文件，请复用已安装路径或另选空目录，不要覆盖自己已有的工具。

### 2.3 标准 Python 3.13

构建解释器的主、次版本须与 APK 中的 Python 一致，补丁版本不要求相同。[Chaquopy buildPython 说明](https://chaquo.com/chaquopy/doc/17.0/android.html#buildpython)

下面使用仍提供 Windows 安装器的 [Python 3.13.17 官方 64 位完整安装器](https://www.python.org/downloads/release/python-31317/)，安装到独立目录并包含 pip，不添加全局 `PATH` 或 launcher。后续 3.13 安全补丁可能仅提供源码，不能据此改用 3.14/3.15；使用其他受维护的 3.13 发行版时自行确认其来源与安全更新。安装选项参见 [Python Windows 官方说明](https://docs.python.org/3.13/using/windows.html#installing-without-ui)。

```powershell
$PythonInstaller = Get-ToolArchive 'https://www.python.org/ftp/python/3.13.17/python-3.13.17-amd64.exe' 'python-3.13.17-amd64.exe' '5da012101ba2e17113a9a1cd901e9ce1441086f2b7ecb5de06ec94163899a190'
$PythonDirectory = Join-Path $Tools 'Python313'
$InstallerArguments = "/passive InstallAllUsers=0 TargetDir=`"$PythonDirectory`" PrependPath=0 Include_launcher=0 Include_test=0 Include_pip=1"
$Installer = Start-Process -FilePath $PythonInstaller -ArgumentList $InstallerArguments -Wait -PassThru -WindowStyle Hidden
if ($Installer.ExitCode -ne 0) { throw "Python installation failed or requires a restart: $($Installer.ExitCode)" }
$PythonPath = Join-Path $PythonDirectory 'python.exe'
& $PythonPath --version
if ($LASTEXITCODE -ne 0) { throw 'Python is unavailable.' }
```

不需要在宿主机执行 `pip install -r requirements-android.txt`。仓库自带 `wheels/*.whl`，Chaquopy 会为 APK 使用本地 wheel 集，项目 pip 配置是 `--no-index`。

### 2.4 Android SDK

先阅读并接受 [Android 官方下载页](https://developer.android.com/studio#command-line-tools-only) 的 SDK 条款，再下载下面的 Windows Command-Line Tools。解压后的结构必须是 `android-sdk/cmdline-tools/latest/bin/sdkmanager.bat`，而不是把 `bin` 直接放到 `cmdline-tools` 下。[官方 sdkmanager 用法](https://developer.android.com/tools/sdkmanager)

```powershell
$AndroidSdk = Join-Path $Tools 'android-sdk'
$SdkZip = Get-ToolArchive 'https://dl.google.com/android/repository/commandlinetools-win-15859902_latest.zip' 'commandlinetools-win-15859902_latest.zip' '90ae805d20434428bffcb699c290860f19bb5f66a67e6b330067e3de801fb04a'
$SdkUnpacked = Join-Path $Tools 'android-cli-unpacked'
Expand-Archive -LiteralPath $SdkZip -DestinationPath $SdkUnpacked
New-Item -ItemType Directory -Path (Join-Path $AndroidSdk 'cmdline-tools') -Force | Out-Null
Copy-Item -LiteralPath (Join-Path $SdkUnpacked 'cmdline-tools') -Destination (Join-Path $AndroidSdk 'cmdline-tools/latest') -Recurse

# Only this PowerShell process and its children see these settings.
$env:JAVA_HOME = $JavaHome
$env:PATH = "$JavaHome\bin;$env:PATH"
$env:ANDROID_USER_HOME = Join-Path $Tools 'android-user'
$SdkManager = Join-Path $AndroidSdk 'cmdline-tools/latest/bin/sdkmanager.bat'
& $SdkManager "--sdk_root=$AndroidSdk" --licenses
if ($LASTEXITCODE -ne 0) { throw 'SDK license acceptance failed.' }
& $SdkManager "--sdk_root=$AndroidSdk" --install 'platforms;android-35' 'build-tools;36.0.0' 'platform-tools'
if ($LASTEXITCODE -ne 0) { throw 'SDK package installation failed.' }
```

Gradle 直接打包源码中已有的两种 ABI 的 `libyichen_identity_bridge.so` 和 `libyichen_planning_domain.so`，以及 `third_party/sherpa-onnx/1.13.4/sherpa-onnx-1.13.4.aar`。这些库不在本指南中重新编译。三星笔记独立转换器需要 NDK r27c 和 Rust 1.95.0，按[日志转换器构建说明](./journal-renderer.md#为开发-apk-构建三星转换器)准备并构建，不需要 Android Studio、CMake 或模拟器。

## 3. 下载精确模型到精确路径

先阅读 `app/src/main/assets/speech_models/THIRD_PARTY_NOTICES.md` 及各模型目录内许可。模型自身的许可与项目代码许可不是一回事。以下所有目标路径都相对于 `$Source`。

推荐直接运行仓库辅助脚本。该命令只为当前脚本进程设置执行策略，不修改系统或用户的持久执行策略。

```powershell
Set-Location -LiteralPath $Source
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\setup-models.ps1
if ($LASTEXITCODE -ne 0) { throw 'Model setup failed. Do not continue to the build.' }
```

辅助脚本读取 `vendor/core/llm_core/local_deploy/speech_models.json` 和 `app/src/main/assets/voice_wake/kws-zh3m/install.json`。它先核验所有已有权重和支持文件的大小、SHA-256，再只下载缺失的 `.onnx`。任何现存文件不符、支持文件缺失或下载校验失败都会停止；不会覆盖不符的用户文件。下载使用唯一 `.partial` 临时文件，校验通过后才落位。唤醒归档只解出缺失的三个指定 ONNX 成员，不会整包解压到源码目录。

### 3.1 识别与合成

| 模型 | 精确下载 URL | 目标文件 |
| --- | --- | --- |
| STT SenseVoice Small INT8 | [固定 revision 的 model.int8.onnx](https://huggingface.co/csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17/resolve/2365baeacb507f821a0c8120fcee3d484dba7a07/model.int8.onnx?download=true) | `app/src/main/assets/speech_models/sensevoice-zh-int8/model.int8.onnx` |
| TTS VITS AISHELL-3 INT8 | [固定 revision 的 vits-aishell3.int8.onnx](https://huggingface.co/csukuangfj/vits-zh-aishell3/resolve/e3e808eaab2385b812286c6707323362251bba65/vits-aishell3.int8.onnx?download=true) | `app/src/main/assets/speech_models/vits-aishell3-zh-int8/model.int8.onnx` |

注意 TTS 上游文件名是 `vits-aishell3.int8.onnx`，落位时必须改成项目要求的 `model.int8.onnx`。

| 目标模型 | 大小（bytes） | SHA-256 |
| --- | ---: | --- |
| STT `model.int8.onnx` | 239233841 | `c71f0ce00bec95b07744e116345e33d8cbbe08cef896382cf907bf4b51a2cd51` |
| TTS `model.int8.onnx` | 39870124 | `5ef667dbbe0795688da93d779828cf38e6ad8ef8e82aa7dc5804873a50556057` |

### 3.2 唤醒模型

下载 [sherpa-onnx 官方固定 mobile 归档](https://github.com/k2-fsa/sherpa-onnx/releases/download/kws-models/sherpa-onnx-kws-zipformer-wenetspeech-3.3M-2024-01-01-mobile.tar.bz2)。归档大小为 `15292881` bytes，SHA-256 为 `b812a043aef628a6915f89cb9a94e55f8e87e89ff904b516f822d7e0a3e6de2b`。三个成员共同的归档前缀是 `sherpa-onnx-kws-zipformer-wenetspeech-3.3M-2024-01-01-mobile/`，目标目录是 `app/src/main/assets/voice_wake/kws-zh3m/`。

| 归档前缀后的文件名，同时也是目标文件名 | 大小（bytes） | SHA-256 |
| --- | ---: | --- |
| `encoder-epoch-12-avg-2-chunk-16-left-64.int8.onnx` | 3990821 | `4ded45b30961270f2a9a64bede4569b324c36d4f3a772c1b35bb70a244150675` |
| `decoder-epoch-12-avg-2-chunk-16-left-64.onnx` | 675349 | `fb581d6734511676e246e0dff2fea01b31b0913176cb3ca64576dbab0a177774` |
| `joiner-epoch-12-avg-2-chunk-16-left-64.int8.onnx` | 65242 | `f79760052b87239e325f0567c752ad3130b30d92effb847d4307743c20c59a24` |

不要使用归档中较大的非 INT8 encoder 替代指定文件，也不要把 test WAV、测试关键词或其他成员覆盖到项目资源里。Windows 10/11 自带的 `tar.exe` 负责此归档的定向解压。

手动下载时同样先用 `Get-FileHash -Algorithm SHA256 -LiteralPath <文件>` 对照以上校验值，确认大小后才放入目标目录。仅下载网页、Git LFS 指针或缺损文件不能参与构建。仅想离线检查已有模型时运行：

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\setup-models.ps1 -VerifyOnly
if ($LASTEXITCODE -ne 0) { throw 'Model verification failed.' }
```

## 4. 构建开发 APK

先完成[三星转换器构建](./journal-renderer.md#为开发-apk-构建三星转换器)。Gradle 会检查所选 ABI、对应源码资产及适配器版本；开发 APK 构建命令不会代替你下载依赖或编译转换器。

同一个 PowerShell 窗口中，前面的 `$JavaHome`、`$AndroidSdk`、`$GradleHome`、`$NodePath` 和 `$PythonPath` 已指向工具。重新开窗口后需要重新设置这五个绝对路径。`JavaHome` 表示 JDK 根目录，也可用参数别名 `-JAVA_HOME`；`NodePath`、`PythonPath` 必须指向具体 EXE。路径含空格可以使用，不需要作者机器上的任何目录或预先存在的 `.cache`。

```powershell
Set-Location -LiteralPath $Source
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\build-source.ps1 `
    -JavaHome $JavaHome `
    -AndroidSdk $AndroidSdk `
    -GradleHome $GradleHome `
    -NodePath $NodePath `
    -PythonPath $PythonPath `
    -Abi arm64-v8a
if ($LASTEXITCODE -ne 0) { throw 'Source build failed.' }
```

构建脚本不下载或安装 JDK、SDK、Node、Gradle、Python 或模型；路径、版本、SDK 包、预编译库或模型不符时直接停止。它不会修改全局环境、调用设备安装、正式发布或正式签名流程。

脚本依次完成：模型完整性检查、`web` 中的 `npm ci`、`web/chart-renderer/build.mjs`、`web/build.mjs`、Gradle `:app:assembleDebug`。首次 npm/Maven/Gradle 插件解析仍需要联网；仓库中的 wheel 与 AAR 不是替代 npm/Maven 缓存。脚本自动新建 `.cache/source-build/`，隔离 Gradle、Android 用户目录、npm、pip 与临时文件，结束时恢复它改动过的当前进程环境变量。`app/build`、`web/node_modules` 等仍是正常的仓库内构建产物。

ARM64 输出为：

```text
dist/source/arm64-v8a/yichen-android-0.2.4-source-debug.apk
```

构建 x86_64 模拟器包时，重新运行同一命令并改为 `-Abi x86_64`，输出位于 `dist/source/x86_64/`。每次只构建一个 ABI。

## 5. 签名、安装与失败处理

源码版使用 Android Gradle Plugin 的标准开发者 debug 签名。仓库不提供原 APK 的签名密钥，也不复刻作者机器中的密钥路径；首次构建所需的开发者密钥由本机工具生成。开发 APK 与 Release 完整签名 APK 不是可互相覆盖的交付物。

开发 APK 保留相同 application ID，但签名不同，不能作为原签名安装的更新包。不要为了安装开发包直接卸载正在使用的正式实例；卸载会涉及本地数据丢失风险。使用独立、无正式数据的测试设备或干净模拟器。构建脚本不执行 `adb install` 或卸载操作。

常见失败：

- 标签、clone 或 Release 下载失败：核对当前版本和 GitHub 发布页面；源码标签与 APK 附件都必须实际存在，不用含 token 的链接。
- 找不到工具或版本不符：核对五个显式路径；`JavaHome`/`GradleHome` 是目录，`NodePath`/`PythonPath` 是 EXE。
- `local.properties` 存在：它可能覆盖显式 SDK 路径。先自行检查并移开该本机文件，脚本不会重写它。
- 模型或支持文件 SHA 不符：立即停止。保留并检查自己的文件，支持资源可从原 tag 恢复；不要关闭校验或让下载脚本强制覆盖。Git 的 `.gitattributes` 保留这些资源的原始字节，避免换行转换破坏校验。
- 网络或 Maven/npm、三星上游源码／crate 下载失败：排查当前网络/代理及上游可用性，不要跳过完整性验证。
- 原生 `.so`、AAR 或 wheel 缺失：检查是否完整下载源码树及二进制依赖。构建器不会偷偷改用另一套原生实现。

本发布源码的构建入口、参数、资源完整性和本地夹具逻辑经过检查；这不表示已在一台全新 Windows 机器上完成环境安装、完整下载与构建验收，也不表示重新编译原生库或任意设备运行已得到验证。
