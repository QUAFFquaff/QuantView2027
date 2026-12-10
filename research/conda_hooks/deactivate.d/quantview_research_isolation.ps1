if ($env:_QUANTVIEW_RESEARCH_UNSET_PYTHONNOUSERSITE -eq "1") {
    Remove-Item Env:PYTHONNOUSERSITE -ErrorAction SilentlyContinue
    Remove-Item Env:_QUANTVIEW_RESEARCH_UNSET_PYTHONNOUSERSITE -ErrorAction SilentlyContinue
}
foreach ($ResearchKey in @("TEMP", "TMP", "PIP_CACHE_DIR", "CONDA_PKGS_DIRS")) {
    if ([Environment]::GetEnvironmentVariable("_QUANTVIEW_RESEARCH_RESTORE_$ResearchKey", "Process") -eq "1") {
        $ResearchValue = [Environment]::GetEnvironmentVariable("_QUANTVIEW_RESEARCH_PREV_$ResearchKey", "Process")
        [Environment]::SetEnvironmentVariable($ResearchKey, $ResearchValue, "Process")
        [Environment]::SetEnvironmentVariable("_QUANTVIEW_RESEARCH_PREV_$ResearchKey", $null, "Process")
        [Environment]::SetEnvironmentVariable("_QUANTVIEW_RESEARCH_RESTORE_$ResearchKey", $null, "Process")
    }
}
Remove-Variable ResearchKey, ResearchValue -ErrorAction SilentlyContinue
