"""Gestore Moduli & Store SCENA: contratto manifest, verifica Ed25519/SHA256, estrazione sicura, loader importlib e rollback."""

from __future__ import annotations

import base64
import hashlib
import importlib.util
import json
import os
import re
import shutil
import stat
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import requests

try:
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    _HAS_CRYPTOGRAPHY = True
except Exception:
    InvalidSignature = Exception  # type: ignore[misc,assignment]
    Ed25519PublicKey = None  # type: ignore[assignment]
    _HAS_CRYPTOGRAPHY = False

from .pure_crypto import ed25519_verify_pure

from .config import (
    CORE_VERSION,
    DEFAULT_CATALOG_URL,
    IS_FROZEN,
    MODULES_DIR,
    PROJECT_ROOT,
    WATCHPARTY_PROTOCOL,
    load_local_config,
    save_local_config,
)
from .headless_stubs import install_headless_stubs

# Chiave pubblica Ed25519 (base64, 32 byte raw) del catalogo ufficiale SCENA.
# Generabile e aggiornabile via `scripts/release_tools.py keygen`; la chiave privata NON sta mai nel repo.
CATALOG_PUBLIC_KEY_B64 = os.environ.get("SCENA_CATALOG_PUBKEY_B64", "").strip() or (
    "KUrYGF08dyOcDU0s5/S83Y8NJOaKl1d0N3yq3LUi7Uk="
)

_RE_MOD_ID = re.compile(r"^[a-z][a-z0-9_]{1,31}$")
_RE_SEMVER = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")
_RE_SHA256 = re.compile(r"^[a-fA-F0-9]{64}$")

ALLOWED_CATEGORIES = frozenset(("video", "live", "sport", "anime", "movies_tv", "manga", "other"))
ALLOWED_PERMISSIONS = frozenset((
    "network",
    "proxy_hls",
    "proxy_media",
    "local_storage",
    "ipc_main",
    "watch_party",
))
ALLOWED_UI_PAGES = frozenset(("generic", "youtube", "twitch", "sport", "anime", "movies_tv", "manga"))

# Librerie Python e runtime condivisi garantiti nel Core di SCENA
CORE_SHARED_DEPS = frozenset((
    "requests",
    "urllib3",
    "certifi",
    "tzdata",
    "pillow",
    "pil",
    "cryptography",
    "pycryptodomex",
    "cryptodome",
    "electron",
    "youtubei.js",
))


class ModuleError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def parse_semver(ver: str) -> Tuple[int, int, int]:
    m = _RE_SEMVER.match(str(ver or "").strip())
    if not m:
        raise ValueError(f"Versione semver non valida: {ver!r}")
    return int(m.group(1)), int(m.group(2)), int(m.group(3))


def compare_semver(a: str, b: str) -> int:
    va, vb = parse_semver(a), parse_semver(b)
    return -1 if va < vb else (1 if va > vb else 0)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def verify_ed25519_sig(data: bytes, sig_b64: str, pubkey_b64: str) -> bool:
    try:
        pub_raw = base64.b64decode(pubkey_b64.strip(), validate=True)
        sig_raw = base64.b64decode(sig_b64.strip(), validate=True)
        if len(pub_raw) != 32 or len(sig_raw) != 64:
            return False
        if pub_raw == b"\x00" * 32:
            return False
        if _HAS_CRYPTOGRAPHY and Ed25519PublicKey is not None:
            Ed25519PublicKey.from_public_bytes(pub_raw).verify(sig_raw, data)
            return True
        return ed25519_verify_pure(pub_raw, sig_raw, data)
    except (ValueError, InvalidSignature, Exception):
        return False


def _is_safe_rel_path(rel: str) -> bool:
    if not rel or "\x00" in rel:
        return False
    norm = rel.replace("\\", "/")
    if norm.startswith("/") or re.match(r"^[a-zA-Z]:", norm):
        return False
    parts = [p for p in norm.split("/") if p]
    if not parts or any(p in (".", "..") for p in parts):
        return False
    return True


def check_declared_dependencies(deps: Sequence[str]) -> List[str]:
    """Restituisce l'elenco delle dipendenze dichiarate dal modulo che mancano nel Core."""
    stdlib = getattr(sys, "stdlib_module_names", frozenset())
    missing: List[str] = []
    for raw in deps:
        dep = str(raw or "").strip()
        if not dep:
            continue
        low = dep.lower()
        if low in CORE_SHARED_DEPS or dep in stdlib or low in stdlib:
            continue
        # Verifica anche se importabile nel runtime Python del Core
        if importlib.util.find_spec(dep) is not None:
            continue
        missing.append(dep)
    return missing


def validate_manifest(data: Any, core_version: str = CORE_VERSION) -> Dict[str, Any]:
    """Valida rigorosamente il manifest.json di un modulo SCENA."""
    if not isinstance(data, dict):
        raise ModuleError("INVALID_MANIFEST", "manifest.json non è un oggetto JSON valido.")

    mod_id = str(data.get("id") or "").strip()
    if not _RE_MOD_ID.match(mod_id):
        raise ModuleError("INVALID_MANIFEST", f"ID modulo non valido: {mod_id!r}")

    name = str(data.get("name") or "").strip()
    if not name or len(name) > 60:
        raise ModuleError("INVALID_MANIFEST", "Campo 'name' mancante o troppo lungo (max 60).")

    description = str(data.get("description") or "").strip()[:280]
    icon = str(data.get("icon") or "").strip()
    if icon and not _is_safe_rel_path(icon):
        raise ModuleError("INVALID_MANIFEST", f"Percorso icona non sicuro: {icon!r}")

    category = str(data.get("category") or "other").strip().lower()
    if category not in ALLOWED_CATEGORIES:
        raise ModuleError("INVALID_MANIFEST", f"Categoria non valida: {category!r}")

    version = str(data.get("version") or "").strip()
    min_core = str(data.get("min_core") or "0.1.0").strip()
    try:
        parse_semver(version)
        parse_semver(min_core)
    except ValueError as exc:
        raise ModuleError("INVALID_MANIFEST", str(exc)) from exc

    if compare_semver(core_version, min_core) < 0:
        raise ModuleError("CORE_TOO_OLD", f"Richiede SCENA {min_core} (attuale {core_version}).")

    wp_proto_raw = data.get("watchparty_protocol", WATCHPARTY_PROTOCOL)
    if isinstance(wp_proto_raw, bool) or not isinstance(wp_proto_raw, int) or wp_proto_raw < 1:
        raise ModuleError("INVALID_MANIFEST", "Campo 'watchparty_protocol' deve essere un intero >= 1.")

    entry = data.get("entry")
    if not isinstance(entry, dict):
        raise ModuleError("INVALID_MANIFEST", "Campo 'entry' mancante o non valido.")
    backend_entry = str(entry.get("backend") or "").strip()
    electron_entry = str(entry.get("electron") or "").strip()
    if not backend_entry and not electron_entry:
        raise ModuleError("INVALID_MANIFEST", "Il modulo deve dichiarare almeno 'entry.backend' o 'entry.electron'.")
    if backend_entry and not _is_safe_rel_path(backend_entry):
        raise ModuleError("INVALID_MANIFEST", f"entry.backend non sicuro: {backend_entry!r}")
    if electron_entry and not _is_safe_rel_path(electron_entry):
        raise ModuleError("INVALID_MANIFEST", f"entry.electron non sicuro: {electron_entry!r}")

    ui_page = str(data.get("ui_page") or "generic").strip().lower()
    if ui_page not in ALLOWED_UI_PAGES:
        ui_page = "generic"

    perms = data.get("permissions") or []
    if not isinstance(perms, list) or any(str(p) not in ALLOWED_PERMISSIONS for p in perms):
        raise ModuleError("INVALID_MANIFEST", "Campo 'permissions' contiene permessi non riconosciuti.")

    deps = data.get("dependencies") or []
    if not isinstance(deps, list):
        raise ModuleError("INVALID_MANIFEST", "Campo 'dependencies' deve essere una lista.")
    missing_deps = check_declared_dependencies(deps)
    if missing_deps:
        raise ModuleError(
            "MISSING_DEPENDENCIES",
            f"Il modulo '{mod_id}' richiede librerie assenti dal Core: {', '.join(missing_deps)}",
        )

    files_map = data.get("files") or {}
    if not isinstance(files_map, dict):
        raise ModuleError("INVALID_MANIFEST", "Campo 'files' (mappa sha256) non valido.")
    clean_files: Dict[str, str] = {}
    for rel, digest in files_map.items():
        if not _is_safe_rel_path(str(rel)) or not _RE_SHA256.match(str(digest or "")):
            raise ModuleError("INVALID_MANIFEST", f"Voce 'files' non valida: {rel!r}")
        clean_files[str(rel).replace("\\", "/")] = str(digest).lower()

    return {
        "id": mod_id,
        "name": name,
        "description": description,
        "icon": icon.replace("\\", "/") if icon else "",
        "category": category,
        "version": version,
        "min_core": min_core,
        "watchparty_protocol": int(wp_proto_raw),
        "entry": {"backend": backend_entry, "electron": electron_entry},
        "ui_page": ui_page,
        "permissions": [str(p) for p in perms],
        "dependencies": [str(d) for d in deps],
        "files": clean_files,
        "changelog": str(data.get("changelog") or "").strip()[:1000],
    }


def safe_extract_zip(zip_path: Path, dest_dir: Path) -> None:
    """Estrae uno zip bloccando path traversal (..), percorsi assoluti, drive letter e symlink."""
    dest_resolved = dest_dir.resolve()
    dest_dir.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path, "r") as zf:
        for info in zf.infolist():
            raw_name = info.filename
            # Blocca symlink POSIX nello zip
            unix_mode = (info.external_attr >> 16) & 0xFFFF
            if stat.S_ISLNK(unix_mode):
                raise ModuleError("UNSAFE_ZIP", f"Symlink non consentito nello zip: {raw_name!r}")
            if raw_name.endswith("/"):
                clean_dir = raw_name.rstrip("/")
                if clean_dir and not _is_safe_rel_path(clean_dir):
                    raise ModuleError("UNSAFE_ZIP", f"Percorso cartella non sicuro nello zip: {raw_name!r}")
                continue
            if not _is_safe_rel_path(raw_name):
                raise ModuleError("UNSAFE_ZIP", f"Path traversal rilevato nello zip: {raw_name!r}")
            target = (dest_resolved / raw_name).resolve()
            try:
                target.relative_to(dest_resolved)
            except ValueError as exc:
                raise ModuleError("UNSAFE_ZIP", f"Percorso fuori destinazione nello zip: {raw_name!r}") from exc
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info, "r") as src_f, target.open("wb") as dst_f:
                shutil.copyfileobj(src_f, dst_f)


def verify_manifest_file_hashes(module_dir: Path, manifest: Dict[str, Any]) -> None:
    files_map = manifest.get("files") or {}
    for rel, expected_hash in files_map.items():
        fp = (module_dir / rel).resolve()
        try:
            fp.relative_to(module_dir.resolve())
        except ValueError as exc:
            raise ModuleError("HASH_MISMATCH", f"Percorso file non valido: {rel}") from exc
        if not fp.is_file():
            raise ModuleError("HASH_MISMATCH", f"File dichiarato nel manifest mancante: {rel}")
        actual = sha256_file(fp)
        if actual.lower() != expected_hash.lower():
            raise ModuleError("HASH_MISMATCH", f"SHA256 non corrispondente per {rel}")


class ModuleContext:
    """Contesto passato al modulo Python al caricamento (`create_adapter(ctx)`)."""

    def __init__(self, module_id: str, version: str, module_dir: Path, core_version: str) -> None:
        self.module_id = module_id
        self.version = version
        self.module_dir = module_dir
        self.core_version = core_version


class ModuleManager:
    """Gestisce moduli installati su disco, loader dinamico isolato, catalogo remoto firmato e rollback."""

    def __init__(
        self,
        modules_dir: Optional[Path] = None,
        core_version: str = CORE_VERSION,
        catalog_pubkey_b64: Optional[str] = None,
        allow_insecure_test_urls: bool = False,
    ) -> None:
        self.modules_dir = Path(modules_dir or MODULES_DIR)
        self.modules_dir.mkdir(parents=True, exist_ok=True)
        self.core_version = core_version
        self.catalog_pubkey_b64 = (
            catalog_pubkey_b64 if catalog_pubkey_b64 is not None else CATALOG_PUBLIC_KEY_B64
        )
        self.allow_insecure_test_urls = allow_insecure_test_urls

        self._lock = threading.RLock()
        self._adapters: Dict[str, Any] = {}
        self._manifests: Dict[str, Dict[str, Any]] = {}
        self._errors: Dict[str, str] = {}

        self._catalog_cache: Dict[str, Any] = {}
        self._catalog_checked_at: float = 0.0
        self._catalog_error: str = ""
        self._http = requests.Session()
        self._http.headers.update({"User-Agent": f"SCENA/{core_version}"})

        self.load_all_installed()

    # --- Puntatore versione attiva ---
    def _active_file(self, module_id: str) -> Path:
        return self.modules_dir / module_id / "active.json"

    def _read_active_meta(self, module_id: str) -> Dict[str, Any]:
        af = self._active_file(module_id)
        if not af.is_file():
            return {}
        try:
            raw = json.loads(af.read_text(encoding="utf-8"))
            return raw if isinstance(raw, dict) else {}
        except Exception:
            return {}

    def _write_active_meta(self, module_id: str, active_ver: str, previous: List[str]) -> None:
        af = self._active_file(module_id)
        af.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "active": active_ver,
            "previous": [v for v in previous if v and v != active_ver][:5],
            "updated_at": int(time.time()),
        }
        tmp = af.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, af)

    def get_active_dir(self, module_id: str) -> Optional[Path]:
        meta = self._read_active_meta(module_id)
        ver = str(meta.get("active") or "").strip()
        if not ver:
            return None
        p = self.modules_dir / module_id / ver
        return p if p.is_dir() else None

    # --- Caricamento isolato con importlib ---
    def load_all_installed(self) -> None:
        with self._lock:
            if not self.modules_dir.is_dir():
                return
            for sub in sorted(self.modules_dir.iterdir()):
                if not sub.is_dir() or not _RE_MOD_ID.match(sub.name):
                    continue
                if not self._active_file(sub.name).is_file():
                    continue
                try:
                    self._load_module_locked(sub.name)
                except Exception as exc:
                    self._errors[sub.name] = str(exc)

    def _load_module_locked(self, module_id: str) -> Dict[str, Any]:
        mod_dir = self.get_active_dir(module_id)
        if mod_dir is None:
            raise ModuleError("NOT_INSTALLED", f"Modulo '{module_id}' non installato.")

        use_dev_src = False
        is_mobile = bool(os.environ.get("SCENA_MOBILE", "").strip())
        has_custom_mods_dir = bool(os.environ.get("SCENA_MODULES_DIR", "").strip())
        if not IS_FROZEN and not is_mobile and not has_custom_mods_dir and self.modules_dir.resolve() == MODULES_DIR.resolve():
            dev_dir = PROJECT_ROOT / "modules_src" / module_id
            if (dev_dir / "manifest.json").is_file():
                try:
                    dev_mf = json.loads((dev_dir / "manifest.json").read_text(encoding="utf-8"))
                    dev_be = str(((dev_mf or {}).get("entry") or {}).get("backend") or "").strip()
                    if not dev_be or (dev_dir / dev_be).is_file():
                        mod_dir = dev_dir
                        use_dev_src = True
                except Exception:
                    pass

        mf_path = mod_dir / "manifest.json"
        if not mf_path.is_file():
            raise ModuleError("INVALID_MANIFEST", f"manifest.json mancante per '{module_id}'.")
        manifest = validate_manifest(json.loads(mf_path.read_text(encoding="utf-8")), core_version=self.core_version)
        if manifest["id"] != module_id:
            raise ModuleError("INVALID_MANIFEST", f"ID manifest '{manifest['id']}' diverso da cartella '{module_id}'.")
        if not use_dev_src:
            verify_manifest_file_hashes(mod_dir, manifest)

        backend_entry = manifest["entry"].get("backend") or ""
        adapter_obj: Any = None
        if backend_entry:
            install_headless_stubs()
            entry_path = (mod_dir / backend_entry).resolve()
            if not entry_path.is_file():
                raise ModuleError("ENTRY_NOT_FOUND", f"Entry backend mancante: {backend_entry}")
            # Assicura che il modulo possa importare i propri file interni
            mod_dir_str = str(mod_dir)
            if mod_dir_str not in sys.path:
                sys.path.insert(0, mod_dir_str)
            py_mod_name = f"scena_mod_{module_id}_{manifest['version'].replace('.', '_')}"
            spec = importlib.util.spec_from_file_location(py_mod_name, str(entry_path))
            if spec is None or spec.loader is None:
                raise ModuleError("LOAD_FAILED", f"Impossibile creare spec importlib per {entry_path}")
            py_mod = importlib.util.module_from_spec(spec)
            sys.modules[py_mod_name] = py_mod
            spec.loader.exec_module(py_mod)
            ctx = ModuleContext(module_id, manifest["version"], mod_dir, self.core_version)
            if callable(getattr(py_mod, "create_adapter", None)):
                adapter_obj = py_mod.create_adapter(ctx)
            elif getattr(py_mod, "Adapter", None) is not None:
                adapter_obj = py_mod.Adapter(ctx)
            else:
                raise ModuleError("LOAD_FAILED", "Il modulo backend deve esporre create_adapter(ctx) o Adapter(ctx).")
            if callable(getattr(adapter_obj, "health", None)):
                h = adapter_obj.health()
                if isinstance(h, dict) and h.get("ok") is False:
                    raise ModuleError("HEALTH_FAILED", str(h.get("error") or "Healthcheck modulo fallito."))

        self._manifests[module_id] = manifest
        if adapter_obj is not None:
            self._adapters[module_id] = adapter_obj
        else:
            self._adapters.pop(module_id, None)
        self._errors.pop(module_id, None)
        return manifest

    def get_adapter(self, module_id: str) -> Optional[Any]:
        with self._lock:
            return self._adapters.get(module_id)

    def get_manifest(self, module_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            m = self._manifests.get(module_id)
            return dict(m) if m else None

    def is_installed(self, module_id: str) -> bool:
        with self._lock:
            return module_id in self._manifests

    @staticmethod
    def _dir_size_bytes(root: Path) -> int:
        if not root.is_dir():
            return 0
        total = 0
        try:
            for fp in root.rglob("*"):
                if fp.is_file():
                    try:
                        total += fp.stat().st_size
                    except OSError:
                        pass
        except OSError:
            pass
        return total

    def list_installed(self) -> List[Dict[str, Any]]:
        with self._lock:
            out: List[Dict[str, Any]] = []
            for mid, mf in sorted(self._manifests.items()):
                meta = self._read_active_meta(mid)
                active_dir = self.get_active_dir(mid)
                item = dict(mf)
                item["installed"] = True
                item["active_dir"] = str(active_dir or "")
                item["size"] = self._dir_size_bytes(self.modules_dir / mid)
                item["previous_versions"] = list(meta.get("previous") or [])
                item["load_error"] = self._errors.get(mid, "")
                out.append(item)
            return out

    # --- Installazione sicura + rollback automatico ---
    def install_from_zip(
        self,
        zip_path: Path,
        expected_sha256: str = "",
        min_version: str = "",
        sig_b64: str = "",
        require_signature: bool = True,
    ) -> Dict[str, Any]:
        zp = Path(zip_path)
        if not zp.is_file():
            raise ModuleError("FILE_NOT_FOUND", f"Archivio modulo non trovato: {zp}")

        actual_sha = sha256_file(zp)
        actual_size = zp.stat().st_size
        if expected_sha256 and actual_sha.lower() != expected_sha256.strip().lower():
            exp_short = expected_sha256.strip().lower()[:12]
            raise ModuleError(
                "HASH_MISMATCH",
                f"SHA256 dell'archivio .zip non valido (file corrotto o non allineato alla release). "
                f"Atteso {exp_short}..., ottenuto {actual_sha[:12]}... ({actual_size} byte).",
            )

        if require_signature:
            if not sig_b64:
                raise ModuleError("INVALID_SIGNATURE", "Firma Ed25519 mancante per l'installazione del modulo.")
            zip_bytes = zp.read_bytes()
            if not verify_ed25519_sig(zip_bytes, sig_b64, self.catalog_pubkey_b64):
                raise ModuleError("INVALID_SIGNATURE", "Firma Ed25519 dell'archivio .zip non valida.")

        tmp_root = Path(tempfile.mkdtemp(prefix="scena_mod_"))
        try:
            safe_extract_zip(zp, tmp_root)
            mf_path = tmp_root / "manifest.json"
            if not mf_path.is_file():
                raise ModuleError("INVALID_MANIFEST", "Archivio .zip privo di manifest.json alla radice.")
            manifest = validate_manifest(
                json.loads(mf_path.read_text(encoding="utf-8")),
                core_version=self.core_version,
            )
            verify_manifest_file_hashes(tmp_root, manifest)

            mod_id = manifest["id"]
            new_ver = manifest["version"]

            if min_version:
                if compare_semver(new_ver, min_version) < 0:
                    raise ModuleError(
                        "DOWNGRADE_BLOCKED",
                        f"Downgrade bloccato: versione {new_ver} inferiore alla minima consentita ({min_version}).",
                    )

            with self._lock:
                prev_meta = self._read_active_meta(mod_id)
                prev_active = str(prev_meta.get("active") or "")
                prev_list = list(prev_meta.get("previous") or [])
                if prev_active and compare_semver(new_ver, prev_active) < 0 and min_version:
                    raise ModuleError(
                        "DOWNGRADE_BLOCKED",
                        f"Downgrade bloccato ({new_ver} < {prev_active}).",
                    )

                target_dir = self.modules_dir / mod_id / new_ver
                if target_dir.exists():
                    shutil.rmtree(target_dir)
                target_dir.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(tmp_root), str(target_dir))

                next_prev = ([prev_active] if prev_active and prev_active != new_ver else []) + [
                    v for v in prev_list if v not in (prev_active, new_ver)
                ]
                self._write_active_meta(mod_id, new_ver, next_prev)

                try:
                    loaded_mf = self._load_module_locked(mod_id)
                    return {
                        "ok": True,
                        "module": loaded_mf,
                        "rolled_back": False,
                        "previous_version": prev_active or None,
                    }
                except Exception as load_exc:
                    # Rollback automatico alla versione precedente funzionante
                    shutil.rmtree(target_dir, ignore_errors=True)
                    if prev_active and (self.modules_dir / mod_id / prev_active).is_dir():
                        self._write_active_meta(mod_id, prev_active, prev_list)
                        try:
                            self._load_module_locked(mod_id)
                        except Exception:
                            pass
                        raise ModuleError(
                            "INSTALL_ROLLED_BACK",
                            f"Avvio di {mod_id} v{new_ver} fallito ({load_exc}): ripristinata v{prev_active}.",
                        ) from load_exc
                    af = self._active_file(mod_id)
                    if af.is_file():
                        af.unlink(missing_ok=True)
                    self._manifests.pop(mod_id, None)
                    self._adapters.pop(mod_id, None)
                    raise ModuleError(
                        "INSTALL_FAILED",
                        f"Avvio di {mod_id} v{new_ver} fallito: {load_exc}",
                    ) from load_exc
        finally:
            if tmp_root.exists():
                shutil.rmtree(tmp_root, ignore_errors=True)

    def uninstall_module(self, module_id: str) -> Dict[str, Any]:
        mid = str(module_id or "").strip()
        if not _RE_MOD_ID.match(mid):
            raise ModuleError("INVALID_ID", f"ID modulo non valido: {mid!r}")
        with self._lock:
            self._adapters.pop(mid, None)
            self._manifests.pop(mid, None)
            self._errors.pop(mid, None)
            mod_root = self.modules_dir / mid
            if mod_root.exists():
                shutil.rmtree(mod_root, ignore_errors=True)
        return {"ok": True, "uninstalled": mid}

    # --- Catalogo remoto firmato Ed25519 ---
    def _validate_remote_url(self, url: str) -> str:
        u = str(url or "").strip()
        parsed = urllib.parse.urlsplit(u)
        if parsed.scheme == "https" and parsed.netloc:
            return u
        if self.allow_insecure_test_urls and (
            parsed.scheme == "file" or (parsed.scheme == "http" and parsed.hostname in ("127.0.0.1", "localhost"))
        ):
            return u
        raise ModuleError("INSECURE_URL", f"URL non consentito (solo HTTPS): {u!r}")

    def _read_url_bytes(self, url: str, timeout: float = 12.0) -> bytes:
        u = self._validate_remote_url(url)
        parsed = urllib.parse.urlsplit(u)
        if parsed.scheme == "file":
            local_p = Path(urllib.request.url2pathname(parsed.path))
            return local_p.read_bytes()
        r = self._http.get(u, timeout=(10.0, timeout), headers={"Accept-Encoding": "identity"})
        if r.status_code != 200:
            raise ModuleError("NETWORK_ERROR", f"HTTP {r.status_code} su {u}")
        return r.content

    def _download_url_to_file(
        self,
        url: str,
        dest_path: Path,
        expected_size: int = 0,
        read_timeout: float = 120.0,
        retries: int = 3,
    ) -> int:
        u = self._validate_remote_url(url)
        parsed = urllib.parse.urlsplit(u)
        if parsed.scheme == "file":
            local_p = Path(urllib.request.url2pathname(parsed.path))
            shutil.copyfile(local_p, dest_path)
            return dest_path.stat().st_size

        last_exc: Optional[Exception] = None
        for attempt in range(1, max(1, retries) + 1):
            try:
                with self._http.get(
                    u,
                    stream=True,
                    timeout=(15.0, read_timeout),
                    headers={"Accept-Encoding": "identity"},
                ) as r:
                    if r.status_code != 200:
                        raise ModuleError("NETWORK_ERROR", f"HTTP {r.status_code} su {u}")
                    hdr_len_raw = r.headers.get("Content-Length")
                    hdr_len = int(hdr_len_raw) if (hdr_len_raw and hdr_len_raw.isdigit()) else 0
                    written = 0
                    with dest_path.open("wb") as fh:
                        for chunk in r.iter_content(chunk_size=262144):
                            if chunk:
                                fh.write(chunk)
                                written += len(chunk)
                    if hdr_len > 0 and written != hdr_len:
                        raise ModuleError("INCOMPLETE_DOWNLOAD", f"Download troncato ({written}/{hdr_len} byte).")
                    if expected_size > 0 and written != expected_size and attempt < retries:
                        raise ModuleError("SIZE_MISMATCH", f"Dimensione scaricata ({written} B) diversa dal catalogo ({expected_size} B).")
                    return written
            except Exception as exc:
                last_exc = exc
                if attempt < retries:
                    time.sleep(min(4.0, float(attempt)))
                    continue
        if isinstance(last_exc, ModuleError):
            raise last_exc
        raise ModuleError("NETWORK_ERROR", f"Download fallito da {u}: {last_exc}")

    def fetch_catalog(self, catalog_url: str = "", force: bool = False) -> Dict[str, Any]:
        with self._lock:
            if not force and self._catalog_cache and (time.time() - self._catalog_checked_at) < 21600:
                return {"ok": True, "catalog": self._catalog_cache, "offline": False, "error": ""}

        cfg = load_local_config()
        url = str(catalog_url or cfg.get("store_catalog_url") or DEFAULT_CATALOG_URL).strip()
        sig_url = url + ".sig"
        try:
            raw_index = self._read_url_bytes(url, timeout=10.0)
            raw_sig = self._read_url_bytes(sig_url, timeout=10.0).decode("utf-8").strip()
            if not verify_ed25519_sig(raw_index, raw_sig, self.catalog_pubkey_b64):
                raise ModuleError("INVALID_SIGNATURE", "Firma Ed25519 del catalogo index.json non valida.")
            parsed = json.loads(raw_index.decode("utf-8"))
            if not isinstance(parsed, dict) or not isinstance(parsed.get("modules"), list):
                raise ModuleError("INVALID_CATALOG", "Struttura index.json non valida.")
            # Valida che tutti gli URL dei moduli siano HTTPS (o test override)
            for item in parsed["modules"]:
                if isinstance(item, dict) and item.get("url"):
                    self._validate_remote_url(str(item["url"]))
            with self._lock:
                self._catalog_cache = parsed
                self._catalog_checked_at = time.time()
                self._catalog_error = ""
            return {"ok": True, "catalog": parsed, "offline": False, "error": ""}
        except Exception as exc:
            with self._lock:
                self._catalog_error = str(exc)
            return {
                "ok": False,
                "catalog": self._catalog_cache or {"modules": []},
                "offline": True,
                "error": str(exc),
            }

    def install_from_catalog(self, module_id: str, catalog_url: str = "") -> Dict[str, Any]:
        mid = str(module_id or "").strip()
        if not self._catalog_cache:
            self.fetch_catalog(catalog_url=catalog_url, force=True)
        modules = list((self._catalog_cache or {}).get("modules") or [])
        entry = next((m for m in modules if isinstance(m, dict) and m.get("id") == mid), None)
        if not entry:
            raise ModuleError("MODULE_NOT_IN_CATALOG", f"Modulo '{mid}' non presente nel catalogo firmato.")

        min_core = str(entry.get("min_core") or "0.1.0")
        if compare_semver(self.core_version, min_core) < 0:
            raise ModuleError("CORE_TOO_OLD", f"Richiede SCENA {min_core}")

        url = self._validate_remote_url(str(entry.get("url") or ""))
        expected_sha = str(entry.get("sha256") or "").strip().lower()
        if not _RE_SHA256.match(expected_sha):
            raise ModuleError("INVALID_CATALOG", f"SHA256 mancante nel catalogo per '{mid}'.")
        min_ver = str(entry.get("min_version") or entry.get("version") or "").strip()

        expected_size = int(entry.get("size") or 0)
        fd, tmp_name = tempfile.mkstemp(prefix=f"scena_{mid}_", suffix=".zip")
        os.close(fd)
        tmp_zip = Path(tmp_name)
        try:
            self._download_url_to_file(url, tmp_zip, expected_size=expected_size, read_timeout=120.0, retries=3)
            # L'autenticità è garantita dalla firma Ed25519 su index.json + SHA256 esatto dello zip elencato
            return self.install_from_zip(
                tmp_zip,
                expected_sha256=expected_sha,
                min_version=min_ver,
                require_signature=False,
            )
        finally:
            tmp_zip.unlink(missing_ok=True)

    def get_store_overview(self, refresh: bool = False, mark_seen: bool = False) -> Dict[str, Any]:
        cat_res = self.fetch_catalog(force=refresh)
        catalog = cat_res.get("catalog") or {"modules": []}
        cfg = load_local_config()
        channel = str(cfg.get("store_channel") or "stable").strip().lower()
        seen_set = set(str(x) for x in (cfg.get("store_seen_apps") or []))

        installed_list = self.list_installed()
        installed_map = {m["id"]: m for m in installed_list}

        updates: List[Dict[str, Any]] = []
        discover: List[Dict[str, Any]] = []
        all_catalog_ids: List[str] = []

        for raw in (catalog.get("modules") or []):
            if not isinstance(raw, dict) or not raw.get("id"):
                continue
            item_ch = str(raw.get("channel") or "stable").strip().lower()
            if channel == "stable" and item_ch == "beta":
                continue
            mid = str(raw["id"])
            all_catalog_ids.append(mid)
            min_core = str(raw.get("min_core") or "0.1.0")
            core_ok = True
            try:
                core_ok = compare_semver(self.core_version, min_core) >= 0
            except ValueError:
                core_ok = False
            card = {
                "id": mid,
                "name": str(raw.get("name") or mid),
                "description": str(raw.get("description") or ""),
                "icon": str(raw.get("icon") or f"app-icons/{mid}.png"),
                "category": str(raw.get("category") or "other"),
                "version": str(raw.get("version") or "0.1.0"),
                "min_core": min_core,
                "core_compatible": core_ok,
                "core_requirement_message": "" if core_ok else f"Richiede SCENA {min_core}",
                "size": int(raw.get("size") or 0),
                "changelog": str(raw.get("changelog") or ""),
                "channel": item_ch,
                "is_new": mid not in seen_set,
            }
            if mid in installed_map:
                cur_ver = installed_map[mid]["version"]
                try:
                    if compare_semver(card["version"], cur_ver) > 0:
                        card["installed_version"] = cur_ver
                        updates.append(card)
                except ValueError:
                    pass
            else:
                discover.append(card)

        if mark_seen and all_catalog_ids:
            merged_seen = sorted(seen_set.union(all_catalog_ids))
            if merged_seen != sorted(seen_set):
                cfg["store_seen_apps"] = merged_seen
                save_local_config(cfg)

        unread_new_count = sum(1 for c in discover if c.get("is_new"))
        total_installed_size = sum(int(m.get("size") or 0) for m in installed_list)
        return {
            "ok": True,
            "core_version": self.core_version,
            "watchparty_protocol": WATCHPARTY_PROTOCOL,
            "offline": bool(cat_res.get("offline")),
            "catalog_error": str(cat_res.get("error") or ""),
            "checked_at": int(self._catalog_checked_at),
            "installed": installed_list,
            "total_installed_size": total_installed_size,
            "updates": updates,
            "discover": discover,
            "badge_count": len(updates) + unread_new_count,
            "updates_count": len(updates),
            "unread_new_count": unread_new_count,
        }
