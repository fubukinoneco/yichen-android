#requires -Version 5.1
[CmdletBinding()]
param(
    [Parameter(Mandatory)][Alias('JAVA_HOME')][string]$JavaHome,
    [Parameter(Mandatory)][string]$AndroidSdk,
    [Parameter(Mandatory)][string]$GradleHome,
    [Parameter(Mandatory)][string]$NodePath,
    [Parameter(Mandatory)][string]$PythonPath,
    [ValidateSet('arm64-v8a', 'x86_64')][string]$Abi = 'arm64-v8a'
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$Root = [IO.Path]::GetFullPath((Split-Path $PSScriptRoot -Parent))
function Resolve-ToolPath([string]$Path, [string]$Label, [string]$Type = 'Leaf') {
    if (-not [IO.Path]::IsPathRooted($Path) -or -not (Test-Path -LiteralPath $Path -PathType $Type)) {
        throw "$Label is missing or is not an absolute path: $Path. See docs-public/build.md."
    }
    return (Resolve-Path -LiteralPath $Path).ProviderPath
}
function Invoke-Checked([string]$Executable, [string[]]$Arguments, [string]$Label) {
    & $Executable @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$Label failed with exit code $LASTEXITCODE. Build stopped." }
}

$JavaHome = Resolve-ToolPath $JavaHome 'JDK 17 directory' 'Container'
$AndroidSdk = Resolve-ToolPath $AndroidSdk 'Android SDK directory' 'Container'
$GradleHome = Resolve-ToolPath $GradleHome 'Gradle 8.13 directory' 'Container'
$NodePath = Resolve-ToolPath $NodePath 'Node 24.22.1 executable'
$PythonPath = Resolve-ToolPath $PythonPath 'Python 3.13 executable'
$Java = Resolve-ToolPath (Join-Path $JavaHome 'bin/java.exe') 'java.exe'
$null = Resolve-ToolPath (Join-Path $JavaHome 'bin/javac.exe') 'javac.exe'
$Gradle = Resolve-ToolPath (Join-Path $GradleHome 'bin/gradle.bat') 'gradle.bat'
$Npm = Resolve-ToolPath (Join-Path (Split-Path $NodePath -Parent) 'npm.cmd') 'npm.cmd bundled with Node'
foreach ($Relative in @('platforms/android-35/android.jar', 'build-tools/36.0.0/aapt2.exe', 'build-tools/36.0.0/apksigner.bat')) {
    $null = Resolve-ToolPath (Join-Path $AndroidSdk $Relative) "Android SDK $Relative"
}
if (Test-Path -LiteralPath (Join-Path $Root 'local.properties')) {
    throw 'local.properties may override -AndroidSdk. Move it aside before using this explicit-path build script.'
}
$WheelAbi = $Abi.Replace('-', '_')
$JournalRoot = Join-Path $Root '.cache/journal-sdocx/package'
foreach ($Relative in @(
    "jniLibs/$Abi/libyichen_journal_sdocx.so",
    'assets/third_party/journal_sdocx/LICENSE', 'assets/third_party/journal_sdocx/BUILD.md',
    'assets/third_party/journal_sdocx/source.zip', 'assets/third_party/journal_sdocx/distribution.json'
)) {
    if (-not (Test-Path -LiteralPath (Join-Path $JournalRoot $Relative) -PathType Leaf)) {
        throw 'Stage the Samsung renderer and corresponding source first. See docs-public/journal-renderer.md.'
    }
}
foreach ($Relative in @(
    'web/package-lock.json', 'web/build.mjs', 'web/chart-renderer/build.mjs', 'requirements-android.txt',
    'third_party/sherpa-onnx/1.13.4/sherpa-onnx-1.13.4.aar',
    "app/src/main/jniLibs/$Abi/libyichen_identity_bridge.so", "app/src/main/jniLibs/$Abi/libyichen_planning_domain.so",
    'wheels/certifi-2026.10.19-py3-none-any.whl',
    "wheels/pydantic_core-2.41.5-1-cp313-cp313-android_34_$WheelAbi.whl",
    "wheels/rpds_py-0.28.0-1-cp313-cp313-android_34_$WheelAbi.whl",
    "wheels/chaquopy_freetype-2.9.1-3-py3-none-android_34_$WheelAbi.whl"
)) {
    $null = Resolve-ToolPath (Join-Path $Root $Relative) "Source dependency $Relative"
}
if ($Abi -ceq 'x86_64') {
    $null = Resolve-ToolPath (Join-Path $Root 'wheels/chaquopy_libjpeg-1.5.3-2-py3-none-android_34_x86_64.whl') 'x86_64 JPEG wheel'
}

$Cache = Join-Path $Root '.cache/source-build'
$EnvironmentNames = @(
    'JAVA_HOME', 'PATH', 'GRADLE_USER_HOME', 'ANDROID_HOME', 'ANDROID_SDK_ROOT', 'ANDROID_USER_HOME',
    'ANDROID_EMULATOR_HOME', 'ANDROID_AVD_HOME', 'TEMP', 'TMP', 'PIP_CACHE_DIR', 'PYTHONPYCACHEPREFIX',
    'PYTHONDONTWRITEBYTECODE', 'YICHEN_BUILD_PYTHON', 'NPM_CONFIG_CACHE'
)
$PreviousEnvironment = @{}
foreach ($Name in $EnvironmentNames) { $PreviousEnvironment[$Name] = [Environment]::GetEnvironmentVariable($Name, 'Process') }
try {
    foreach ($Directory in @('tmp', 'gradle-home', 'android-home', 'npm-cache', 'pip', 'pycache')) {
        New-Item -ItemType Directory -Path (Join-Path $Cache $Directory) -Force | Out-Null
    }
    $env:JAVA_HOME = $JavaHome
    $env:PATH = "$JavaHome\bin;$(Split-Path $NodePath -Parent);$(Split-Path $PythonPath -Parent);$env:PATH"
    $env:GRADLE_USER_HOME = Join-Path $Cache 'gradle-home'
    $env:ANDROID_HOME = $AndroidSdk
    $env:ANDROID_SDK_ROOT = $AndroidSdk
    $env:ANDROID_USER_HOME = Join-Path $Cache 'android-home'
    $env:ANDROID_EMULATOR_HOME = $env:ANDROID_USER_HOME
    $env:ANDROID_AVD_HOME = Join-Path $env:ANDROID_USER_HOME 'avd'
    $env:TEMP = Join-Path $Cache 'tmp'
    $env:TMP = $env:TEMP
    $env:PIP_CACHE_DIR = Join-Path $Cache 'pip'
    $env:PYTHONPYCACHEPREFIX = Join-Path $Cache 'pycache'
    $env:PYTHONDONTWRITEBYTECODE = '1'
    $env:YICHEN_BUILD_PYTHON = $PythonPath
    $env:NPM_CONFIG_CACHE = Join-Path $Cache 'npm-cache'

    $JavaVersion = (Invoke-Checked $Java @('--version') 'JDK version check') -join "`n"
    if ($JavaVersion -notmatch '(?m)^(openjdk|java) 17(?:[.\s]|$)') { throw "JDK 17 is required: $JavaVersion" }
    $NodeVersion = (Invoke-Checked $NodePath @('--version') 'Node version check') -join "`n"
    if ($NodeVersion.Trim() -cne 'v24.22.1') { throw "Node v24.22.1 is required, got $NodeVersion" }
    $PythonVersion = (Invoke-Checked $PythonPath @('-c', 'import sys; print(sys.version_info.major, sys.version_info.minor, sep=chr(46))') 'Python version check') -join "`n"
    if ($PythonVersion.Trim() -cne '3.13') { throw "Python 3.13 is required, got $PythonVersion" }
    $GradleVersion = (Invoke-Checked $Gradle @('--version') 'Gradle version check') -join "`n"
    if ($GradleVersion -notmatch '(?m)^Gradle 8\.13\s*$') { throw 'Gradle 8.13 is required.' }

    & (Join-Path $PSScriptRoot 'setup-models.ps1') -VerifyOnly
    Push-Location $Root
    try {
        Push-Location (Join-Path $Root 'web')
        try { Invoke-Checked $Npm @('ci', '--no-audit', '--no-fund') 'npm ci' }
        finally { Pop-Location }
        Invoke-Checked $NodePath @((Join-Path $Root 'web/chart-renderer/build.mjs')) 'Fixed chart assets build'
        Invoke-Checked $NodePath @((Join-Path $Root 'web/build.mjs')) 'Component assets build'
        Invoke-Checked $Gradle @('--no-daemon', '--console=plain', "-Djava.io.tmpdir=$env:TEMP", "-PyichenAbi=$Abi", ':app:assembleDebug') 'Android source debug build'
        $OutputDirectory = Join-Path $Root 'app/build/outputs/apk/debug'
        $Metadata = Get-Content -LiteralPath (Join-Path $OutputDirectory 'output-metadata.json') -Raw -Encoding UTF8 | ConvertFrom-Json
        if ($Metadata.variantName -cne 'debug' -or @($Metadata.elements).Count -ne 1 -or
            @($Metadata.elements)[0].outputFile -cne 'app-debug.apk') { throw 'Unexpected debug APK output metadata.' }
        $Dist = Join-Path $Root "dist/source/$Abi"
        New-Item -ItemType Directory -Path $Dist -Force | Out-Null
        $Destination = Join-Path $Dist 'yichen-android-0.2.0-source-debug.apk'
        Copy-Item -LiteralPath (Join-Path $OutputDirectory 'app-debug.apk') -Destination $Destination -Force
        Write-Host "Source debug APK: $Destination"
        Write-Host 'Developer debug signing only. No production signing key was used; no device installation was attempted.'
    } finally { Pop-Location }
} finally {
    foreach ($Name in $EnvironmentNames) { [Environment]::SetEnvironmentVariable($Name, $PreviousEnvironment[$Name], 'Process') }
}
