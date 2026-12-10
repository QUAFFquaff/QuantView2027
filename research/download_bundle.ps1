[CmdletBinding()]
param([string]$CondaExe, [switch]$CheckOnly)

$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "conda_common.ps1")
$ResearchConda = Resolve-ResearchConda -CondaExe $CondaExe
$Storage = Get-ResearchStorage
foreach ($Directory in @($Storage.Temp, $Storage.BundleRoot)) {
    New-Item -ItemType Directory -Path $Directory -Force | Out-Null
}
# -d alone does not relocate RQAlpha's temporary rq.bundle download.
$PreviousTemp = $env:TEMP
$PreviousTmp = $env:TMP
try {
    $env:TEMP = $Storage.Temp
    $env:TMP = $Storage.Temp
    if ($CheckOnly) {
        & $ResearchConda run --prefix $Storage.Prefix --no-capture-output python -s -c `
            'import json,sys,tempfile; print(json.dumps(dict(python=sys.executable,temp=tempfile.gettempdir())))'
        if ($LASTEXITCODE -ne 0) { throw "Research environment check failed." }
        Write-Host "Bundle destination: $(Join-Path $Storage.BundleRoot 'bundle')"
        return
    }
    & $ResearchConda run --prefix $Storage.Prefix --no-capture-output rqalpha download-bundle -d $Storage.BundleRoot
    if ($LASTEXITCODE -ne 0) { throw "RQAlpha bundle download failed (exit $LASTEXITCODE)." }
} finally {
    $env:TEMP = $PreviousTemp
    $env:TMP = $PreviousTmp
}
