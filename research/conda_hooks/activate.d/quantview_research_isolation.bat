@if defined PYTHONNOUSERSITE goto :storage
@set "_QUANTVIEW_RESEARCH_UNSET_PYTHONNOUSERSITE=1"
@set "PYTHONNOUSERSITE=1"
:storage
@if /I "%TEMP%"=="D:\conda\tmp\research" goto :tmp
@set "_QUANTVIEW_RESEARCH_PREV_TEMP=%TEMP%"
@set "_QUANTVIEW_RESEARCH_RESTORE_TEMP=1"
@set "TEMP=D:\conda\tmp\research"
:tmp
@if /I "%TMP%"=="D:\conda\tmp\research" goto :pipcache
@set "_QUANTVIEW_RESEARCH_PREV_TMP=%TMP%"
@set "_QUANTVIEW_RESEARCH_RESTORE_TMP=1"
@set "TMP=D:\conda\tmp\research"
:pipcache
@if /I "%PIP_CACHE_DIR%"=="D:\conda\pip_cache" goto :condacache
@set "_QUANTVIEW_RESEARCH_PREV_PIP_CACHE_DIR=%PIP_CACHE_DIR%"
@set "_QUANTVIEW_RESEARCH_RESTORE_PIP_CACHE_DIR=1"
@set "PIP_CACHE_DIR=D:\conda\pip_cache"
:condacache
@if /I "%CONDA_PKGS_DIRS%"=="D:\conda\pkgs" goto :eof
@set "_QUANTVIEW_RESEARCH_PREV_CONDA_PKGS_DIRS=%CONDA_PKGS_DIRS%"
@set "_QUANTVIEW_RESEARCH_RESTORE_CONDA_PKGS_DIRS=1"
@set "CONDA_PKGS_DIRS=D:\conda\pkgs"
