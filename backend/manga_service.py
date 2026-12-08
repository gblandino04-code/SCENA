"""Servizio App Manga globale di SCENA (Fase 3).

Architettura offline-first e data-only:
- Catalogo siti dichiarativo (manga_sites.json + manga_custom_sites): Comix.to, AsuraScans, MangaUnion + siti custom.
- Parser URL + numeri capitolo: salva `chapter_text` ("12.5", "0", "Extra") e `chapter_num` (float per ordinamento e max()).
- Regola lettura configurabile: letto solo se `ratio >= manga_read_scroll_ratio` (default 0.85) E `dwell_sec >= manga_read_dwell_sec` (default 25s).
- Ripresa posizione via `img_index` (IntersectionObserver sulle <img> del reader, mai pixel di scroll).
- Doppio livello `site_series` + `series` canonica (AniList / MangaUpdates / MangaDex) per unificare la stessa serie su siti diversi.
- Segnalibri capitoli globali cross-sito + cronologia con retention limitata (ultimi 200 elementi).
- Tombstone `deleted_at` e `updated_at` compatibili con Supabase RLS (`manga_series`, `manga_site_series`, `manga_library`, `manga_progress`).
"""

from __future__ import annotations

import copy
import datetime
import hashlib
import json
import os
import re
import threading
import time
import urllib.parse
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import requests

from .config import DATA_DIR, PROJECT_ROOT, load_local_config

DEFAULT_MANGA_SITES: List[Dict[str, Any]] = [
    {
        "id": "comix",
        "domain": "comix.to",
        "name": "Comix.to",
        "base_url": "https://comix.to",
        "hosts": ["comix.to", "www.comix.to"],
        "description": "Catalogo manga, manhwa e manhua ad alta velocità con reader verticale.",
        "series_url_regex": r"/(?:title|manga|comic|series)/([^/?#]+)",
        "chapter_url_regex": r"/(?:title|manga|comic|series)/([^/?#]+)/(?:[^/?#]*?(?:ch(?:apter)?[-_.]?))?(\d+(?:[.-]\d+)?|extra|special|prologue)",
        "reader_img_selectors": ["main img", ".reader img", ".chapter-images img", "img[data-src]", "img"],
        "ad_block_domains": [
            "doubleclick.net", "googlesyndication.com", "popads.net", "popcash.net",
            "exoclick.com", "juicyads.com", "adsterra.com", "onclickalgo.com", "tsyndicate.com",
        ],
    },
    {
        "id": "asurascans",
        "domain": "asurascans.com",
        "name": "AsuraScans",
        "base_url": "https://asuracomic.net",
        "hosts": ["asurascans.com", "www.asurascans.com", "asuracomic.net", "www.asuracomic.net"],
        "description": "Manhwa e webtoon action/fantasy tradotti da Asura Scans.",
        "series_url_regex": r"/series/([^/?#]+)",
        "chapter_url_regex": r"/series/([^/?#]+)/chapter/(\d+(?:[.-]\d+)?|extra|special|prologue)",
        "reader_img_selectors": ["img[alt*='chapter' i]", "div.w-full img", "main img", "img"],
        "ad_block_domains": [
            "doubleclick.net", "googlesyndication.com", "popads.net", "popcash.net",
            "exoclick.com", "adsterra.com", "mgid.com", "taboola.com",
        ],
    },
    {
        "id": "mangaunion",
        "domain": "mangaunion.com",
        "name": "MangaUnion",
        "base_url": "https://mangaunion.com",
        "hosts": ["mangaunion.com", "www.mangaunion.com"],
        "description": "Manga, manhwa e manhua multi-genere con capitoli aggiornati.",
        "series_url_regex": r"/(?:manga|series|comic)/([^/?#]+)",
        "chapter_url_regex": r"/(?:manga|series|comic)/([^/?#]+)/(?:chapter[-_.]?|ch[-_.]?)(\d+(?:[.-]\d+)?|extra|special|prologue)",
        "reader_img_selectors": [".reading-content img", ".chapter-content img", "main img", "img"],
        "ad_block_domains": [
            "doubleclick.net", "googlesyndication.com", "popads.net", "popcash.net",
            "exoclick.com", "adsterra.com", "propellerads.com",
        ],
    },
]

_GENERIC_SERIES_RE = re.compile(r"/(?:manga|series|title|comic|webtoon|read)/([^/?#]+)", re.I)
_GENERIC_CHAPTER_RE = re.compile(
    r"(?:chapter|chap|ch|ep|episode)[-_./ ]*(\d+(?:[.-]\d+)?|extra|special|prologue|oneshot)",
    re.I,
)
_HISTORY_MAX_ITEMS = 200


def _utc_iso(ts: Optional[float] = None) -> str:
    dt = (
        datetime.datetime.fromtimestamp(ts, tz=datetime.timezone.utc)
        if ts is not None
        else datetime.datetime.now(datetime.timezone.utc)
    )
    return dt.isoformat().replace("+00:00", "Z")


def normalize_manga_title(title: str) -> str:
    """Normalizza il titolo (minuscolo, senza punteggiatura né suffissi capitolo) per il matching canonico."""
    s = str(title or "").strip()
    s = re.sub(r"\s*[-–|•]\s*(?:chapter|chap|ch\.?|cap\.?|ep\.?)\s*[\d.\w]+.*$", "", s, flags=re.I)
    s = re.sub(r"\s*[-–|•]\s*(?:comix\.to|asura\s*scans?|asura\s*comic|mangaunion).*$", "", s, flags=re.I)
    s = re.sub(r"[^\w\s]", " ", s, flags=re.UNICODE)
    s = re.sub(r"\s+", " ", s).strip().lower()
    return s


def slug_to_title(slug: str) -> str:
    s = urllib.parse.unquote(str(slug or "")).strip()
    # Rimuove eventuali hash finali tipo "-a1b2c3d4" tipici di AsuraScans
    s = re.sub(r"-[0-9a-f]{6,10}$", "", s, flags=re.I)
    s = re.sub(r"[-_]+", " ", s).strip()
    return " ".join(w.capitalize() for w in s.split()) if s else "Serie senza titolo"


def parse_chapter_number(raw_text: Any) -> Tuple[str, float]:
    """Restituisce (chapter_text, chapter_num).

    Esempi:
    - "12.5" -> ("12.5", 12.5)
    - "12-5" -> ("12.5", 12.5)
    - "0" -> ("0", 0.0)
    - "Chapter 120" -> ("120", 120.0)
    - "Extra" -> ("Extra", -1.0)
    """
    txt = str(raw_text or "").strip()
    if not txt:
        return "", -1.0
    m = re.search(r"(\d+(?:[.-]\d+)?)", txt)
    if m:
        norm_num = m.group(1).replace("-", ".")
        try:
            fval = float(norm_num)
            clean_txt = str(int(fval)) if fval.is_integer() and "." not in norm_num else norm_num
            return clean_txt, fval
        except Exception:
            pass
    low = txt.lower()
    if low in ("prologue", "prologo"):
        return "Prologue", 0.0
    if low in ("extra", "special", "oneshot", "bonus"):
        return txt.capitalize(), -1.0
    return txt[:32], -1.0


def load_manga_sites_registry(cfg: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
    """Carica il registro data-only dei siti manga (built-in + custom dell'utente)."""
    cfg = cfg if isinstance(cfg, dict) else load_local_config()
    sites_by_id: Dict[str, Dict[str, Any]] = {}

    json_candidates = [
        PROJECT_ROOT / "modules_src" / "manga" / "manga_sites.json",
        Path(__file__).resolve().parent / "manga_sites.json",
    ]
    loaded_raw: List[Dict[str, Any]] = []
    for cand in json_candidates:
        if cand.is_file():
            try:
                data = json.loads(cand.read_text(encoding="utf-8"))
                if isinstance(data, dict) and isinstance(data.get("sites"), list):
                    loaded_raw = data["sites"]
                    break
            except Exception:
                pass
    if not loaded_raw:
        loaded_raw = copy.deepcopy(DEFAULT_MANGA_SITES)

    enabled_map = cfg.get("manga_enabled_sites") if isinstance(cfg.get("manga_enabled_sites"), dict) else {}
    for s in loaded_raw:
        if not isinstance(s, dict) or not s.get("id"):
            continue
        item = copy.deepcopy(s)
        dom = str(item.get("domain") or "").strip().lower()
        item["enabled"] = bool(enabled_map.get(dom, True)) if dom else True
        item["custom"] = False
        sites_by_id[str(item["id"])] = item

    # Siti custom aggiunti dall'utente (solo dati JSON, mai JS remoto)
    custom_list = cfg.get("manga_custom_sites") if isinstance(cfg.get("manga_custom_sites"), list) else []
    for cs in custom_list:
        if not isinstance(cs, dict):
            continue
        raw_url = str(cs.get("url") or "").strip()
        if not raw_url.startswith(("http://", "https://")):
            continue
        parsed = urllib.parse.urlsplit(raw_url)
        host = (parsed.hostname or "").lower().removeprefix("www.")
        if not host:
            continue
        sid = re.sub(r"[^a-z0-9_]+", "_", host.split(".")[0]) or hashlib.sha1(host.encode()).hexdigest()[:8]
        if sid in sites_by_id:
            continue
        sites_by_id[sid] = {
            "id": sid,
            "domain": host,
            "name": str(cs.get("name") or host),
            "base_url": f"{parsed.scheme}://{parsed.netloc}",
            "hosts": [host, f"www.{host}"],
            "description": "Sito personalizzato aggiunto dall'utente (estrattore generico).",
            "series_url_regex": _GENERIC_SERIES_RE.pattern,
            "chapter_url_regex": _GENERIC_CHAPTER_RE.pattern,
            "reader_img_selectors": ["main img", ".reading-content img", "article img", "img"],
            "ad_block_domains": ["doubleclick.net", "googlesyndication.com", "popads.net", "popcash.net", "adsterra.com"],
            "enabled": bool(enabled_map.get(host, True)),
            "custom": True,
        }

    return list(sites_by_id.values())


def parse_manga_url(url: str, sites: Optional[List[Dict[str, Any]]] = None, page_title: str = "") -> Dict[str, Any]:
    """Analizza un URL di un sito manga restituendo site_id, series_slug, chapter_text, chapter_num e is_chapter."""
    clean_url = str(url or "").strip()
    parsed = urllib.parse.urlsplit(clean_url)
    host = (parsed.hostname or "").lower()
    path = parsed.path or "/"
    reg = sites if sites is not None else load_manga_sites_registry()

    matched_site: Optional[Dict[str, Any]] = None
    for s in reg:
        hosts = [str(h).lower() for h in (s.get("hosts") or [])]
        dom = str(s.get("domain") or "").lower()
        if host in hosts or (dom and (host == dom or host.endswith("." + dom))):
            matched_site = s
            break

    site_id = str(matched_site["id"]) if matched_site else re.sub(r"[^a-z0-9]+", "_", host.removeprefix("www.")) or "unknown"
    series_slug = ""
    chapter_text = ""
    chapter_num = -1.0
    is_chapter = False

    if matched_site and matched_site.get("chapter_url_regex"):
        try:
            m = re.search(str(matched_site["chapter_url_regex"]), path, flags=re.I)
            if m:
                if m.lastindex and m.lastindex >= 2:
                    series_slug = m.group(1).strip("/")
                    chapter_text, chapter_num = parse_chapter_number(m.group(2))
                    is_chapter = bool(chapter_text)
                elif m.lastindex == 1:
                    chapter_text, chapter_num = parse_chapter_number(m.group(1))
                    is_chapter = bool(chapter_text)
        except Exception:
            pass

    if not series_slug and matched_site and matched_site.get("series_url_regex"):
        try:
            m_s = re.search(str(matched_site["series_url_regex"]), path, flags=re.I)
            if m_s:
                series_slug = m_s.group(1).strip("/")
        except Exception:
            pass

    if not series_slug:
        m_gs = _GENERIC_SERIES_RE.search(path)
        if m_gs:
            series_slug = m_gs.group(1).strip("/")

    if not is_chapter:
        m_gc = _GENERIC_CHAPTER_RE.search(path) or _GENERIC_CHAPTER_RE.search(page_title)
        if m_gc:
            chapter_text, chapter_num = parse_chapter_number(m_gc.group(1))
            is_chapter = bool(chapter_text)

    if not series_slug and page_title:
        norm = normalize_manga_title(page_title)
        if norm:
            series_slug = re.sub(r"\s+", "-", norm)[:80]

    series_title = slug_to_title(series_slug) if series_slug else (normalize_manga_title(page_title).title() or "Manga")
    base_origin = f"{parsed.scheme}://{parsed.netloc}" if parsed.scheme and parsed.netloc else ""
    series_url = f"{base_origin}/series/{series_slug}" if (base_origin and series_slug and site_id == "asurascans") else (
        f"{base_origin}/title/{series_slug}" if (base_origin and series_slug and site_id == "comix") else (
            f"{base_origin}/manga/{series_slug}" if (base_origin and series_slug) else clean_url
        )
    )

    return {
        "site_id": site_id,
        "site_name": str(matched_site["name"]) if matched_site else (host.removeprefix("www.") or "Sito"),
        "host": host,
        "url": clean_url,
        "series_slug": series_slug.lower(),
        "series_title": series_title,
        "series_url": series_url,
        "chapter_text": chapter_text,
        "chapter_num": chapter_num,
        "is_chapter": is_chapter,
    }


def build_injected_tracker_script(
    *,
    resume_img_index: int = 0,
    allowed_hosts: Optional[List[str]] = None,
    img_selectors: Optional[List[str]] = None,
) -> str:
    """Genera lo script JS iniettato nel reader browser (Electron WebContentsView / Android WebView).
    - Verifica l'origin rispetto alla allowlist prima di inviare eventi al bridge.
    - Usa IntersectionObserver sulle <img> del reader per calcolare `img_index` e `ratio`.
    - Riprende esattamente da `resume_img_index` al caricamento (mai pixel di scroll!).
    - Misura il tempo attivo `dwell_sec` (si mette in pausa se il tab è nascosto).
    """
    hosts_json = json.dumps([str(h).lower() for h in (allowed_hosts or [])])
    sels_json = json.dumps(img_selectors or ["main img", ".reading-content img", ".chapter-images img", "img"])
    resume_idx = max(0, int(resume_img_index or 0))

    return f"""(function() {{
  if (window.__scenaMangaTrackerLoaded) return;
  window.__scenaMangaTrackerLoaded = true;
  var ALLOWED_HOSTS = {hosts_json};
  var IMG_SELECTORS = {sels_json};
  var RESUME_IMG_INDEX = {resume_idx};
  var curHost = String(location.hostname || '').toLowerCase();
  if (ALLOWED_HOSTS.length > 0 && !ALLOWED_HOSTS.some(function(h) {{ return curHost === h || curHost.endsWith('.' + h); }})) {{
    return;
  }}

  var lastUrl = location.href;
  var dwellSec = 0;
  var maxRatio = 0;
  var currentImgIndex = 0;
  var totalImgs = 0;
  var resumedDone = false;
  var observer = null;

  function collectReaderImages() {{
    var best = [];
    for (var i = 0; i < IMG_SELECTORS.length; i++) {{
      try {{
        var list = Array.prototype.slice.call(document.querySelectorAll(IMG_SELECTORS[i]));
        var filtered = list.filter(function(img) {{
          var r = img.getBoundingClientRect();
          var w = Math.max(img.naturalWidth || 0, r.width || 0);
          var h = Math.max(img.naturalHeight || 0, r.height || 0);
          return w >= 220 && h >= 180;
        }});
        if (filtered.length > best.length) best = filtered;
      }} catch (e) {{}}
    }}
    return best;
  }}

  function emitEvent(reason) {{
    var payload = {{
      url: location.href,
      title: document.title || '',
      img_index: currentImgIndex,
      total_imgs: totalImgs,
      ratio: Number(maxRatio.toFixed(4)),
      dwell_sec: dwellSec,
      reason: reason || 'tick'
    }};
    try {{
      if (window.__scenaMangaBridge && typeof window.__scenaMangaBridge.reportProgress === 'function') {{
        window.__scenaMangaBridge.reportProgress(JSON.stringify(payload));
      }} else if (window.ScenaMangaAndroid && typeof window.ScenaMangaAndroid.reportProgress === 'function') {{
        window.ScenaMangaAndroid.reportProgress(JSON.stringify(payload));
      }}
    }} catch (e) {{}}
  }}

  function setupObserver() {{
    var imgs = collectReaderImages();
    totalImgs = imgs.length;
    if (observer) {{
      try {{ observer.disconnect(); }} catch (e) {{}}
    }}
    if (imgs.length === 0) return;

    if (!resumedDone && RESUME_IMG_INDEX > 0 && RESUME_IMG_INDEX < imgs.length) {{
      resumedDone = true;
      var targetImg = imgs[RESUME_IMG_INDEX];
      setTimeout(function() {{
        try {{ targetImg.scrollIntoView({{ behavior: 'auto', block: 'start' }}); }} catch (e) {{}}
      }}, 350);
    }}

    observer = new IntersectionObserver(function(entries) {{
      for (var i = 0; i < entries.length; i++) {{
        var en = entries[i];
        if (!en.isIntersecting) continue;
        var idx = imgs.indexOf(en.target);
        if (idx >= 0) {{
          currentImgIndex = idx;
          var r = (idx + 1) / Math.max(1, imgs.length);
          if (r > maxRatio) maxRatio = Math.min(1, r);
        }}
      }}
    }}, {{ threshold: [0.15, 0.5] }});

    for (var j = 0; j < imgs.length; j++) {{
      observer.observe(imgs[j]);
    }}
  }}

  function fallbackScrollRatio() {{
    var doc = document.documentElement;
    var maxScroll = Math.max(1, (doc.scrollHeight || 0) - window.innerHeight);
    var r = Math.min(1, Math.max(0, (window.scrollY || 0) / maxScroll));
    if (r > maxRatio) maxRatio = r;
  }}

  setupObserver();
  setInterval(function() {{
    if (location.href !== lastUrl) {{
      lastUrl = location.href;
      dwellSec = 0;
      maxRatio = 0;
      currentImgIndex = 0;
      resumedDone = false;
      setupObserver();
      emitEvent('nav');
      return;
    }}
    if (!document.hidden) {{
      dwellSec += 2;
      if (totalImgs === 0) {{
        setupObserver();
        fallbackScrollRatio();
      }}
      if (dwellSec % 4 === 0) {{
        emitEvent('tick');
      }}
    }}
  }}, 2000);

  window.addEventListener('beforeunload', function() {{ emitEvent('unload'); }});
}})();"""


class MangaService:
    """Gestore locale offline-first + metadati pubblici + hook sync cloud per l'App Manga di SCENA."""

    def __init__(
        self,
        data_dir: Optional[Path] = None,
        http_session: Optional[requests.Session] = None,
    ) -> None:
        self._dir = Path(data_dir) if data_dir is not None else DATA_DIR
        self._store_path = self._dir / "manga_store.json"
        self._lock = threading.RLock()
        self._http = http_session or requests.Session()
        self._sync_listener: Optional[Callable[[], None]] = None
        self._store: Dict[str, Any] = self._load_store()

    def set_sync_listener(self, cb: Optional[Callable[[], None]]) -> None:
        self._sync_listener = cb

    def _notify_sync(self) -> None:
        cb = self._sync_listener
        if callable(cb):
            try:
                cb()
            except Exception:
                pass

    def _default_store(self) -> Dict[str, Any]:
        return {
            "schema_version": 1,
            "series": {},             # series_id -> {id, title, type, cover_url, mu_id, al_id, md_id, updated_at}
            "site_series": {},        # site_series_id -> {id, series_id, site_id, slug, url, title, updated_at}
            "library": {},            # series_id -> {series_id, status, tracked, updated_at, deleted_at}
            "progress": {},           # series_id -> {series_id, site_series_id, site_id, url, chapter_text, chapter_num, img_index, ratio, read_at, updated_at, deleted_at, chapter_positions}
            "chapter_bookmarks": {},  # bm_id -> {id, url, site_id, site_name, series_id, series_title, chapter_text, chapter_num, img_index, title, created_at, updated_at, deleted_at}
            "history": [],            # list[{url, site_id, site_name, series_id, series_title, chapter_text, chapter_num, img_index, ratio, visited_at}]
        }

    def _load_store(self) -> Dict[str, Any]:
        base = self._default_store()
        if self._store_path.is_file():
            try:
                raw = json.loads(self._store_path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    for k in ("series", "site_series", "library", "progress", "chapter_bookmarks"):
                        if isinstance(raw.get(k), dict):
                            base[k] = raw[k]
                    if isinstance(raw.get("history"), list):
                        base["history"] = raw["history"][:_HISTORY_MAX_ITEMS]
            except Exception:
                pass
        return base

    def _save_store_locked(self) -> None:
        self._dir.mkdir(parents=True, exist_ok=True)
        tmp = self._store_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(self._store, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self._store_path)

    def _ensure_site_and_canonical_series_locked(self, parsed: Dict[str, Any]) -> Tuple[Dict[str, Any], Dict[str, Any]]:
        site_id = parsed["site_id"]
        slug = parsed["series_slug"] or "unknown"
        ss_id = f"{site_id}:{slug}"
        now_iso = _utc_iso()

        ss = self._store["site_series"].get(ss_id)
        if not isinstance(ss, dict):
            # Controlla se esiste già una serie canonica con lo stesso titolo normalizzato
            norm_t = normalize_manga_title(parsed["series_title"])
            existing_sid = ""
            if norm_t:
                for sid, srec in self._store["series"].items():
                    if normalize_manga_title(srec.get("title") or "") == norm_t:
                        existing_sid = sid
                        break
            series_id = existing_sid or f"local:{hashlib.sha1((norm_t or ss_id).encode('utf-8')).hexdigest()[:14]}"
            if series_id not in self._store["series"]:
                self._store["series"][series_id] = {
                    "id": series_id,
                    "title": parsed["series_title"],
                    "type": "manga",
                    "cover_url": "",
                    "mu_id": None,
                    "al_id": None,
                    "md_id": None,
                    "updated_at": now_iso,
                }
            ss = {
                "id": ss_id,
                "series_id": series_id,
                "site_id": site_id,
                "slug": slug,
                "url": parsed["series_url"],
                "title": parsed["series_title"],
                "updated_at": now_iso,
            }
            self._store["site_series"][ss_id] = ss
        else:
            series_id = str(ss["series_id"])
            if series_id not in self._store["series"]:
                self._store["series"][series_id] = {
                    "id": series_id,
                    "title": ss.get("title") or parsed["series_title"],
                    "type": "manga",
                    "cover_url": "",
                    "mu_id": None,
                    "al_id": None,
                    "md_id": None,
                    "updated_at": now_iso,
                }
        return ss, self._store["series"][series_id]

    def get_overview(self) -> Dict[str, Any]:
        cfg = load_local_config()
        sites = load_manga_sites_registry(cfg)
        with self._lock:
            lib_items: List[Dict[str, Any]] = []
            for sid, lib in self._store["library"].items():
                if not isinstance(lib, dict) or lib.get("deleted_at"):
                    continue
                ser = self._store["series"].get(sid) or {"id": sid, "title": sid, "type": "manga", "cover_url": ""}
                prog = self._store["progress"].get(sid) or {}
                linked_sites = [
                    copy.deepcopy(ss)
                    for ss in self._store["site_series"].values()
                    if isinstance(ss, dict) and ss.get("series_id") == sid
                ]
                lib_items.append({
                    "series": copy.deepcopy(ser),
                    "library": copy.deepcopy(lib),
                    "progress": copy.deepcopy(prog) if not prog.get("deleted_at") else None,
                    "site_series": linked_sites,
                })
            lib_items.sort(
                key=lambda x: str((x.get("progress") or {}).get("updated_at") or x["library"].get("updated_at") or ""),
                reverse=True,
            )

            bookmarks = [
                copy.deepcopy(b)
                for b in self._store["chapter_bookmarks"].values()
                if isinstance(b, dict) and not b.get("deleted_at")
            ]
            bookmarks.sort(key=lambda x: str(x.get("updated_at") or ""), reverse=True)
            history = copy.deepcopy(self._store["history"][:_HISTORY_MAX_ITEMS])

        return {
            "ok": True,
            "sites": sites,
            "library": lib_items,
            "chapter_bookmarks": bookmarks,
            "history": history,
            "thresholds": {
                "read_scroll_ratio": float(cfg.get("manga_read_scroll_ratio", 0.85)),
                "read_dwell_sec": int(cfg.get("manga_read_dwell_sec", 25)),
                "history_delay_sec": int(cfg.get("manga_history_delay_sec", 8)),
                "auto_track_saved": bool(cfg.get("manga_auto_track_saved", True)),
                "adblock_enabled": bool(cfg.get("manga_adblock_enabled", True)),
            },
        }

    def get_resume_position(self, url: str) -> Dict[str, Any]:
        clean_url = str(url or "").strip()
        parsed = parse_manga_url(clean_url)
        with self._lock:
            # 1) Controlla posizione esatta nei chapter_positions del progress della serie
            ss_id = f"{parsed['site_id']}:{parsed['series_slug']}"
            ss = self._store["site_series"].get(ss_id)
            if isinstance(ss, dict):
                prog = self._store["progress"].get(str(ss.get("series_id") or ""))
                if isinstance(prog, dict):
                    ch_pos = prog.get("chapter_positions") if isinstance(prog.get("chapter_positions"), dict) else {}
                    if clean_url in ch_pos:
                        return {"ok": True, "img_index": int(ch_pos[clean_url] or 0), "source": "progress"}
                    if prog.get("url") == clean_url:
                        return {"ok": True, "img_index": int(prog.get("img_index") or 0), "source": "progress"}
            # 2) Controlla segnalibri capitoli
            for b in self._store["chapter_bookmarks"].values():
                if isinstance(b, dict) and not b.get("deleted_at") and b.get("url") == clean_url:
                    return {"ok": True, "img_index": int(b.get("img_index") or 0), "source": "bookmark"}
            # 3) Controlla cronologia
            for h in self._store["history"]:
                if isinstance(h, dict) and h.get("url") == clean_url:
                    return {"ok": True, "img_index": int(h.get("img_index") or 0), "source": "history"}
        return {"ok": True, "img_index": 0, "source": "none"}

    def record_reader_event(
        self,
        *,
        url: str,
        title: str = "",
        img_index: int = 0,
        total_imgs: int = 0,
        ratio: float = 0.0,
        dwell_sec: int = 0,
        chapter_text_override: str = "",
    ) -> Dict[str, Any]:
        """Elabora un evento dal content script del browser Manga applicando le soglie configurate."""
        cfg = load_local_config()
        sites = load_manga_sites_registry(cfg)
        parsed = parse_manga_url(url, sites=sites, page_title=title)
        if chapter_text_override:
            ct, cn = parse_chapter_number(chapter_text_override)
            if ct:
                parsed["chapter_text"] = ct
                parsed["chapter_num"] = cn
                parsed["is_chapter"] = True

        min_ratio = float(cfg.get("manga_read_scroll_ratio", 0.85))
        min_dwell = int(cfg.get("manga_read_dwell_sec", 25))
        hist_delay = int(cfg.get("manga_history_delay_sec", 8))
        auto_track = bool(cfg.get("manga_auto_track_saved", True))

        clean_ratio = max(0.0, min(1.0, float(ratio or 0.0)))
        clean_dwell = max(0, int(dwell_sec or 0))
        clean_img_idx = max(0, int(img_index or 0))
        now_iso = _utc_iso()

        history_recorded = False
        chapter_marked_read = False
        highest_updated = False
        sync_needed = False

        with self._lock:
            ss, ser = self._ensure_site_and_canonical_series_locked(parsed)
            sid = str(ser["id"])

            # 1) Registra in cronologia dopo `manga_history_delay_sec`
            if clean_dwell >= hist_delay:
                entry = {
                    "url": parsed["url"],
                    "site_id": parsed["site_id"],
                    "site_name": parsed["site_name"],
                    "series_id": sid,
                    "series_title": ser["title"],
                    "chapter_text": parsed["chapter_text"],
                    "chapter_num": parsed["chapter_num"],
                    "img_index": clean_img_idx,
                    "total_imgs": max(0, int(total_imgs or 0)),
                    "ratio": round(clean_ratio, 4),
                    "visited_at": now_iso,
                }
                self._store["history"] = [h for h in self._store["history"] if h.get("url") != parsed["url"]]
                self._store["history"].insert(0, entry)
                self._store["history"] = self._store["history"][:_HISTORY_MAX_ITEMS]
                history_recorded = True

            # 2) Salva comunque img_index per la ripresa capitolo se è una pagina capitolo
            if parsed["is_chapter"]:
                existing_prog = self._store["progress"].get(sid)
                if isinstance(existing_prog, dict):
                    ch_pos = existing_prog.setdefault("chapter_positions", {})
                    ch_pos[parsed["url"]] = clean_img_idx

            # 3) Regola capitolo LETTO: ratio >= 0.85 E dwell_sec >= 25s
            if parsed["is_chapter"] and clean_ratio >= min_ratio and clean_dwell >= min_dwell:
                chapter_marked_read = True
                lib = self._store["library"].get(sid)
                is_tracked = bool(isinstance(lib, dict) and not lib.get("deleted_at") and lib.get("tracked", True))
                if is_tracked and auto_track:
                    prev = self._store["progress"].get(sid) if isinstance(self._store["progress"].get(sid), dict) else None
                    prev_num = float(prev.get("chapter_num", -9999.0)) if prev else -9999.0
                    new_num = float(parsed["chapter_num"])
                    ch_positions = dict((prev or {}).get("chapter_positions") or {})
                    ch_positions[parsed["url"]] = clean_img_idx

                    # Conserva SEMPRE max(chapter_num) così aprire un capitolo vecchio non fa regredire il progresso!
                    if prev is None or new_num >= prev_num:
                        self._store["progress"][sid] = {
                            "series_id": sid,
                            "site_series_id": ss["id"],
                            "site_id": parsed["site_id"],
                            "url": parsed["url"],
                            "chapter_text": parsed["chapter_text"],
                            "chapter_num": new_num,
                            "img_index": clean_img_idx,
                            "ratio": round(clean_ratio, 4),
                            "read_at": now_iso,
                            "updated_at": now_iso,
                            "deleted_at": None,
                            "chapter_positions": ch_positions,
                        }
                        highest_updated = True
                        sync_needed = True
                    else:
                        prev["chapter_positions"] = ch_positions
                        prev["updated_at"] = now_iso

            if history_recorded or parsed["is_chapter"] or highest_updated:
                self._save_store_locked()

        if sync_needed:
            self._notify_sync()

        return {
            "ok": True,
            "parsed": parsed,
            "series_id": sid,
            "site_series_id": ss["id"],
            "history_recorded": history_recorded,
            "chapter_marked_read": chapter_marked_read,
            "highest_updated": highest_updated,
        }

    def track_series(
        self,
        *,
        url: str = "",
        series_id: str = "",
        title: str = "",
        status: str = "reading",
        tracked: bool = True,
    ) -> Dict[str, Any]:
        """Salva/aggiorna o rimuove (tombstone) una serie nella libreria Manga tracked."""
        now_iso = _utc_iso()
        with self._lock:
            if series_id and series_id in self._store["series"]:
                sid = series_id
            elif url:
                parsed = parse_manga_url(url, page_title=title)
                if title.strip():
                    parsed["series_title"] = title.strip()
                _ss, ser = self._ensure_site_and_canonical_series_locked(parsed)
                sid = str(ser["id"])
            else:
                raise ValueError("Specifica url o series_id")

            if tracked:
                self._store["library"][sid] = {
                    "series_id": sid,
                    "status": str(status or "reading"),
                    "tracked": True,
                    "updated_at": now_iso,
                    "deleted_at": None,
                }
            else:
                existing = self._store["library"].get(sid) or {"series_id": sid, "status": "reading"}
                existing["tracked"] = False
                existing["updated_at"] = now_iso
                existing["deleted_at"] = now_iso
                self._store["library"][sid] = existing
            self._save_store_locked()

        self._notify_sync()
        return {"ok": True, "series_id": sid, "tracked": tracked}

    def save_chapter_bookmark(
        self,
        *,
        url: str,
        title: str = "",
        chapter_text: str = "",
        img_index: int = 0,
    ) -> Dict[str, Any]:
        """Salva un capitolo di qualsiasi sito nei segnalibri globali Manga di SCENA."""
        clean_url = str(url or "").strip()
        if not clean_url:
            raise ValueError("URL capitolo obbligatorio")
        parsed = parse_manga_url(clean_url, page_title=title)
        if chapter_text:
            ct, cn = parse_chapter_number(chapter_text)
            if ct:
                parsed["chapter_text"] = ct
                parsed["chapter_num"] = cn
        now_iso = _utc_iso()
        bm_id = hashlib.sha1(clean_url.encode("utf-8")).hexdigest()[:16]

        with self._lock:
            _ss, ser = self._ensure_site_and_canonical_series_locked(parsed)
            rec = {
                "id": bm_id,
                "url": clean_url,
                "site_id": parsed["site_id"],
                "site_name": parsed["site_name"],
                "series_id": ser["id"],
                "series_title": title.strip() or ser["title"],
                "chapter_text": parsed["chapter_text"] or "Capitolo",
                "chapter_num": parsed["chapter_num"],
                "img_index": max(0, int(img_index or 0)),
                "title": title.strip() or f"{ser['title']} · Cap. {parsed['chapter_text'] or '?'}",
                "created_at": now_iso,
                "updated_at": now_iso,
                "deleted_at": None,
            }
            self._store["chapter_bookmarks"][bm_id] = rec
            self._save_store_locked()
        return {"ok": True, "bookmark": rec}

    def remove_chapter_bookmark(self, bm_id: str) -> Dict[str, Any]:
        now_iso = _utc_iso()
        with self._lock:
            rec = self._store["chapter_bookmarks"].get(bm_id)
            if isinstance(rec, dict):
                rec["deleted_at"] = now_iso
                rec["updated_at"] = now_iso
                self._save_store_locked()
                return {"ok": True, "removed": True, "id": bm_id}
        return {"ok": True, "removed": False, "id": bm_id}

    def search_canonical_metadata(self, query: str) -> Dict[str, Any]:
        """Cerca una serie canonica tramite API pubbliche (AniList, MangaUpdates, MangaDex) senza scraping."""
        q = normalize_manga_title(query) or str(query or "").strip()
        if not q:
            return {"ok": True, "results": []}
        cfg = load_local_config()
        providers = cfg.get("manga_metadata_providers") or ["anilist", "mangaupdates", "mangadex"]
        results: List[Dict[str, Any]] = []
        seen_titles: set[str] = set()

        for prov in providers:
            p = str(prov or "").strip().lower()
            try:
                if p == "mangaupdates":
                    resp = self._http.post(
                        "https://api.mangaupdates.com/v1/series/search",
                        json={"search": q, "perpage": 5},
                        timeout=8.0,
                    )
                    if resp.status_code == 200:
                        for row in (resp.json().get("results") or [])[:5]:
                            rec = row.get("record") if isinstance(row, dict) else None
                            if not isinstance(rec, dict):
                                continue
                            t = str(rec.get("title") or "").strip()
                            nt = normalize_manga_title(t)
                            if not t or nt in seen_titles:
                                continue
                            seen_titles.add(nt)
                            img = ((rec.get("image") or {}).get("url") or {}).get("original") or ""
                            results.append({
                                "provider": "mangaupdates",
                                "canonical_id": f"mu:{rec.get('series_id')}",
                                "mu_id": str(rec.get("series_id") or ""),
                                "al_id": None,
                                "md_id": None,
                                "title": t,
                                "type": str(rec.get("type") or "manga").lower(),
                                "cover_url": str(img),
                                "latest_chapter": rec.get("latest_chapter"),
                            })
                elif p == "anilist":
                    gql = """query ($s: String) {
                      Page(perPage: 5) {
                        media(search: $s, type: MANGA) {
                          id
                          title { romaji english }
                          coverImage { large }
                          format
                          chapters
                        }
                      }
                    }"""
                    resp = self._http.post(
                        "https://graphql.anilist.co",
                        json={"query": gql, "variables": {"s": q}},
                        timeout=8.0,
                    )
                    if resp.status_code == 200:
                        media = (((resp.json().get("data") or {}).get("Page") or {}).get("media")) or []
                        for m in media[:5]:
                            if not isinstance(m, dict):
                                continue
                            t_obj = m.get("title") or {}
                            t = str(t_obj.get("english") or t_obj.get("romaji") or "").strip()
                            nt = normalize_manga_title(t)
                            if not t or nt in seen_titles:
                                continue
                            seen_titles.add(nt)
                            results.append({
                                "provider": "anilist",
                                "canonical_id": f"al:{m.get('id')}",
                                "mu_id": None,
                                "al_id": str(m.get("id") or ""),
                                "md_id": None,
                                "title": t,
                                "type": str(m.get("format") or "manga").lower(),
                                "cover_url": str((m.get("coverImage") or {}).get("large") or ""),
                                "latest_chapter": m.get("chapters"),
                            })
                elif p == "mangadex":
                    resp = self._http.get(
                        "https://api.mangadex.org/manga",
                        params={"title": q, "limit": 5},
                        timeout=8.0,
                    )
                    if resp.status_code == 200:
                        for item in (resp.json().get("data") or [])[:5]:
                            if not isinstance(item, dict):
                                continue
                            attrs = item.get("attributes") or {}
                            t_map = attrs.get("title") or {}
                            t = str(t_map.get("en") or next(iter(t_map.values()), "")).strip()
                            nt = normalize_manga_title(t)
                            if not t or nt in seen_titles:
                                continue
                            seen_titles.add(nt)
                            results.append({
                                "provider": "mangadex",
                                "canonical_id": f"md:{item.get('id')}",
                                "mu_id": None,
                                "al_id": None,
                                "md_id": str(item.get("id") or ""),
                                "title": t,
                                "type": "manga",
                                "cover_url": "",
                                "latest_chapter": attrs.get("lastChapter"),
                            })
            except Exception:
                continue

        return {"ok": True, "query": q, "results": results[:10]}

    def link_site_series_to_canonical(self, site_series_id: str, canonical: Dict[str, Any]) -> Dict[str, Any]:
        """Collega una site_series a una serie canonica (AniList/MangaUpdates/MangaDex) unificando il progresso con max(chapter_num)."""
        cid = str(canonical.get("canonical_id") or "").strip()
        if not cid:
            raise ValueError("canonical_id obbligatorio")
        now_iso = _utc_iso()

        with self._lock:
            ss = self._store["site_series"].get(site_series_id)
            if not isinstance(ss, dict):
                raise ValueError(f"site_series non trovata: {site_series_id}")
            old_sid = str(ss.get("series_id") or "")

            # Crea o aggiorna la serie canonica
            ser = self._store["series"].get(cid) or {"id": cid}
            ser.update({
                "id": cid,
                "title": str(canonical.get("title") or ser.get("title") or ss.get("title") or cid),
                "type": str(canonical.get("type") or ser.get("type") or "manga"),
                "cover_url": str(canonical.get("cover_url") or ser.get("cover_url") or ""),
                "mu_id": canonical.get("mu_id") or ser.get("mu_id"),
                "al_id": canonical.get("al_id") or ser.get("al_id"),
                "md_id": canonical.get("md_id") or ser.get("md_id"),
                "updated_at": now_iso,
            })
            self._store["series"][cid] = ser
            ss["series_id"] = cid
            ss["updated_at"] = now_iso

            # Migra/unifica library e progress da old_sid -> cid preservando max(chapter_num)
            if old_sid and old_sid != cid:
                old_lib = self._store["library"].pop(old_sid, None)
                if isinstance(old_lib, dict) and not old_lib.get("deleted_at") and cid not in self._store["library"]:
                    self._store["library"][cid] = {**old_lib, "series_id": cid, "updated_at": now_iso}

                old_prog = self._store["progress"].pop(old_sid, None)
                cur_prog = self._store["progress"].get(cid)
                if isinstance(old_prog, dict):
                    merged_pos = {
                        **((cur_prog or {}).get("chapter_positions") or {}),
                        **(old_prog.get("chapter_positions") or {}),
                    }
                    if not isinstance(cur_prog, dict) or float(old_prog.get("chapter_num", -9999.0)) > float(cur_prog.get("chapter_num", -9999.0)):
                        self._store["progress"][cid] = {
                            **old_prog,
                            "series_id": cid,
                            "chapter_positions": merged_pos,
                            "updated_at": now_iso,
                        }
                    else:
                        cur_prog["chapter_positions"] = merged_pos
                        cur_prog["updated_at"] = now_iso

                # Aggiorna eventuali segnalibri e cronologia
                for bm in self._store["chapter_bookmarks"].values():
                    if isinstance(bm, dict) and bm.get("series_id") == old_sid:
                        bm["series_id"] = cid
                        bm["series_title"] = ser["title"]
                for h in self._store["history"]:
                    if isinstance(h, dict) and h.get("series_id") == old_sid:
                        h["series_id"] = cid
                        h["series_title"] = ser["title"]

            self._save_store_locked()

        self._notify_sync()
        return {"ok": True, "series": ser, "site_series": ss}

    # --- Helpers per Cloud Sync Supabase (AccountSyncManager) ---
    def export_sync_payload(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "series": copy.deepcopy(list(self._store["series"].values())),
                "site_series": copy.deepcopy(list(self._store["site_series"].values())),
                "library": copy.deepcopy(list(self._store["library"].values())),
                "progress": copy.deepcopy(list(self._store["progress"].values())),
            }

    def merge_remote_sync(
        self,
        *,
        remote_series: List[Dict[str, Any]],
        remote_site_series: List[Dict[str, Any]],
        remote_library: List[Dict[str, Any]],
        remote_progress: List[Dict[str, Any]],
    ) -> bool:
        """Applica le righe remote (LWW per metadati/library, max(chapter_num) per progress, rispetto tombstone deleted_at)."""
        changed = False
        with self._lock:
            for rs in remote_series:
                if not isinstance(rs, dict) or not rs.get("id"):
                    continue
                sid = str(rs["id"])
                loc = self._store["series"].get(sid)
                if not loc or str(rs.get("updated_at") or "") > str(loc.get("updated_at") or ""):
                    self._store["series"][sid] = copy.deepcopy(rs)
                    changed = True

            for rss in remote_site_series:
                if not isinstance(rss, dict) or not rss.get("id"):
                    continue
                ssid = str(rss["id"])
                loc = self._store["site_series"].get(ssid)
                if not loc or str(rss.get("updated_at") or "") > str(loc.get("updated_at") or ""):
                    self._store["site_series"][ssid] = copy.deepcopy(rss)
                    changed = True

            for rl in remote_library:
                if not isinstance(rl, dict) or not rl.get("series_id"):
                    continue
                sid = str(rl["series_id"])
                loc = self._store["library"].get(sid)
                if not loc or str(rl.get("updated_at") or "") >= str(loc.get("updated_at") or ""):
                    self._store["library"][sid] = {
                        "series_id": sid,
                        "status": str(rl.get("status") or "reading"),
                        "tracked": not bool(rl.get("deleted_at")),
                        "updated_at": str(rl.get("updated_at") or _utc_iso()),
                        "deleted_at": rl.get("deleted_at"),
                    }
                    changed = True

            for rp in remote_progress:
                if not isinstance(rp, dict) or not rp.get("series_id"):
                    continue
                sid = str(rp["series_id"])
                loc = self._store["progress"].get(sid)
                if rp.get("deleted_at"):
                    if loc and str(rp.get("updated_at") or "") >= str(loc.get("updated_at") or ""):
                        loc["deleted_at"] = rp["deleted_at"]
                        loc["updated_at"] = str(rp.get("updated_at") or _utc_iso())
                        changed = True
                    continue
                r_num = float(rp.get("chapter_num", -9999.0))
                l_num = float((loc or {}).get("chapter_num", -9999.0))
                if not loc or r_num > l_num or (r_num == l_num and str(rp.get("updated_at") or "") > str(loc.get("updated_at") or "")):
                    merged_pos = dict((loc or {}).get("chapter_positions") or {})
                    self._store["progress"][sid] = {
                        "series_id": sid,
                        "site_series_id": str(rp.get("site_series_id") or ""),
                        "site_id": str(rp.get("site_series_id") or "").split(":")[0],
                        "url": str((loc or {}).get("url") or ""),
                        "chapter_text": str(rp.get("chapter_text") or ""),
                        "chapter_num": r_num,
                        "img_index": int(rp.get("img_index") or 0),
                        "ratio": float(rp.get("ratio") or 0.0),
                        "read_at": str(rp.get("read_at") or _utc_iso()),
                        "updated_at": str(rp.get("updated_at") or _utc_iso()),
                        "deleted_at": None,
                        "chapter_positions": merged_pos,
                    }
                    changed = True

            if changed:
                self._save_store_locked()
        return changed
