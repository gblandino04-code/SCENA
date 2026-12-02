"""Smoke test sul binario frozen `release/win-unpacked/resources/backend/scena_backend/scena_backend.exe`."""

from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.release_tools import cmd_keygen, pack_module

UNPACKED_DIR = ROOT / "release" / "win-unpacked"
FROZEN_BACKEND = UNPACKED_DIR / "resources" / "backend" / "scena_backend" / "scena_backend.exe"


def check_unpacked_cleanliness() -> dict:
    assert UNPACKED_DIR.is_dir(), f"Cartella mancante: {UNPACKED_DIR}"
    assert FROZEN_BACKEND.is_file(), f"Backend frozen mancante: {FROZEN_BACKEND}"

    files = [p for p in UNPACKED_DIR.rglob("*") if p.is_file()]
    rels = [p.relative_to(UNPACKED_DIR).as_posix().lower() for p in files]

    forbidden_substrings = (
        "logos_clean",
        "ffmpeg.exe",
        "config.local.json",
        "vendor/twixy",
        "vendor/vazn",
        "youtube_service.js",
        "scena_catalog_private.key",
        ".env",
    )
    hits = [r for r in rels if any(f in r for f in forbidden_substrings)]
    assert not hits, f"Trovati file vietati in win-unpacked: {hits[:10]}"

    total_bytes = sum(p.stat().st_size for p in files)
    return {
        "file_count": len(files),
        "total_mb": round(total_bytes / (1024 * 1024), 2),
    }


def test_frozen_backend_zero_modules_and_dynamic_install() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="scena_frozen_smoke_"))
    proc = None
    try:
        keys_dir = tmp / "keys"
        dist_mods = tmp / "dist_mods"
        data_dir = tmp / "data"
        mods_dir = tmp / "modules"
        cfg_path = tmp / "config.local.json"

        # Mini logos_clean di test per sport
        mini_logos = tmp / "mini_logos"
        (mini_logos / "flags").mkdir(parents=True)
        (mini_logos / "flags" / "it.png").write_bytes(b"\x89PNG\r\n\x1a\nTEST")
        (mini_logos / "index.json").write_text(json.dumps({"flags": {"italy": "flags/it.png"}}), encoding="utf-8")

        kg = cmd_keygen(keys_dir)
        priv_key = Path(kg["private_key"])
        pub_b64 = kg["public_key_b64"]

        packed = {}
        for mod_name in ("youtube", "anime", "movies_tv", "twitch", "sport"):
            packed[mod_name] = pack_module(
                ROOT / "modules_src" / mod_name,
                dist_mods,
                logos_src=(mini_logos if mod_name == "sport" else None),
                key_path=priv_key,
            )

        token = secrets.token_hex(16)
        env = os.environ.copy()
        env.update({
            "SCENA_BACKEND_TOKEN": token,
            "SCENA_DATA_DIR": str(data_dir),
            "SCENA_MODULES_DIR": str(mods_dir),
            "SCENA_CONFIG_PATH": str(cfg_path),
            "SCENA_RESOURCES_DIR": str(UNPACKED_DIR / "resources"),
            "SCENA_CORE_VERSION": "0.1.0",
            "SCENA_CATALOG_PUBKEY_B64": pub_b64,
        })

        proc = subprocess.Popen(
            [str(FROZEN_BACKEND)],
            cwd=str(FROZEN_BACKEND.parent),
            env=env,
            stdout=subprocess.PIPE,
            stderr=None,
            text=True,
        )
        assert proc.stdout is not None
        hs_line = proc.stdout.readline().strip()
        assert hs_line, "Handshake vuoto dal backend frozen"
        hs = json.loads(hs_line)
        assert hs.get("ok") is True
        base = f"http://127.0.0.1:{hs['port']}"
        hdrs = {"X-Scena-Token": token}

        # 1) Core pulito: 0 moduli installati
        r_ov = requests.get(f"{base}/api/v1/store/overview", headers=hdrs, timeout=5)
        assert r_ov.status_code == 200
        ov = r_ov.json()
        assert ov["installed"] == [], f"Attesi 0 moduli iniziali, trovati: {ov['installed']}"

        # 2) Chiamata a modulo non installato -> 404 MODULE_NOT_INSTALLED (nessun crash)
        r_tw = requests.get(f"{base}/api/v1/twitch/home", headers=hdrs, timeout=5)
        assert r_tw.status_code == 404
        assert r_tw.json().get("error_code") == "MODULE_NOT_INSTALLED"

        # 3) Watch Party pronto anche con 0 moduli
        r_wp = requests.get(f"{base}/api/v1/watchparty/state", headers=hdrs, timeout=5)
        assert r_wp.status_code == 200 and r_wp.json().get("watchparty_protocol") == 1

        # 4) Installa dinamicamente i 5 moduli firmati dentro il backend frozen!
        for mod_name in ("youtube", "anime", "movies_tv", "twitch", "sport"):
            t0 = time.time()
            print(f"[smoke] installing {mod_name}...", flush=True)
            info = packed[mod_name]
            r_inst = requests.post(
                f"{base}/api/v1/store/install-zip",
                headers=hdrs,
                json={"zip_path": info["zip_path"]},
                timeout=35,
            )
            print(f"[smoke] {mod_name} -> HTTP {r_inst.status_code} ({time.time() - t0:.2f}s)", flush=True)
            assert r_inst.status_code == 200, f"Install {mod_name} fallita: {r_inst.status_code} {r_inst.text}"
            body = r_inst.json()
            assert body.get("ok") is True, f"Install {mod_name} risposta non ok: {body}"

        r_ov2 = requests.get(f"{base}/api/v1/store/overview", headers=hdrs, timeout=5)
        installed_ids = sorted(m["id"] for m in r_ov2.json()["installed"])
        assert installed_ids == ["anime", "movies_tv", "sport", "twitch", "youtube"], installed_ids

        # 5) Verifica che il modulo sport caricato nel frozen backend legga il logo da logos_clean.zip!
        r_logo = requests.get(f"{base}/api/v1/sport/logo", params={"rel": "flags/it.png", "token": token}, timeout=5)
        assert r_logo.status_code == 200 and r_logo.content.startswith(b"\x89PNG"), (r_logo.status_code, r_logo.content[:32])

        # 6) Disinstalla un modulo e verifica rimozione
        r_un = requests.post(f"{base}/api/v1/store/uninstall", headers=hdrs, json={"module_id": "anime"}, timeout=5)
        assert r_un.status_code == 200
        installed_after = sorted(m["id"] for m in r_un.json()["overview"]["installed"])
        assert installed_after == ["movies_tv", "sport", "twitch", "youtube"]
    finally:
        if proc is not None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
        shutil.rmtree(tmp, ignore_errors=True)


def check_repo_no_secrets() -> int:
    tracked = subprocess.check_output(["git", "ls-files"], cwd=str(ROOT), text=True).splitlines()
    bad_names = [
        f
        for f in tracked
        if any(x in f.lower() for x in ("config.local.json", ".env", "private.key", ".pem", "scena_catalog_private"))
    ]
    assert not bad_names, f"File sensibili tracciati su Git: {bad_names}"
    secret_rx = re.compile(
        r"(BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY|ghp_[A-Za-z0-9]{20,}|oauth:[A-Za-z0-9]{15,})"
    )
    hits = []
    for rel in tracked:
        fp = ROOT / rel
        if not fp.is_file() or fp.stat().st_size > 2_000_000:
            continue
        if rel.replace("\\", "/") == "tests/test_frozen_core_smoke.py":
            continue
        txt = fp.read_text(encoding="utf-8", errors="ignore")
        if secret_rx.search(txt):
            hits.append(rel)
    assert not hits, f"Possibili segreti trovati nei file Git: {hits}"
    return len(tracked)


if __name__ == "__main__":
    tracked_count = check_repo_no_secrets()
    stats = check_unpacked_cleanliness()
    test_frozen_backend_zero_modules_and_dynamic_install()
    print(f"FROZEN_CORE_SMOKE_PASSED tracked={tracked_count} stats={json.dumps(stats)}")
