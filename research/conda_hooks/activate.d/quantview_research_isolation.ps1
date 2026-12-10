# Conda 4.5 does not apply environment.yml variables; keep its activation isolated.
if (-not $env:PYTHONNOUSERSITE) {
    $env:_QUANTVIEW_RESEARCH_UNSET_PYTHONNOUSERSITE = "1"
    $env:PYTHONNOUSERSITE = "1"
}

# Legacy Conda does not apply environment.yml variables. Modern Conda already
# set these values, so only save/restore variables that this hook changes.
$ResearchStorageVariables = @{
    TEMP = "D:\conda\tmp\research"
    TMP = "D:\conda\tmp\research"
    PIP_CACHE_DIR = "D:\conda\pip_cache"
    CONDA_PKGS_DIRS = "D:\conda\pkgs"
}
foreach ($ResearchKey in $ResearchStorageVariables.Keys) {
    $ResearchValue = [Environment]::GetEnvironmentVariable($ResearchKey, "Process")
    if ($ResearchValue -ne $ResearchStorageVariables[$ResearchKey]) {
        [Environment]::SetEnvironmentVariable("_QUANTVIEW_RESEARCH_PREV_$ResearchKey", $ResearchValue, "Process")
        [Environment]::SetEnvironmentVariable("_QUANTVIEW_RESEARCH_RESTORE_$ResearchKey", "1", "Process")
        [Environment]::SetEnvironmentVariable($ResearchKey, $ResearchStorageVariables[$ResearchKey], "Process")
    }
}
Remove-Variable ResearchStorageVariables, ResearchKey, ResearchValue -ErrorAction SilentlyContinue
