"""Test offline Fase 5: caricamento moduli Twitch (senza libvlc/tk), Anime, Film/Serie TV e Sport (logos_clean.zip)."""

from __future__ import annotations

import importlib.abc
import importlib.util
import json
import secrets
import sys
import tempfile
import zipfile
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.module_manager import ModuleContext
from backend.server import ScenaBackendServer


class _BlockVlcAndTk(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path, target=None):
        top = fullname.split(".")[0]
        if top == "vlc":
            raise OSError("Failed to load dynlib/dll '.\\libvlc.dll'")
        if top in ("tkinter", "customtkinter"):
            raise ModuleNotFoundError(f"No module named {top!r}")
        return None


def _load_entry(mod_id: str, entry_path: Path):
    spec = importlib.util.spec_from_file_location(f"phase5_test_{mod_id}", str(entry_path))
    assert spec and spec.loader
    py_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(py_mod)
    return py_mod.create_adapter(ModuleContext(mod_id, "1.0.0", entry_path.parent, "0.1.0"))


def test_core_empty_server() -> None:
    with tempfile.TemporaryDirectory(prefix="scena_core_empty_") as td:
        tok = secrets.token_hex(24)
        srv = ScenaBackendServer(secret_token=tok, host="127.0.0.1", port=0)
        srv.module_manager.modules_dir = Path(td)
        srv.module_manager._adapters.clear()
        srv.module_manager._manifests.clear()
        port = srv.start()
        try:
            hdrs = {"X-Scena-Token": tok}
            r_h = requests.get(f"http://127.0.0.1:{port}/api/v1/health", headers=hdrs, timeout=5)
            assert r_h.status_code == 200 and r_h.json()["ok"] is True

            # Senza moduli installati, gli endpoint sorgente rispondono 404 MODULE_NOT_INSTALLED
            r_tw = requests.get(f"http://127.0.0.1:{port}/api/v1/twitch/home", headers=hdrs, timeout=5)
            assert r_tw.status_code == 404 and r_tw.json().get("error_code") == "MODULE_NOT_INSTALLED"

            r_sp = requests.get(f"http://127.0.0.1:{port}/api/v1/sport/matches", headers=hdrs, timeout=5)
            assert r_sp.status_code == 404 and r_sp.json().get("error_code") == "MODULE_NOT_INSTALLED"
        finally:
            srv.shutdown()


def test_migrated_modules_without_vlc_or_tk() -> None:
    # Simula un PC pulito senza VLC e senza tkinter/customtkinter
    for name in list(sys.modules.keys()):
        if name == "vlc" or name.startswith(("tkinter", "customtkinter", "xtra_gui_core", "vazn_gui")):
            sys.modules.pop(name, None)

    blocker = _BlockVlcAndTk()
    sys.meta_path.insert(0, blocker)
    try:
        # 1) Twitch senza libvlc.dll
        tw = _load_entry("twitch", ROOT / "modules_src" / "twitch" / "adapter.py")
        eng = tw.adapter._ensure_engine()
        assert eng is not None
        assert tw.health().get("ok") is True

        # 2) Anime
        an = _load_entry("anime", ROOT / "modules_src" / "anime" / "adapter.py")
        assert an.health().get("ok") is True

        # 3) Film & Serie TV
        mv = _load_entry("movies_tv", ROOT / "modules_src" / "movies_tv" / "adapter.py")
        assert mv.health().get("ok") is True

        # 4) Sport senza libvlc/tk + lettura thread-safe da logos_clean.zip (ZIP_STORED)
        sp = _load_entry("sport", ROOT / "modules_src" / "sport" / "adapter.py")
        sp_eng = sp._ensure_engine()
        assert sp_eng is not None

        with tempfile.TemporaryDirectory(prefix="scena_logos_zip_") as td:
            zpath = Path(td) / "logos_clean.zip"
            fake_png = b"\x89PNG\r\n\x1a\nFAKEPNGDATA"
            ix = {
                "teams": {"soccer:inter": "teams/soccer/inter.png"},
                "athletes": {},
                "flags": {"italy": "flags/it.png", "it": "flags/it.png"},
            }
            with zipfile.ZipFile(zpath, "w", compression=zipfile.ZIP_STORED) as zf:
                zf.writestr("index.json", json.dumps(ix))
                zf.writestr("teams/soccer/inter.png", fake_png)
                zf.writestr("flags/it.png", fake_png)

            sp._logos_loaded = False
            sp._find_logos_zip = lambda: zpath
            rel = sp.resolve_clean_logo_rel("Inter", sport_type=1)
            assert rel == "teams/soccer/inter.png"
            data = sp.read_logo_bytes(rel)
            assert data is not None and data[0] == fake_png and data[1] == "image/png"
            assert sp.read_logo_bytes("teams/soccer/missing.png") is None
            sp.close()
    finally:
        if blocker in sys.meta_path:
            sys.meta_path.remove(blocker)


if __name__ == "__main__":
    test_core_empty_server()
    test_migrated_modules_without_vlc_or_tk()
    print("ALL_PHASE5_MODULE_TESTS_PASSED")
