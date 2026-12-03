"""Entrypoint PyInstaller per il backend locale SCENA."""

from __future__ import annotations

import multiprocessing
import os
import sys
from pathlib import Path

# Assicura che vendor/twixy e vendor/vazn siano nel sys.path prima degli import
if getattr(sys, "frozen", False):
    _exe_dir = Path(sys.executable).resolve().parent
    _res_dir = Path(os.environ.get("SCENA_RESOURCES_DIR") or _exe_dir.parent.parent)
    for _sub in (_res_dir / "vendor" / "twixy", _res_dir / "vendor" / "vazn"):
        if _sub.is_dir() and str(_sub) not in sys.path:
            sys.path.insert(0, str(_sub))

from backend.server import main


if __name__ == "__main__":
    multiprocessing.freeze_support()
    main()
