function Get-ResearchStorage {
    # Keep environments and all large caches off the Windows system drive.
    [pscustomobject]@{
        EnvsDirectory = "D:\conda\envs"
        Prefix = "D:\conda\envs\research"
        PackageCache = "D:\conda\pkgs"
        PipCache = "D:\conda\pip_cache"
        Temp = "D:\conda\tmp\research"
        BundleRoot = (Join-Path $PSScriptRoot "data\rqalpha")
    }
}

function Resolve-ResearchConda {
    param([string]$CondaExe)

    # Prefer an explicitly selected executable, then this user's Anaconda.
    # Some Windows machines also have an older system-wide Conda on PATH.
    if ($CondaExe) {
        if (-not (Test-Path -LiteralPath $CondaExe -PathType Leaf)) {
            throw "Conda executable not found: $CondaExe"
        }
        return (Resolve-Path -LiteralPath $CondaExe).Path
    }
    $Candidates = @(
        (Join-Path $env:LOCALAPPDATA "anaconda3\Scripts\conda.exe"),
        (Join-Path $env:LOCALAPPDATA "miniconda3\Scripts\conda.exe"),
        (Join-Path $env:USERPROFILE "miniconda3\Scripts\conda.exe"),
        $env:CONDA_EXE
    )
    foreach ($Candidate in $Candidates) {
        if ($Candidate -and (Test-Path -LiteralPath $Candidate -PathType Leaf)) {
            return (Resolve-Path -LiteralPath $Candidate).Path
        }
    }
    $CondaCommand = Get-Command conda -CommandType Application -ErrorAction SilentlyContinue |
        Select-Object -First 1
    if ($CondaCommand) { return $CondaCommand.Source }
    throw "Conda not found. Install Anaconda/Miniconda or pass -CondaExe <full path>."
}

function Install-ResearchCondaHooks {
    param([string]$ResearchPrefix, [string]$ResearchDirectory)
    if (-not (Test-Path -LiteralPath (Join-Path $ResearchPrefix "conda-meta\history"))) {
        throw "Refusing to install activation hooks into a non-Conda directory."
    }
    foreach ($Phase in @("activate.d", "deactivate.d")) {
        $Destination = Join-Path $ResearchPrefix ("etc\conda\" + $Phase)
        New-Item -ItemType Directory -Path $Destination -Force | Out-Null
        $Sources = Join-Path $ResearchDirectory ("conda_hooks\" + $Phase)
        Get-ChildItem -LiteralPath $Sources -File | ForEach-Object {
            Copy-Item -LiteralPath $_.FullName -Destination (Join-Path $Destination $_.Name) -Force
        }
    }
}
