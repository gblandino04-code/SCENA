"""Builder EXE Windows leggero per SCENA Core (Electron + Backend Python 3.12 Core senza moduli preinstallati).

I moduli (YouTube, Twitch, Sport con logos_clean.zip, Anime, Film & Serie TV e future app)
si impacchettano separatamente con `scripts/release_tools.py` e si scaricano dallo Store.

Uso:
    py -3.12 build_exe.py                -> Crea installer Windows (NSIS) + cartella win-unpacked/SCENA.exe
    py -3.12 build_exe.py --portable     -> Crea anche un singolo eseguibile Portable (SCENA Portable.exe)
    py -3.12 build_exe.py --skip-pip     -> Salta pip install se le librerie Python sono già pronte
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BUILD_ASSETS = ROOT / "build_assets"
BACKEND_DIST = BUILD_ASSETS / "backend"
PYI_WORK = BUILD_ASSETS / "pyi_work"
ICO_DST = BUILD_ASSETS / "logo.ico"
RELEASE_DIR = ROOT / "release"


def step(title: str) -> None:
    print(f"\n{'=' * 72}\n  {title}\n{'=' * 72}", flush=True)


def run_cmd(cmd: list[str], cwd: Path = ROOT, shell: bool = False) -> None:
    printable = " ".join(cmd) if isinstance(cmd, list) else str(cmd)
    print(f"> {printable}", flush=True)
    res = subprocess.run(cmd, cwd=str(cwd), shell=shell)
    if res.returncode != 0:
        raise SystemExit(f"[ERRORE] Comando fallito (exit {res.returncode}): {printable}")


def check_environment() -> tuple[str, str]:
    step("1/6 · Verifica ambiente (Python 3.12 + Node.js / npm)")
    if sys.version_info[:2] != (3, 12):
        raise SystemExit(
            f"[ERRORE] Serve Python 3.12 (trovato {sys.version_info.major}.{sys.version_info.minor}).\n"
            "Avvia con: py -3.12 build_exe.py"
        )
    print(f"Python OK: {sys.version.split()[0]} ({sys.executable})")

    npm_bin = shutil.which("npm.cmd") or shutil.which("npm")
    npx_bin = shutil.which("npx.cmd") or shutil.which("npx")
    if not npm_bin or not npx_bin:
        raise SystemExit("[ERRORE] Node.js / npm non trovato nel PATH. Installa Node.js >= 20.")
    print(f"npm OK: {npm_bin}")
    return npm_bin, npx_bin


def install_python_deps(skip_pip: bool) -> None:
    step("2/6 · Verifica e installazione librerie Python")
    if skip_pip:
        print("Saltato (--skip-pip).")
        return
    req = ROOT / "requirements.txt"
    run_cmd([sys.executable, "-m", "pip", "install", "--upgrade", "pip"])
    run_cmd([sys.executable, "-m", "pip", "install", "-r", str(req)])


def prepare_core_assets() -> None:
    step("3/6 · Preparazione icona Core e pulizia asset legacy pesanti")
    BUILD_ASSETS.mkdir(parents=True, exist_ok=True)
    # Rimuovi eventuali residui pre-store (logos_clean / ffmpeg) da build_assets
    for legacy_dir in (BUILD_ASSETS / "logos_clean", BUILD_ASSETS / "bin"):
        if legacy_dir.exists():
            shutil.rmtree(legacy_dir, ignore_errors=True)
            print(f"Rimosso residuo legacy: {legacy_dir}")

    logo_png = ROOT / "logo.png"
    existing_ico = ROOT / "logo.ico"

    if logo_png.is_file():
        from PIL import Image

        im = Image.open(logo_png).convert("RGBA")
        side = max(im.width, im.height, 256)
        canvas = Image.new("RGBA", (side, side), (0, 0, 0, 0))
        canvas.paste(im, ((side - im.width) // 2, (side - im.height) // 2), im)
        sizes = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]
        canvas.save(ICO_DST, format="ICO", sizes=sizes)
        print(f"Generata icona HD: {ICO_DST}")
    elif existing_ico.is_file():
        shutil.copy2(existing_ico, ICO_DST)
        print(f"Copiata icona esistente: {ICO_DST}")
    else:
        raise SystemExit("[ERRORE] Né logo.png né logo.ico trovati nella root di SCENA.")


def build_python_backend() -> None:
    step("4/6 · Compilazione backend Core Python 3.12 standalone (PyInstaller onedir)")
    if BACKEND_DIST.exists():
        shutil.rmtree(BACKEND_DIST, ignore_errors=True)
    if PYI_WORK.exists():
        shutil.rmtree(PYI_WORK, ignore_errors=True)

    run_cmd([
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--distpath",
        str(BACKEND_DIST),
        "--workpath",
        str(PYI_WORK),
        str(ROOT / "scena_backend.spec"),
    ])

    exe_path = BACKEND_DIST / "scena_backend" / "scena_backend.exe"
    if not exe_path.is_file():
        raise SystemExit(f"[ERRORE] Backend compilato non trovato in {exe_path}")
    print(f"Backend Core standalone pronto: {exe_path}")


def build_frontend(npm_bin: str) -> None:
    step("5/6 · Verifica dipendenze npm, Typecheck e Build Vite")
    eb_dir = ROOT / "node_modules" / "electron-builder"
    if not eb_dir.is_dir():
        run_cmd([npm_bin, "install", "--no-audit", "--no-fund"])
    run_cmd([npm_bin, "run", "typecheck"])
    run_cmd([npm_bin, "run", "build"])


def package_electron(npx_bin: str, include_portable: bool, portable_only: bool = False) -> None:
    step("6/6 · Creazione pacchetti Windows (electron-builder)")
    # Pulisci archivi NSIS/cartella unpacked precedenti per evitare errori 7za su residui corrotti
    if RELEASE_DIR.is_dir():
        for stale in RELEASE_DIR.glob("*.nsis.7z"):
            stale.unlink(missing_ok=True)
        for stale in RELEASE_DIR.glob("*.exe"):
            stale.unlink(missing_ok=True)
        for stale in RELEASE_DIR.glob("SCENA-Portable-*.zip"):
            stale.unlink(missing_ok=True)
        unpacked = RELEASE_DIR / "win-unpacked"
        if unpacked.exists():
            shutil.rmtree(unpacked, ignore_errors=True)

    cmd = [npx_bin, "electron-builder", "--win"]
    if portable_only:
        cmd += ["portable", "dir", "--x64"]
    elif include_portable:
        cmd += ["nsis", "portable", "dir", "--x64"]
    else:
        cmd += ["--x64"]
    # Non tentare pubblicazione automatica su GitHub durante la build locale
    cmd += ["--publish", "never"]
    run_cmd(cmd)

    # Se richiesto --portable / --portable-only, genera anche archivio ZIP Portable pronto all'uso con portable.flag
    if include_portable or portable_only:
        unpacked = RELEASE_DIR / "win-unpacked"
        if unpacked.is_dir():
            pkg = json.loads((ROOT / "package.json").read_text(encoding="utf-8"))
            ver = str(pkg.get("version") or "0.1.0")
            flag_path = unpacked / "portable.flag"
            flag_path.write_text("SCENA Portable Mode: i dati vengono salvati in SCENA_Data/ accanto a SCENA.exe\n", encoding="utf-8")
            zip_path = RELEASE_DIR / f"SCENA-Portable-{ver}.zip"
            with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
                for file_path in sorted(unpacked.rglob("*")):
                    if file_path.is_file():
                        zf.write(file_path, arcname=f"SCENA-Portable/{file_path.relative_to(unpacked)}")
            print(f"Creato archivio Portable ZIP (avvio istantaneo): {zip_path}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Crea installer / portable leggero Windows per SCENA Core")
    parser.add_argument("--portable", action="store_true", help="Genera anche SCENA Portable.exe e SCENA-Portable.zip")
    parser.add_argument("--portable-only", action="store_true", help="Genera solo la versione Portable (.exe + .zip, senza installer NSIS)")
    parser.add_argument("--skip-pip", action="store_true", help="Salta l'installazione pip delle librerie Python")
    args = parser.parse_args()

    t0 = time.time()
    npm_bin, npx_bin = check_environment()
    install_python_deps(skip_pip=args.skip_pip)
    prepare_core_assets()
    build_python_backend()
    build_frontend(npm_bin)
    package_electron(npx_bin, include_portable=args.portable, portable_only=args.portable_only)

    elapsed = int(time.time() - t0)
    print(f"\n{'=' * 72}")
    print(f"  BUILD CORE COMPLETATA CON SUCCESSO in {elapsed}s!")
    print(f"{'=' * 72}")
    if RELEASE_DIR.is_dir():
        print(f"Cartella output: {RELEASE_DIR}")
        for f in sorted(RELEASE_DIR.glob("*.exe")):
            sz_mb = f.stat().st_size / (1024 * 1024)
            print(f"  • Installer / EXE: {f.name} ({sz_mb:.1f} MB)")
        unpacked_dir = RELEASE_DIR / "win-unpacked"
        if unpacked_dir.is_dir():
            files = [p for p in unpacked_dir.rglob("*") if p.is_file()]
            total_mb = sum(p.stat().st_size for p in files) / (1024 * 1024)
            print(f"  • Cartella installata (win-unpacked): {total_mb:.1f} MB ({len(files)} file)")
            unpacked_exe = unpacked_dir / "SCENA.exe"
            if unpacked_exe.is_file():
                print(f"  • Eseguibile pronto: {unpacked_exe}")
    print()


if __name__ == "__main__":
    main()
