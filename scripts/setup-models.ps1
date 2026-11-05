#requires -Version 5.1
[CmdletBinding()]
param([switch]$VerifyOnly)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$Root = [IO.Path]::GetFullPath((Split-Path $PSScriptRoot -Parent))
$SpeechRoot = 'app/src/main/assets/speech_models'
$WakeRoot = 'app/src/main/assets/voice_wake/kws-zh3m'
$WakeModelId = 'sherpa-onnx-kws-zipformer-wenetspeech-3.3M-2024-01-01-mobile'
$WakeArchiveUrl = "https://github.com/k2-fsa/sherpa-onnx/releases/download/kws-models/$WakeModelId.tar.bz2"
$WakeArchiveSha256 = 'b812a043aef628a6915f89cb9a94e55f8e87e89ff904b516f822d7e0a3e6de2b'

function Get-RepositoryPath([string]$Relative) {
    if ([IO.Path]::IsPathRooted($Relative) -or $Relative -notmatch '^[A-Za-z0-9_./-]+$') {
        throw "Unsafe repository path: $Relative"
    }
    $Parts = $Relative -split '/'
    if (@($Parts | Where-Object { $_ -in @('', '.', '..') }).Count) { throw "Unsafe repository path: $Relative" }
    $Path = [IO.Path]::GetFullPath((Join-Path $Root $Relative))
    if (-not $Path.StartsWith($Root.TrimEnd('\', '/') + [IO.Path]::DirectorySeparatorChar, [StringComparison]::OrdinalIgnoreCase)) {
        throw "Path leaves the repository: $Relative"
    }
    $Current = $Root
    foreach ($Part in @('') + $Parts) {
        if ($Part) { $Current = Join-Path $Current $Part }
        if (Test-Path -LiteralPath $Current) {
            if ((Get-Item -LiteralPath $Current -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) {
                throw "Refusing a symlink or junction in a model path: $Current"
            }
        }
    }
    return $Path
}

function Assert-ExpectedFile([string]$Path, [long]$Size, [string]$Sha256) {
    if ($Size -lt 1 -or $Sha256 -notmatch '^[0-9a-f]{64}$') { throw "Invalid integrity metadata: $Path" }
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) { throw "Required file is missing: $Path" }
    $Item = Get-Item -LiteralPath $Path -Force
    if ($Item.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw "Refusing a linked file: $Path" }
    if ($Item.Length -ne $Size) { throw "Size mismatch; existing file was not overwritten: $Path" }
    if ((Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash.ToLowerInvariant() -cne $Sha256) {
        throw "SHA-256 mismatch; existing file was not overwritten: $Path"
    }
}

function Receive-VerifiedFile([string]$Url, [string]$Relative, [long]$Size, [string]$Sha256) {
    $Destination = Get-RepositoryPath $Relative
    if (Test-Path -LiteralPath $Destination) {
        Assert-ExpectedFile $Destination $Size $Sha256
        return
    }
    if (([Uri]$Url).Scheme -cne 'https') { throw "Only HTTPS downloads are allowed: $Url" }
    New-Item -ItemType Directory -Path (Split-Path $Destination -Parent) -Force | Out-Null
    $Partial = "$Destination.$([Guid]::NewGuid().ToString('N')).partial"
    try {
        Write-Host "Downloading $Url"
        Invoke-WebRequest -Uri $Url -OutFile $Partial -UseBasicParsing -MaximumRedirection 10
        Assert-ExpectedFile $Partial $Size $Sha256
        # File.Move does not overwrite a destination created by another process.
        [IO.File]::Move($Partial, $Destination)
    } finally {
        if (Test-Path -LiteralPath $Partial) { Remove-Item -LiteralPath $Partial -Force }
    }
}

$ManifestPath = Get-RepositoryPath 'vendor/core/llm_core/local_deploy/speech_models.json'
$PackagedManifestPath = Get-RepositoryPath "$SpeechRoot/speech_models.json"
if ((Get-FileHash -LiteralPath $ManifestPath -Algorithm SHA256).Hash -cne
    (Get-FileHash -LiteralPath $PackagedManifestPath -Algorithm SHA256).Hash) {
    throw 'The packaged speech manifest differs from the source manifest. Restore the source checkout first.'
}
$Speech = Get-Content -LiteralPath $ManifestPath -Raw -Encoding UTF8 | ConvertFrom-Json
if ($Speech.schema_version -cne '1.0' -or
    ((@($Speech.models.model_id | Sort-Object)) -join '|') -cne 'sensevoice_zh_int8|vits_aishell3_zh_int8') {
    throw 'Unexpected speech model manifest.'
}
$Entries = @()
foreach ($Model in $Speech.models) {
    if ($Model.directory -notmatch '^[A-Za-z0-9_-]+$' -or $Model.revision -notmatch '^[0-9a-f]{40}$') {
        throw 'Unsafe model directory or unpinned speech revision.'
    }
    foreach ($File in $Model.files) {
        if ($File.path -notmatch '^[A-Za-z0-9_.-]+$' -or $File.path -in @('.', '..')) { throw 'Unsafe model filename.' }
        $Weight = $File.path.EndsWith('.onnx', [StringComparison]::Ordinal)
        if ($Weight -and -not $File.url.StartsWith("https://huggingface.co/", [StringComparison]::Ordinal)) {
            throw 'Unexpected speech weight download host.'
        }
        if ($Weight -and -not $File.url.Contains("/resolve/$($Model.revision)/")) { throw 'Speech weight URL is not revision-pinned.' }
        $Entries += [pscustomobject]@{
            Relative = "$SpeechRoot/$($Model.directory)/$($File.path)"
            Size = [long]$File.size; Sha256 = [string]$File.sha256
            Kind = $(if ($Weight) { 'Speech' } else { 'Support' })
            Url = [string]$File.url; ArchiveMember = ''
        }
    }
}
if ($Speech.third_party_notice.path -cne 'models/THIRD_PARTY_NOTICES.md') { throw 'Unexpected speech notice path.' }
$Entries += [pscustomobject]@{
    Relative = "$SpeechRoot/THIRD_PARTY_NOTICES.md"
    Size = [long]$Speech.third_party_notice.size; Sha256 = [string]$Speech.third_party_notice.sha256
    Kind = 'Support'; Url = ''; ArchiveMember = ''
}

$Wake = Get-Content -LiteralPath (Get-RepositoryPath "$WakeRoot/install.json") -Raw -Encoding UTF8 | ConvertFrom-Json
$WakeWeights = @(
    'decoder-epoch-12-avg-2-chunk-16-left-64.onnx',
    'encoder-epoch-12-avg-2-chunk-16-left-64.int8.onnx',
    'joiner-epoch-12-avg-2-chunk-16-left-64.int8.onnx'
)
if ($Wake.model_id -cne $WakeModelId -or
    ((@($Wake.files.path | Sort-Object)) -join '|') -cne ((@($WakeWeights + 'tokens.txt' | Sort-Object)) -join '|')) {
    throw 'Unexpected keyword-spotting model manifest.'
}
foreach ($File in $Wake.files) {
    $Entries += [pscustomobject]@{
        Relative = "$WakeRoot/$($File.path)"
        Size = [long]$File.size; Sha256 = [string]$File.sha256
        Kind = $(if ($File.path -in $WakeWeights) { 'Wake' } else { 'Support' })
        Url = ''; ArchiveMember = "$WakeModelId/$($File.path)"
    }
}
# These license/provenance files are kept in source, not fetched from a mutable URL.
foreach ($Support in @(
    @{ Name = 'README.md'; Size = 767; Hash = 'dd0ec68b5d9ee736f016fc982078bd3cdbccc69057e9910bdd45580992d13367' },
    @{ Name = 'notes.md'; Size = 217; Hash = 'c74db63ed5db4028ef65f0cd4cd55633f1532bb642ce1f4e1224c9457c3c73c4' },
    @{ Name = 'LICENSE'; Size = 11358; Hash = 'cfc7749b96f63bd31c3c42b5c471bf756814053e847c10f3eb003417bc523d30' }
)) {
    $Entries += [pscustomobject]@{
        Relative = "$WakeRoot/$($Support.Name)"; Size = [long]$Support.Size; Sha256 = $Support.Hash
        Kind = 'Support'; Url = ''; ArchiveMember = ''
    }
}
if (@($Entries | Group-Object Relative | Where-Object Count -ne 1).Count) { throw 'Duplicate model destination.' }

# Finish all existing-file checks before any network request or model write.
$Missing = @()
foreach ($Entry in $Entries) {
    $Path = Get-RepositoryPath $Entry.Relative
    if (Test-Path -LiteralPath $Path) {
        Assert-ExpectedFile $Path $Entry.Size $Entry.Sha256
    } elseif ($Entry.Kind -ceq 'Support') {
        throw "Source support file is missing. Restore it from Git; no file was overwritten: $($Entry.Relative)"
    } else {
        $Missing += $Entry
    }
}
if ($Missing.Count -eq 0) {
    Write-Host 'All five model weights and their support files passed size/SHA-256 verification.'
    return
}
if ($VerifyOnly) { throw "Model weights are missing. Run scripts/setup-models.ps1 first: $($Missing.Relative -join ', ')" }

$WakeMissing = @($Missing | Where-Object Kind -ceq 'Wake')
if ($WakeMissing.Count) {
    $Tar = Get-Command tar.exe -CommandType Application -ErrorAction Stop
}
$PreviousTls = [Net.ServicePointManager]::SecurityProtocol
try {
    [Net.ServicePointManager]::SecurityProtocol = $PreviousTls -bor [Net.SecurityProtocolType]::Tls12
    foreach ($Entry in @($Missing | Where-Object Kind -ceq 'Speech')) {
        Receive-VerifiedFile $Entry.Url $Entry.Relative $Entry.Size $Entry.Sha256
    }
    if ($WakeMissing.Count) {
        $ArchiveRelative = ".cache/source-build/models/$WakeModelId.tar.bz2"
        Receive-VerifiedFile $WakeArchiveUrl $ArchiveRelative 15292881 $WakeArchiveSha256
        $Archive = Get-RepositoryPath $ArchiveRelative
        $Listed = @(& $Tar.Source '-tf' $Archive)
        if ($LASTEXITCODE -ne 0) { throw 'Cannot list the verified keyword model archive.' }
        foreach ($Name in $Listed) {
            if ($Name -match '(^/|\\|:|(^|/)\.\.(/|$))') { throw "Unsafe archive member: $Name" }
        }
        foreach ($Entry in $WakeMissing) {
            if (@($Listed | Where-Object { $_ -ceq $Entry.ArchiveMember }).Count -ne 1) {
                throw "Expected exactly one archive member: $($Entry.ArchiveMember)"
            }
        }
        $StageRelative = ".cache/source-build/models/extract-$([Guid]::NewGuid().ToString('N'))"
        $Stage = Get-RepositoryPath $StageRelative
        New-Item -ItemType Directory -Path $Stage | Out-Null
        try {
            # Never unpack the whole archive: only the exact missing ONNX members.
            $Members = @($WakeMissing.ArchiveMember)
            & $Tar.Source '-xjf' $Archive '-C' $Stage '--' @Members
            if ($LASTEXITCODE -ne 0) { throw 'Keyword model extraction failed.' }
            foreach ($Entry in $WakeMissing) {
                $Extracted = Get-RepositoryPath "$StageRelative/$($Entry.ArchiveMember)"
                Assert-ExpectedFile $Extracted $Entry.Size $Entry.Sha256
            }
            foreach ($Entry in $WakeMissing) {
                [IO.File]::Move((Get-RepositoryPath "$StageRelative/$($Entry.ArchiveMember)"), (Get-RepositoryPath $Entry.Relative))
            }
        } finally {
            $SafeStage = Get-RepositoryPath $StageRelative
            if (Test-Path -LiteralPath $SafeStage) { Remove-Item -LiteralPath $SafeStage -Recurse -Force }
        }
    }
} finally {
    [Net.ServicePointManager]::SecurityProtocol = $PreviousTls
}
Write-Host 'Downloaded missing model weights. Every installed file passed size/SHA-256 verification.'
