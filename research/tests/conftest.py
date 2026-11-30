import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "research"), str(ROOT / "src")]
os.environ.setdefault("MPLCONFIGDIR", str(ROOT / "research/data/matplotlib_cache"))
