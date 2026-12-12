"""Strumenti di rilascio SCENA: keygen Ed25519, packaging moduli .zip, aggiornamento e firma index.json."""

from __future__ import annotations

import os

import argparse
import base64
import hashlib
import json
import re
import shutil
import sys
import tempfile
import time
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from backend.module_manager import sha256_file, validate_manifest

DEFAULT_KEYS_DIR = Path.home() / ".scena-keys"
DEFAULT_LOGOS_SRC = Path(os.environ.get("SCENA_LOGOS_SRC", "assets/logos"))
DEFAULT_RELEASE_BASE_URL = "https://github.com/gblandino04-code/SCENA/releases/latest/download"


def _is_inside(child: Path, parent: Path) -> bool:
    try:
        child.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def _load_private_key(key_path: Path) -> Ed25519PrivateKey:
    raw = base64.b64decode(key_path.read_text(encoding="utf-8").strip(), validate=True)
    if len(raw) != 32:
        raise ValueError(f"Chiave privata Ed25519 non valida (attesi 32 byte): {key_path}")
    return Ed25519PrivateKey.from_private_bytes(raw)


def sign_bytes_b64(data: bytes, key_path: Path) -> str:
    sk = _load_private_key(key_path)
    return base64.b64encode(sk.sign(data)).decode("ascii")


def write_pubkey_to_module_manager(pubkey_b64: str, target_file: Optional[Path] = None) -> Path:
    fp = target_file or (REPO_ROOT / "backend" / "module_manager.py")
    src = fp.read_text(encoding="utf-8")
    pattern = re.compile(
        r'(CATALOG_PUBLIC_KEY_B64\s*=\s*os\.environ\.get\("SCENA_CATALOG_PUBKEY_B64",\s*""\)\.strip\(\)\s*or\s*\(\s*\n\s*")[^"]+("\s*\n\))'
    )
    new_src, count = pattern.subn(rf"\g<1>{pubkey_b64}\g<2>", src, count=1)
    if count != 1:
        raise RuntimeError(f"Impossibile aggiornare CATALOG_PUBLIC_KEY_B64 in {fp}")
    fp.write_text(new_src, encoding="utf-8")
    return fp


def cmd_keygen(out_dir: Path, write_pubkey: bool = False, force: bool = False) -> Dict[str, str]:
    out_resolved = out_dir.resolve()
    if _is_inside(out_resolved, REPO_ROOT):
        raise ValueError(
            f"RIFIUTATO: la chiave privata NON deve mai stare dentro il repo ({REPO_ROOT}). "
            f"Scegli una cartella esterna, es. {DEFAULT_KEYS_DIR}."
        )
    out_resolved.mkdir(parents=True, exist_ok=True)
    priv_path = out_resolved / "scena_catalog_private.key"
    pub_path = out_resolved / "scena_catalog_public.b64"
    if priv_path.exists() and not force:
        raise FileExistsError(f"Chiave già presente in {priv_path}. Usa --force per sovrascrivere.")

    sk = Ed25519PrivateKey.generate()
    priv_raw = sk.private_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PrivateFormat.Raw,
        encryption_algorithm=serialization.NoEncryption(),
    )
    pub_raw = sk.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )
    priv_b64 = base64.b64encode(priv_raw).decode("ascii")
    pub_b64 = base64.b64encode(pub_raw).decode("ascii")

    priv_path.write_text(priv_b64 + "\n", encoding="utf-8")
    pub_path.write_text(pub_b64 + "\n", encoding="utf-8")
    if write_pubkey:
        write_pubkey_to_module_manager(pub_b64)
    return {"private_key": str(priv_path), "public_key_file": str(pub_path), "public_key_b64": pub_b64}


FIXED_ZIP_DATE = (2025, 1, 1, 0, 0, 0)


def _write_deterministic_zip_entry(zf: zipfile.ZipFile, src_file: Path, arcname: str, compress_type: int) -> None:
    zi = zipfile.ZipInfo(filename=arcname, date_time=FIXED_ZIP_DATE)
    zi.compress_type = compress_type
    zi.external_attr = 0o644 << 16
    with src_file.open("rb") as src_f, zf.open(zi, "w") as dst_f:
        shutil.copyfileobj(src_f, dst_f, length=262144)


def _pack_logos_zip(logos_src: Path, dest_zip: Path) -> int:
    count = 0
    with zipfile.ZipFile(dest_zip, "w", compression=zipfile.ZIP_STORED) as zf:
        for p in sorted(logos_src.rglob("*")):
            if not p.is_file():
                continue
            rel = p.relative_to(logos_src).as_posix()
            _write_deterministic_zip_entry(zf, p, rel, zipfile.ZIP_STORED)
            count += 1
    return count


def _copy_module_tree(src_dir: Path, dst_dir: Path) -> None:
    for item in src_dir.rglob("*"):
        if "__pycache__" in item.parts:
            continue
        if item.suffix.lower() in (".log", ".tmp"):
            continue
        rel = item.relative_to(src_dir)
        target = dst_dir / rel
        if item.is_dir():
            target.mkdir(parents=True, exist_ok=True)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(item, target)


def pack_module(
    module_dir: Path,
    out_dir: Path,
    logos_src: Optional[Path] = None,
    include_logos: bool = True,
    ffmpeg_path: Optional[Path] = None,
    key_path: Optional[Path] = None,
) -> Dict[str, Any]:
    src = module_dir.resolve()
    mf_path = src / "manifest.json"
    if not mf_path.is_file():
        raise FileNotFoundError(f"manifest.json mancante in {src}")

    raw_mf = json.loads(mf_path.read_text(encoding="utf-8"))
    validated = validate_manifest(raw_mf, core_version="99.99.99")
    mod_id = validated["id"]
    version = validated["version"]

    out_dir.mkdir(parents=True, exist_ok=True)
    zip_path = out_dir / f"{mod_id}-{version}.zip"

    tmp_stage = Path(tempfile.mkdtemp(prefix=f"scena_pack_{mod_id}_"))
    try:
        _copy_module_tree(src, tmp_stage)

        if mod_id == "sport" and include_logos:
            logos_candidate = logos_src if logos_src is not None else (DEFAULT_LOGOS_SRC if DEFAULT_LOGOS_SRC.is_dir() else None)
            if logos_candidate and logos_candidate.is_dir():
                _pack_logos_zip(logos_candidate, tmp_stage / "logos_clean.zip")

        if mod_id == "twitch" and ffmpeg_path and ffmpeg_path.is_file():
            bin_dir = tmp_stage / "bin"
            bin_dir.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ffmpeg_path, bin_dir / "ffmpeg.exe")

        # Calcola SHA256 di tutti i file inclusi (escluso manifest.json stesso)
        files_map: Dict[str, str] = {}
        for fp in sorted(tmp_stage.rglob("*")):
            if not fp.is_file():
                continue
            rel = fp.relative_to(tmp_stage).as_posix()
            if rel == "manifest.json":
                continue
            files_map[rel] = sha256_file(fp)

        final_mf = dict(raw_mf)
        final_mf["files"] = files_map
        validate_manifest(final_mf, core_version="99.99.99")
        (tmp_stage / "manifest.json").write_text(
            json.dumps(final_mf, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )

        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
            for fp in sorted(tmp_stage.rglob("*")):
                if not fp.is_file():
                    continue
                rel = fp.relative_to(tmp_stage).as_posix()
                # Non ricomprimere archivi già compressi o zip di PNG
                comp = zipfile.ZIP_STORED if rel.endswith(".zip") else zipfile.ZIP_DEFLATED
                _write_deterministic_zip_entry(zf, fp, rel, comp)

        archive_sha = sha256_file(zip_path)
        archive_size = zip_path.stat().st_size
        sig_path: Optional[Path] = None
        if key_path is not None:
            sig_b64 = sign_bytes_b64(zip_path.read_bytes(), key_path)
            sig_path = Path(str(zip_path) + ".sig")
            sig_path.write_text(sig_b64 + "\n", encoding="utf-8")

        return {
            "id": mod_id,
            "version": version,
            "zip_path": str(zip_path),
            "sig_path": str(sig_path) if sig_path else "",
            "sha256": archive_sha,
            "size": archive_size,
            "files_count": len(files_map) + 1,
        }
    finally:
        shutil.rmtree(tmp_stage, ignore_errors=True)


def add_module_to_index(
    zip_path: Path,
    url: str,
    index_path: Path,
    key_path: Optional[Path] = None,
    channel: str = "stable",
    min_version: str = "",
    allow_test_url: bool = False,
) -> Dict[str, Any]:
    zp = zip_path.resolve()
    if not zp.is_file():
        raise FileNotFoundError(f"Archivio modulo non trovato: {zp}")
    u = str(url or "").strip()
    if not u.startswith("https://") and not (allow_test_url and u.startswith(("file://", "http://127.0.0.1", "http://localhost"))):
        raise ValueError(f"L'URL nel catalogo deve iniziare con https:// (ricevuto: {u!r})")

    with zipfile.ZipFile(zp, "r") as zf:
        raw_mf = json.loads(zf.read("manifest.json").decode("utf-8"))
    mf = validate_manifest(raw_mf, core_version="99.99.99")

    archive_sha = sha256_file(zp)
    archive_size = zp.stat().st_size

    if index_path.is_file():
        catalog = json.loads(index_path.read_text(encoding="utf-8"))
        if not isinstance(catalog, dict) or not isinstance(catalog.get("modules"), list):
            catalog = {"schema_version": 1, "modules": []}
    else:
        catalog = {"schema_version": 1, "modules": []}

    entry = {
        "id": mf["id"],
        "name": mf["name"],
        "description": mf["description"],
        "icon": mf["icon"] or f"app-icons/{mf['id']}.png",
        "category": mf["category"],
        "version": mf["version"],
        "min_core": mf["min_core"],
        "min_version": min_version.strip() or mf["version"],
        "watchparty_protocol": mf["watchparty_protocol"],
        "ui_page": mf["ui_page"],
        "channel": channel.strip().lower() or "stable",
        "size": archive_size,
        "sha256": archive_sha,
        "url": u,
        "changelog": mf.get("changelog") or "",
    }

    existing: List[Dict[str, Any]] = [
        m for m in catalog["modules"] if isinstance(m, dict) and m.get("id") != mf["id"]
    ]
    existing.append(entry)
    existing.sort(key=lambda m: str(m.get("id") or ""))
    catalog["schema_version"] = 1
    catalog["updated_at"] = int(time.time())
    catalog["modules"] = existing

    index_path.parent.mkdir(parents=True, exist_ok=True)
    index_bytes = (json.dumps(catalog, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    index_path.write_bytes(index_bytes)

    sig_path: Optional[Path] = None
    if key_path is not None:
        sig_b64 = sign_bytes_b64(index_bytes, key_path)
        sig_path = Path(str(index_path) + ".sig")
        sig_path.write_text(sig_b64 + "\n", encoding="utf-8")

    return {
        "index_path": str(index_path),
        "sig_path": str(sig_path) if sig_path else "",
        "entry": entry,
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Strumenti di rilascio SCENA Store & Moduli")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_kg = sub.add_parser("keygen", help="Genera una coppia di chiavi Ed25519 fuori dal repository")
    p_kg.add_argument("--out-dir", type=Path, default=DEFAULT_KEYS_DIR)
    p_kg.add_argument("--write-pubkey", action="store_true", help="Aggiorna CATALOG_PUBLIC_KEY_B64 in backend/module_manager.py")
    p_kg.add_argument("--force", action="store_true", help="Sovrascrivi eventuale chiave esistente")

    p_pm = sub.add_parser("pack-module", help="Impacchetta un singolo modulo in .zip con SHA256 (e firma opzionale)")
    p_pm.add_argument("module_dir", type=Path)
    p_pm.add_argument("--out-dir", type=Path, default=REPO_ROOT / "dist_modules")
    p_pm.add_argument("--logos-src", type=Path, default=None)
    p_pm.add_argument("--no-logos", action="store_true")
    p_pm.add_argument("--ffmpeg", type=Path, default=None)
    p_pm.add_argument("--key", type=Path, default=None)

    p_pa = sub.add_parser("pack-all", help="Impacchetta tutti i moduli in modules_src/ e aggiorna/firma index.json")
    p_pa.add_argument("--modules-src", type=Path, default=REPO_ROOT / "modules_src")
    p_pa.add_argument("--out-dir", type=Path, default=REPO_ROOT / "dist_modules")
    p_pa.add_argument("--logos-src", type=Path, default=None)
    p_pa.add_argument("--no-logos", action="store_true")
    p_pa.add_argument("--ffmpeg", type=Path, default=None)
    p_pa.add_argument("--key", type=Path, default=None)
    p_pa.add_argument("--base-url", type=str, default=DEFAULT_RELEASE_BASE_URL)
    p_pa.add_argument("--index", type=Path, default=None)
    p_pa.add_argument("--channel", type=str, default="stable")

    p_am = sub.add_parser("add-module", help="Aggiunge o aggiorna un modulo .zip in index.json e firma index.json.sig")
    p_am.add_argument("zip_path", type=Path)
    p_am.add_argument("--url", required=True)
    p_am.add_argument("--index", type=Path, default=REPO_ROOT / "dist_modules" / "index.json")
    p_am.add_argument("--key", type=Path, default=None)
    p_am.add_argument("--channel", type=str, default="stable")
    p_am.add_argument("--min-version", type=str, default="")
    p_am.add_argument("--allow-test-url", action="store_true")

    p_si = sub.add_parser("sign-index", help="Firma un index.json esistente producendo index.json.sig")
    p_si.add_argument("index_path", type=Path)
    p_si.add_argument("--key", type=Path, required=True)

    args = parser.parse_args(argv)

    if args.cmd == "keygen":
        res = cmd_keygen(args.out_dir, write_pubkey=args.write_pubkey, force=args.force)
        print(json.dumps(res, indent=2))
        print("\nIMPORTANTE: fai un backup offline della chiave privata! Non committarla mai su Git.")
        return 0

    if args.cmd == "pack-module":
        res = pack_module(
            args.module_dir,
            args.out_dir,
            logos_src=args.logos_src,
            include_logos=not args.no_logos,
            ffmpeg_path=args.ffmpeg,
            key_path=args.key,
        )
        print(json.dumps(res, indent=2))
        return 0

    if args.cmd == "pack-all":
        idx_path = args.index or (args.out_dir / "index.json")
        packed = []
        for sub_dir in sorted(args.modules_src.iterdir()):
            if not sub_dir.is_dir() or not (sub_dir / "manifest.json").is_file():
                continue
            info = pack_module(
                sub_dir,
                args.out_dir,
                logos_src=args.logos_src,
                include_logos=not args.no_logos,
                ffmpeg_path=args.ffmpeg,
                key_path=args.key,
            )
            packed.append(info)
            if args.base_url:
                zip_name = Path(info["zip_path"]).name
                dl_url = args.base_url.rstrip("/") + "/" + zip_name
                add_module_to_index(
                    Path(info["zip_path"]),
                    url=dl_url,
                    index_path=idx_path,
                    key_path=args.key,
                    channel=args.channel,
                )
        print(json.dumps({"packed": packed, "index": str(idx_path)}, indent=2))
        return 0

    if args.cmd == "add-module":
        res = add_module_to_index(
            args.zip_path,
            url=args.url,
            index_path=args.index,
            key_path=args.key,
            channel=args.channel,
            min_version=args.min_version,
            allow_test_url=args.allow_test_url,
        )
        print(json.dumps(res, indent=2))
        return 0

    if args.cmd == "sign-index":
        data = args.index_path.read_bytes()
        sig_b64 = sign_bytes_b64(data, args.key)
        sig_fp = Path(str(args.index_path) + ".sig")
        sig_fp.write_text(sig_b64 + "\n", encoding="utf-8")
        print(json.dumps({"index_path": str(args.index_path), "sig_path": str(sig_fp)}, indent=2))
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
