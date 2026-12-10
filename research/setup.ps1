param([string]$CondaExe)

$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "conda_common.ps1")
$ResearchConda = Resolve-ResearchConda -CondaExe $CondaExe
$ResearchEnvironmentName = "research"
$Storage = Get-ResearchStorage
$ResearchEnvsDirectory = $Storage.EnvsDirectory
$ResearchPrefix = $Storage.Prefix
$EnvironmentFile = Join-Path $PSScriptRoot "environment.yml"
$HistoryFile = Join-Path $ResearchPrefix "conda-meta\history"
if ((Test-Path -LiteralPath $ResearchPrefix) -and -not (Test-Path -LiteralPath $HistoryFile)) {
    throw "Refusing to overwrite a non-Conda directory: $ResearchPrefix"
}
$Action = if (Test-Path -LiteralPath $HistoryFile) { "update" } else { "create" }

# Process-scoped overrides only. Do not change .condarc, base, PATH,
# shell profiles, or the dashboard venv. Use HTTPS channels declared in YAML.
foreach ($Directory in @($Storage.EnvsDirectory, $Storage.PackageCache, $Storage.PipCache, $Storage.Temp)) {
    New-Item -ItemType Directory -Path $Directory -Force | Out-Null
}
$Overrides = @{
    CONDA_PKGS_DIRS = $Storage.PackageCache
    CONDA_ENVS_PATH = $ResearchEnvsDirectory
    PIP_CACHE_DIR = $Storage.PipCache
    TEMP = $Storage.Temp
    TMP = $Storage.Temp
    CONDA_ALWAYS_YES = "true"
    PIP_CONFIG_FILE = "NUL"
    PIP_DISABLE_PIP_VERSION_CHECK = "1"
    PYTHONNOUSERSITE = "1"
    PIP_EXTRA_INDEX_URL = ""
}
$Previous = @{}
foreach ($Key in $Overrides.Keys) {
    $Previous[$Key] = [Environment]::GetEnvironmentVariable($Key, "Process")
    [Environment]::SetEnvironmentVariable($Key, $Overrides[$Key], "Process")
}
Push-Location -LiteralPath $PSScriptRoot
try {
    Write-Host "Conda: $ResearchConda"
    Write-Host "Research environment: $ResearchEnvironmentName ($ResearchPrefix)"
    # Use the explicit D: prefix even while an older same-name C: environment
    # exists. Name activation requires D:\conda\envs in Conda's envs_dirs.
    & $ResearchConda env $Action --prefix $ResearchPrefix --file $EnvironmentFile
    if ($LASTEXITCODE -ne 0) { throw "Conda environment $Action failed (exit $LASTEXITCODE)." }
    Install-ResearchCondaHooks -ResearchPrefix $ResearchPrefix -ResearchDirectory $PSScriptRoot
    & $ResearchConda run --prefix $ResearchPrefix --no-capture-output python -m pip check
    if ($LASTEXITCODE -ne 0) { throw "Research dependency check failed." }
    & $ResearchConda run --prefix $ResearchPrefix --no-capture-output python -s `
        (Join-Path $PSScriptRoot "check_environment.py")
    if ($LASTEXITCODE -ne 0) { throw "Research environment isolation/version check failed." }
    Write-Host "Ready. From the repository root run: .\research\run.ps1"
    Write-Host "Name activation: add D:\conda\envs to envs_dirs once, then conda activate research."
} finally {
    Pop-Location
    foreach ($Key in $Overrides.Keys) {
        [Environment]::SetEnvironmentVariable($Key, $Previous[$Key], "Process")
    }
}
