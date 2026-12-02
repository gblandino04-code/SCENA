"""Test offline completi per ModuleManager, Store firmato Ed25519, sicurezza ZIP e rollback (Fasi 2 & 4)."""

from __future__ import annotations

import base64
import hashlib
import json
import sys
import tempfile
import zipfile
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.module_manager import ModuleError, ModuleManager, validate_manifest


def _make_keypair() -> tuple[Ed25519PrivateKey, str]:
    sk = Ed25519PrivateKey.generate()
    pub_raw = sk.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    return sk, base64.b64encode(pub_raw).decode("ascii")


def _sign(sk: Ed25519PrivateKey, data: bytes) -> str:
    return base64.b64encode(sk.sign(data)).decode("ascii")


def _build_module_zip(
    out_zip: Path,
    mod_id: str,
    version: str,
    adapter_code: str,
    *,
    min_core: str = "0.1.0",
    deps: list[str] | None = None,
    extra_bad_member: tuple[str, bytes] | None = None,
    corrupt_manifest_hash: bool = False,
) -> str:
    code_bytes = adapter_code.encode("utf-8")
    digest = hashlib.sha256(code_bytes).hexdigest()
    if corrupt_manifest_hash:
        digest = "a" * 64
    manifest = {
        "id": mod_id,
        "name": f"App {mod_id}",
        "description": "Modulo di test",
        "icon": "",
        "category": "video",
        "version": version,
        "min_core": min_core,
        "watchparty_protocol": 1,
        "ui_page": "generic",
        "entry": {"backend": "adapter.py"},
        "permissions": ["network"],
        "dependencies": deps if deps is not None else ["requests"],
        "files": {"adapter.py": digest},
        "changelog": f"v{version}",
    }
    with zipfile.ZipFile(out_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("manifest.json", json.dumps(manifest))
        zf.writestr("adapter.py", code_bytes)
        if extra_bad_member is not None:
            zf.writestr(extra_bad_member[0], extra_bad_member[1])
    return hashlib.sha256(out_zip.read_bytes()).hexdigest()


GOOD_ADAPTER = """
class A:
    def __init__(self, ctx): self.ctx = ctx
    def health(self): return {"ok": True, "v": self.ctx.version}
    def search(self, q): return {"ok": True, "items": [{"id": "1", "title": q}]}
def create_adapter(ctx): return A(ctx)
"""

BROKEN_ADAPTER = """
def create_adapter(ctx):
    raise RuntimeError("boom at startup")
"""


def test_security_and_lifecycle() -> None:
    sk, pub_b64 = _make_keypair()
    other_sk, _ = _make_keypair()

    with tempfile.TemporaryDirectory(prefix="scena_test_mods_") as td:
        base = Path(td)
        mods_dir = base / "modules"
        repo_dir = base / "remote"
        repo_dir.mkdir()

        mgr = ModuleManager(
            modules_dir=mods_dir,
            core_version="0.1.0",
            catalog_pubkey_b64=pub_b64,
            allow_insecure_test_urls=True,
        )

        # 1) Manifest malformato e dipendenza mancante rifiutati
        try:
            validate_manifest({"id": "BAD ID!", "name": "x"}, core_version="0.1.0")
            assert False, "Expected INVALID_MANIFEST"
        except ModuleError as e:
            assert e.code == "INVALID_MANIFEST"

        try:
            validate_manifest(
                {
                    "id": "dep_test",
                    "name": "Dep Test",
                    "version": "1.0.0",
                    "min_core": "0.1.0",
                    "entry": {"backend": "adapter.py"},
                    "dependencies": ["nonexistent_super_lib_xyz"],
                    "files": {},
                },
                core_version="0.1.0",
            )
            assert False, "Expected MISSING_DEPENDENCIES"
        except ModuleError as e:
            assert e.code == "MISSING_DEPENDENCIES"

        # 2) Path traversal nello zip rifiutato
        evil_zip = repo_dir / "evil.zip"
        _build_module_zip(evil_zip, "evil_app", "1.0.0", GOOD_ADAPTER, extra_bad_member=("../escape.txt", b"pwn"))
        try:
            mgr.install_from_zip(evil_zip, sig_b64=_sign(sk, evil_zip.read_bytes()), require_signature=True)
            assert False, "Expected UNSAFE_ZIP"
        except ModuleError as e:
            assert e.code == "UNSAFE_ZIP"

        # 3) Firma non valida rifiutata
        v1_zip = repo_dir / "demo-1.0.0.zip"
        v1_sha = _build_module_zip(v1_zip, "demo_app", "1.0.0", GOOD_ADAPTER)
        try:
            mgr.install_from_zip(v1_zip, sig_b64=_sign(other_sk, v1_zip.read_bytes()), require_signature=True)
            assert False, "Expected INVALID_SIGNATURE"
        except ModuleError as e:
            assert e.code == "INVALID_SIGNATURE"

        # 4) Hash sbagliato rifiutato
        try:
            mgr.install_from_zip(v1_zip, expected_sha256="0" * 64, require_signature=False)
            assert False, "Expected HASH_MISMATCH"
        except ModuleError as e:
            assert e.code == "HASH_MISMATCH"

        # 5) Installazione da file firmato valido
        res_v1 = mgr.install_from_zip(
            v1_zip,
            expected_sha256=v1_sha,
            sig_b64=_sign(sk, v1_zip.read_bytes()),
            require_signature=True,
        )
        assert res_v1["ok"] is True
        assert mgr.get_manifest("demo_app")["version"] == "1.0.0"
        assert mgr.get_adapter("demo_app").search("ciao")["items"][0]["title"] == "ciao"

        # 6) Rollback automatico quando v2.0.0 fallisce l'avvio
        v2_bad = repo_dir / "demo-2.0.0.zip"
        v2_sha = _build_module_zip(v2_bad, "demo_app", "2.0.0", BROKEN_ADAPTER)
        try:
            mgr.install_from_zip(
                v2_bad,
                expected_sha256=v2_sha,
                sig_b64=_sign(sk, v2_bad.read_bytes()),
                require_signature=True,
            )
            assert False, "Expected INSTALL_ROLLED_BACK"
        except ModuleError as e:
            assert e.code == "INSTALL_ROLLED_BACK"
        assert mgr.get_manifest("demo_app")["version"] == "1.0.0"
        assert mgr.get_adapter("demo_app").health()["v"] == "1.0.0"

        # 7) Downgrade rifiutato
        v0_zip = repo_dir / "demo-0.9.0.zip"
        v0_sha = _build_module_zip(v0_zip, "demo_app", "0.9.0", GOOD_ADAPTER)
        try:
            mgr.install_from_zip(
                v0_zip,
                expected_sha256=v0_sha,
                min_version="1.0.0",
                sig_b64=_sign(sk, v0_zip.read_bytes()),
                require_signature=True,
            )
            assert False, "Expected DOWNGRADE_BLOCKED"
        except ModuleError as e:
            assert e.code == "DOWNGRADE_BLOCKED"

        # 8) Catalogo remoto firmato: nuova app compare in Scopri + min_core troppo alto bloccato
        new_zip = repo_dir / "fresh-1.0.0.zip"
        new_sha = _build_module_zip(new_zip, "fresh_app", "1.0.0", GOOD_ADAPTER)
        future_zip = repo_dir / "future-1.0.0.zip"
        future_sha = _build_module_zip(future_zip, "future_app", "1.0.0", GOOD_ADAPTER, min_core="9.9.0")

        index_obj = {
            "schema": 1,
            "modules": [
                {
                    "id": "demo_app",
                    "name": "Demo App",
                    "version": "1.0.0",
                    "min_core": "0.1.0",
                    "url": v1_zip.as_uri(),
                    "sha256": v1_sha,
                    "size": v1_zip.stat().st_size,
                    "channel": "stable",
                },
                {
                    "id": "fresh_app",
                    "name": "Fresh App",
                    "version": "1.0.0",
                    "min_core": "0.1.0",
                    "url": new_zip.as_uri(),
                    "sha256": new_sha,
                    "size": new_zip.stat().st_size,
                    "channel": "stable",
                },
                {
                    "id": "future_app",
                    "name": "Future App",
                    "version": "1.0.0",
                    "min_core": "9.9.0",
                    "url": future_zip.as_uri(),
                    "sha256": future_sha,
                    "size": future_zip.stat().st_size,
                    "channel": "stable",
                },
            ],
        }
        idx_path = repo_dir / "index.json"
        idx_bytes = json.dumps(index_obj, indent=2).encode("utf-8")
        idx_path.write_bytes(idx_bytes)
        (repo_dir / "index.json.sig").write_text(_sign(sk, idx_bytes), encoding="utf-8")

        cat = mgr.fetch_catalog(catalog_url=idx_path.as_uri(), force=True)
        assert cat["ok"] is True and cat["offline"] is False

        ov = mgr.get_store_overview(refresh=False, mark_seen=False)
        disc_ids = {c["id"]: c for c in ov["discover"]}
        assert "fresh_app" in disc_ids and disc_ids["fresh_app"]["is_new"] is True
        assert ov["badge_count"] >= 1
        assert disc_ids["future_app"]["core_compatible"] is False
        assert "Richiede SCENA 9.9.0" in disc_ids["future_app"]["core_requirement_message"]

        # Installa fresh_app dal catalogo firmato
        inst_res = mgr.install_from_catalog("fresh_app", catalog_url=idx_path.as_uri())
        assert inst_res["ok"] is True and mgr.is_installed("fresh_app")

        # future_app rifiutata per min_core
        try:
            mgr.install_from_catalog("future_app", catalog_url=idx_path.as_uri())
            assert False, "Expected CORE_TOO_OLD"
        except ModuleError as e:
            assert e.code == "CORE_TOO_OLD"

        # 9) Indice non raggiungibile -> SCENA resta operativa offline con i moduli installati
        offline_cat = mgr.fetch_catalog(catalog_url="file:///nonexistent_scena_index_xyz.json", force=True)
        assert offline_cat["offline"] is True
        assert mgr.is_installed("demo_app") and mgr.is_installed("fresh_app")

        # 10) Disinstallazione pulita
        mgr.uninstall_module("fresh_app")
        assert not mgr.is_installed("fresh_app")


if __name__ == "__main__":
    test_security_and_lifecycle()
    print("ALL_MODULE_MANAGER_TESTS_PASSED")
