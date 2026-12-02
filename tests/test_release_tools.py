"""Test end-to-end offline per scripts/release_tools.py + ModuleManager."""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.module_manager import ModuleManager
from scripts.release_tools import (
    REPO_ROOT,
    add_module_to_index,
    cmd_keygen,
    pack_module,
)


def test_keygen_refuses_inside_repo() -> None:
    try:
        cmd_keygen(REPO_ROOT / "tmp_forbidden_keys")
        raise AssertionError("keygen doveva rifiutare un percorso dentro il repo")
    except ValueError:
        pass


def test_pack_sign_and_install_end_to_end() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="scena_release_test_"))
    try:
        keys_dir = tmp / "keys"
        out_dir = tmp / "dist_modules"
        mods_dir = tmp / "installed_modules"

        # 1) Genera coppia chiavi Ed25519 fuori dal repo
        kg = cmd_keygen(keys_dir, write_pubkey=False)
        priv_key = Path(kg["private_key"])
        pub_b64 = kg["public_key_b64"]
        assert priv_key.is_file()

        # 2) Impacchetta 2 moduli reali (youtube + anime) + un modulo futuro dal template
        yt_info = pack_module(ROOT / "modules_src" / "youtube", out_dir, key_path=priv_key)
        an_info = pack_module(ROOT / "modules_src" / "anime", out_dir, key_path=priv_key)
        tpl_info = pack_module(ROOT / "docs" / "MODULE_TEMPLATE", out_dir, key_path=priv_key)

        assert Path(yt_info["zip_path"]).is_file() and Path(yt_info["sig_path"]).is_file()
        assert Path(an_info["zip_path"]).is_file() and Path(an_info["sig_path"]).is_file()
        assert Path(tpl_info["zip_path"]).is_file() and Path(tpl_info["sig_path"]).is_file()

        # 3) Costruisci e firma index.json
        idx_path = out_dir / "index.json"
        for info in (yt_info, an_info, tpl_info):
            zp = Path(info["zip_path"])
            add_module_to_index(
                zp,
                url=zp.resolve().as_uri(),
                index_path=idx_path,
                key_path=priv_key,
                allow_test_url=True,
            )

        assert idx_path.is_file()
        assert Path(str(idx_path) + ".sig").is_file()

        # 4) Verifica con ModuleManager usando la chiave pubblica generata
        mm = ModuleManager(
            modules_dir=mods_dir,
            core_version="0.1.0",
            catalog_pubkey_b64=pub_b64,
            allow_insecure_test_urls=True,
        )
        cat_res = mm.fetch_catalog(catalog_url=idx_path.resolve().as_uri(), force=True)
        assert cat_res["ok"] is True
        ids = {m["id"] for m in cat_res["catalog"]["modules"]}
        assert ids == {"anime", "demo_source", "youtube"}

        # 5) Installa dal catalogo firmato e verifica funzionamento modulo
        inst = mm.install_from_catalog("demo_source", catalog_url=idx_path.resolve().as_uri())
        assert inst["ok"] is True
        adapter = mm.get_adapter("demo_source")
        assert adapter is not None
        assert adapter.home()["ok"] is True

        # 6) Installa zip locale firmato (.zip + .zip.sig)
        sig_b64 = Path(an_info["sig_path"]).read_text(encoding="utf-8").strip()
        inst_zip = mm.install_from_zip(Path(an_info["zip_path"]), sig_b64=sig_b64, require_signature=True)
        assert inst_zip["ok"] is True
        assert mm.is_installed("anime")

        # 7) Controlla che RELEASE.md rispetti il limite di 30 righe
        rel_lines = (ROOT / "RELEASE.md").read_text(encoding="utf-8").splitlines()
        assert len(rel_lines) <= 30, f"RELEASE.md ha {len(rel_lines)} righe (max 30)"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    test_keygen_refuses_inside_repo()
    test_pack_sign_and_install_end_to_end()
    print("ALL_RELEASE_TOOLS_TESTS_PASSED")
