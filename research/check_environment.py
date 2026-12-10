"""Check that the Conda research environment owns every locked dependency."""

from __future__ import annotations

import importlib.metadata as metadata
import json
import os
import site
import sys
import tempfile
from pathlib import Path


def main():
    prefix = Path(sys.prefix).resolve()
    if not (prefix / "conda-meta/history").is_file():
        raise RuntimeError(f"Expected a Conda research environment, got {prefix}")
    if site.ENABLE_USER_SITE or not os.environ.get("PYTHONNOUSERSITE"):
        raise RuntimeError("User site must be disabled by the research Conda environment")
    user_site = Path(site.getusersitepackages()).resolve()
    if any(Path(p).resolve() == user_site for p in sys.path if p):
        raise RuntimeError("User site leaked into research sys.path")
    storage = {
        "TEMP": Path(r"D:\conda\tmp\research"),
        "TMP": Path(r"D:\conda\tmp\research"),
        "PIP_CACHE_DIR": Path(r"D:\conda\pip_cache"),
        "CONDA_PKGS_DIRS": Path(r"D:\conda\pkgs"),
    }
    for variable, expected_path in storage.items():
        actual = os.environ.get(variable)
        if not actual or Path(actual).resolve() != expected_path.resolve():
            raise RuntimeError(f"{variable} must use {expected_path}; got {actual!r}")
    if Path(tempfile.gettempdir()).resolve() != storage["TEMP"].resolve():
        raise RuntimeError("Python temporary files are not using the research D: directory")
    requirements = Path(__file__).with_name("requirements.lock.txt").read_text(encoding="utf-8-sig")
    checked = 0
    for line in requirements.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        name, expected = line.strip().split("==", 1)
        distribution = metadata.distribution(name)
        origin = Path(distribution.locate_file("")).resolve()
        if distribution.version != expected or not origin.is_relative_to(prefix):
            raise RuntimeError(
                f"{name}: expected {expected} in {prefix}; got {distribution.version} at {origin}"
            )
        checked += 1
    print(
        json.dumps(
            {
                "python": sys.version.split()[0],
                "executable": sys.executable,
                "prefix": str(prefix),
                "user_site_enabled": site.ENABLE_USER_SITE,
                "locked_dependencies_checked": checked,
                "temp_dir": tempfile.gettempdir(),
                "pip_cache": os.environ["PIP_CACHE_DIR"],
                "conda_package_cache": os.environ["CONDA_PKGS_DIRS"],
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
