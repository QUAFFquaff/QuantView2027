[CmdletBinding(PositionalBinding = $false)]
param(
    [string]$CondaExe,
    [Parameter(Position = 0, ValueFromRemainingArguments = $true)]
    [string[]]$ExperimentArgs
)

$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "conda_common.ps1")
$ResearchConda = Resolve-ResearchConda -CondaExe $CondaExe
$Storage = Get-ResearchStorage
$Root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Push-Location -LiteralPath $Root
try {
    & $ResearchConda run --prefix $Storage.Prefix --no-capture-output python -s -u `
        (Join-Path $PSScriptRoot "run_lh.py") @ExperimentArgs
    if ($LASTEXITCODE -ne 0) { throw "Research experiment failed (exit $LASTEXITCODE)." }
} finally {
    Pop-Location
}
