import zipfile
from pathlib import Path

zip_path = Path("scena_sidebar_restore_fix_v1.0.37.zip")
if not zip_path.exists():
    raise FileNotFoundError(f"Manca {zip_path.resolve()} — mettilo nella cartella del progetto.")

with zipfile.ZipFile(zip_path, "r") as zf:
    for info in zf.infolist():
        if info.is_dir():
            continue
        out_file = Path(info.filename)
        out_file.parent.mkdir(parents=True, exist_ok=True)
        out_file.write_bytes(zf.read(info.filename))
        print(f"Aggiornato: {out_file}")
