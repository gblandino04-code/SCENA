"""Builder completo EXE Windows per SCENA (Electron + Backend Python 3.12 + Librerie + Loghi VAZN + FFmpeg).

Uso:
    python build_exe.py                -> Crea installer Windows (NSIS) + cartella pronta win-unpacked/SCENA.exe
    python build_exe.py --portable     -> Crea anche un singolo eseguibile Portable (SCENA Portable.exe)
    python build_exe.py --skip-pip     -> Salta pip install se le librerie Python sono già pronte
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BUILD_ASSETS = ROOT / "build_assets"
LOGOS_DST = BUILD_ASSETS / "logos_clean"
BIN_DST = BUILD_ASSETS / "bin"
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
    step("1/7 · Verifica ambiente (Python 3.12 + Node.js / npm)")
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
    step("2/7 · Verifica e installazione librerie Python")
    if skip_pip:
        print("Saltato (--skip-pip).")
        return
    req = ROOT / "requirements.txt"
    run_cmd([sys.executable, "-m", "pip", "install", "--upgrade", "pip"])
    run_cmd([sys.executable, "-m", "pip", "install", "-r", str(req)])


def build_ico() -> None:
    step("3/7 · Preparazione icona SCENA (logo.ico multi-risoluzione)")
    BUILD_ASSETS.mkdir(parents=True, exist_ok=True)
    logo_png = ROOT / "logo.png"
    existing_ico = ROOT / "logo.ico"

    if logo_png.is_file():
        from PIL import Image

        im = Image.open(logo_png).convert("RGBA")
        # Rende l'immagine perfettamente quadrata centrata prima di esportare ICO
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


def sync_logos_and_ffmpeg() -> None:
    step("4/7 · Inclusione loghi squadre/bandiere (VAZN logos_clean) + FFmpeg")
    logo_sources = [
        ROOT / "vendor" / "vazn" / "logos_clean",
        ROOT.parent / "VAZN" / "logos_clean",
        ROOT / "logos_clean",
    ]
    src_logos = next((p for p in logo_sources if p.is_dir() and (p / "index.json").is_file()), None)
    if src_logos is None:
        raise SystemExit(
            "[ERRORE] Cartella 'logos_clean' (con index.json) non trovata!\n"
            f"Cercata in: {', '.join(str(p) for p in logo_sources)}"
        )

    print(f"Sorgente loghi trovata: {src_logos}")
    LOGOS_DST.mkdir(parents=True, exist_ok=True)

    robocopy = shutil.which("robocopy")
    if robocopy and os.name == "nt":
        # Robocopy multi-thread: sincronizza ~10.000 PNG in pochi secondi (exit code 0..7 = successo)
        rc = subprocess.run(
            [
                robocopy,
                str(src_logos),
                str(LOGOS_DST),
                "/MIR",
                "/NFL",
                "/NDL",
                "/NJH",
                "/NJS",
                "/R:2",
                "/W:1",
                "/MT:16",
                "/XD",
                "__pycache__",
            ]
        ).returncode
        if rc >= 8:
            raise SystemExit(f"[ERRORE] Robocopy fallito con codice {rc}")
    else:
        if LOGOS_DST.exists():
            shutil.rmtree(LOGOS_DST)
        shutil.copytree(src_logos, LOGOS_DST, ignore=shutil.ignore_patterns("__pycache__"))

    png_count = sum(1 for _ in LOGOS_DST.rglob("*.png"))
    print(f"Loghi & bandiere inclusi in {LOGOS_DST}: {png_count} file PNG + index.json + logo_lookup.py")

    # FFmpeg opzionale per Twitch Clip Studio (.mp4)
    BIN_DST.mkdir(parents=True, exist_ok=True)
    ffmpeg_candidates = [
        Path(shutil.which("ffmpeg") or ""),
        ROOT / "vendor" / "twixy" / "ffmpeg.exe",
        ROOT / "vendor" / "ffmpeg" / "ffmpeg.exe",
        ROOT.parent / "Twixy Claude" / "ffmpeg.exe",
        ROOT.parent / "Twixy Complete" / "ffmpeg.exe",
        Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WinGet" / "Links" / "ffmpeg.exe",
        Path("C:/ffmpeg/bin/ffmpeg.exe"),
    ]
    ff_src = next((p for p in ffmpeg_candidates if str(p) and p.is_file()), None)
    if ff_src is not None:
        dst_ff = BIN_DST / "ffmpeg.exe"
        shutil.copy2(ff_src, dst_ff)
        print(f"FFmpeg incluso: {dst_ff} (da {ff_src})")
    else:
        (BIN_DST / ".keep").write_text("optional ffmpeg folder\n", encoding="utf-8")
        print("Nota: ffmpeg.exe non trovato sul PC (le clip funzioneranno comunque in .ts o con ffmpeg nel PATH).")


def build_python_backend() -> None:
    step("5/7 · Compilazione backend Python 3.12 standalone (PyInstaller)")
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
    print(f"Backend standalone pronto: {exe_path}")


def build_frontend(npm_bin: str) -> None:
    step("6/7 · Installazione dipendenze npm, Typecheck e Build Vite")
    eb_dir = ROOT / "node_modules" / "electron-builder"
    if not eb_dir.is_dir():
        run_cmd([npm_bin, "install", "--no-audit", "--no-fund"])
    run_cmd([npm_bin, "run", "typecheck"])
    run_cmd([npm_bin, "run", "build"])


def package_electron(npx_bin: str, include_portable: bool) -> None:
    step("7/7 · Creazione EXE Windows finale (electron-builder)")
    cmd = [npx_bin, "electron-builder", "--win"]
    if include_portable:
        cmd += ["nsis", "portable", "dir", "--x64"]
    else:
        cmd += ["--x64"]
    run_cmd(cmd)


def main() -> None:
    parser = argparse.ArgumentParser(description="Crea EXE completo Windows per SCENA")
    parser.add_argument("--portable", action="store_true", help="Genera anche il file singolo SCENA Portable.exe")
    parser.add_argument("--skip-pip", action="store_true", help="Salta l'installazione pip delle librerie Python")
    args = parser.parse_args()

    t0 = time.time()
    npm_bin, npx_bin = check_environment()
    install_python_deps(skip_pip=args.skip_pip)
    build_ico()
    sync_logos_and_ffmpeg()
    build_python_backend()
    build_frontend(npm_bin)
    package_electron(npx_bin, include_portable=args.portable)

    elapsed = int(time.time() - t0)
    print(f"\n{'=' * 72}")
    print(f"  BUILD COMPLETATA CON SUCCESSO in {elapsed}s!")
    print(f"{'=' * 72}")
    if RELEASE_DIR.is_dir():
        print(f"Cartella output: {RELEASE_DIR}")
        for f in sorted(RELEASE_DIR.glob("*.exe")):
            sz_mb = f.stat().st_size / (1024 * 1024)
            print(f"  • Installer / EXE: {f.name} ({sz_mb:.1f} MB)")
        unpacked_exe = RELEASE_DIR / "win-unpacked" / "SCENA.exe"
        if unpacked_exe.is_file():
            print(f"  • App pronta all'uso (senza installare): {unpacked_exe}")
    print()


if __name__ == "__main__":
    main()
