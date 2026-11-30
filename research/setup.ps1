$ErrorActionPreference = "Stop"
$Root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Set-Location -LiteralPath $Root
$ResearchPython = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
if (-not (Test-Path -LiteralPath $ResearchPython)) {
    & (Join-Path $Root ".venv\Scripts\python.exe") -m venv (Join-Path $PSScriptRoot ".venv")
    if ($LASTEXITCODE -ne 0) { throw "Failed to create research environment" }
}
& $ResearchPython -m pip --isolated install -r (Join-Path $PSScriptRoot "requirements.lock.txt") --index-url https://pypi.org/simple
if ($LASTEXITCODE -ne 0) { throw "Failed to install research dependencies" }
