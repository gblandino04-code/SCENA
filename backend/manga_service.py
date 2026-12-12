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
        "domain": "comix.li",
        "name": "Comix",
        "base_url": "https://comix.li",
        "hosts": ["comix.li", "www.comix.li", "comix.to", "www.comix.to"],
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
        "series_url_regex": r"/(?:series|comics?)/([^/?#]+)",
        "chapter_url_regex": r"/(?:series|comics?)/([^/?#]+)/chapter/(\d+(?:[.-]\d+)?|extra|special|prologue)",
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
        "chapter_url_regex": r"/(?:manga|series|comic)/([^/?#]+)/(?:(?:chapter|capitolo|cap|ch)[-_.]?)?(\d+(?:[.-]\d+)?|extra|special|prologue)(?:/|$)",
        "reader_img_selectors": [".reading-content img", ".chapter-content img", "main img", "img"],
        "ad_block_domains": [
            "doubleclick.net", "googlesyndication.com", "popads.net", "popcash.net",
            "exoclick.com", "adsterra.com", "propellerads.com",
        ],
    },
]

_GENERIC_SERIES_RE = re.compile(r"/(?:manga|series|title|comic|webtoon|read)/([^/?#]+)", re.I)
_GENERIC_CHAPTER_RE = re.compile(
    r"(?<![a-z])(?:chapter|capitolo|chap|cap|ch|ep|episode)[-_./ ]*(\d+(?:[.-]\d+)?|extra|special|prologue|oneshot)",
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


def normalize_manga_url(url: str) -> str:
    """URL confrontabile: senza slash finale né ancora (restano le rotte hash '#/' e '#!')."""
    raw = str(url or "").strip()
    if not raw:
        return ""
    try:
        p = urllib.parse.urlsplit(raw)
    except ValueError:
        return raw
    frag = p.fragment if p.fragment.startswith(("/", "!")) else ""
    return urllib.parse.urlunsplit((p.scheme.lower(), p.netloc.lower(), p.path.rstrip("/"), p.query, frag))


def _same_url(a: Any, b: Any) -> bool:
    return bool(a) and normalize_manga_url(str(a)) == normalize_manga_url(str(b))


def normalize_manga_title(title: str) -> str:
    """Normalizza il titolo (minuscolo, senza punteggiatura né suffissi capitolo) per il matching canonico."""
    s = str(title or "").strip()
    s = re.sub(r"\s*[-–—|•:]\s*(?:chapter|chap|ch\.?|capitolo|cap\.?|episode|ep\.?)\s*[-–—:#.]?\s*\d.*$", "", s, flags=re.I)
    s = re.sub(r"\s*[-–—|•]\s*(?:comix(?:\.(?:to|li))?|asura\s*scans?|asura\s*comic|mangaunion)\b.*$", "", s, flags=re.I)
    # Titoli di pagina tipo "Nano Machine Chapter 342 Read Online" (senza separatore)
    s = re.sub(r"\s+(?:chapter|chap|ch\.?|capitolo|cap\.?|episode|ep\.?)\s*\d[\d.]*\b.*$", "", s, flags=re.I)
    s = re.sub(r"\s+read\s+online\s*$", "", s, flags=re.I)
    s = re.sub(r"[^\w\s]", " ", s, flags=re.UNICODE)
    s = re.sub(r"\s+", " ", s).strip().lower()
    return s


def series_base_slug(slug: str) -> str:
    """Slug stabile di una serie: senza hash finali (AsuraScans) e senza suffissi capitolo finiti nello slug."""
    s = urllib.parse.unquote(str(slug or "")).strip().lower()
    s = re.sub(r"-read-online$", "", s)
    s = re.sub(r"-(?:chapter|chap|ch|capitolo|cap|episode|ep)-\d[\d-]*$", "", s)
    s = re.sub(r"-(?=[a-f]*\d)[0-9a-f]{6,10}$", "", s)
    return s


def slug_to_title(slug: str) -> str:
    s = urllib.parse.unquote(str(slug or "")).strip()
    # Rimuove prefissi ID casuali tipo "e1wlg-" di Comix.to (4-7 caratteri alfanumerici con almeno una cifra)
    s = re.sub(r"^(?=[a-z0-9]*\d)[a-z0-9]{4,7}-(?=[a-z])", "", s, flags=re.I)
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
    clean_url = normalize_manga_url(url)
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

    # Siti generici/custom: lo slug è il segmento che precede il capitolo (/<slug>/chapter-X o /<slug>-chapter-X)
    prefix_path = ""
    if not series_slug:
        m_fb = re.search(
            r"^(.*/([^/]+?))(?:/|[-_])(?:chapter|capitolo|chap|cap|ch|episode|ep)[-_./]?\d[^/]*/?$", path, flags=re.I
        )
        if m_fb and m_fb.group(2).lower() not in ("manga", "series", "title", "comic", "comics", "read", "webtoon"):
            series_slug = m_fb.group(2)
            prefix_path = m_fb.group(1)

    if not series_slug and page_title:
        norm = normalize_manga_title(page_title)
        if norm:
            series_slug = re.sub(r"\s+", "-", norm)[:80]

    series_title = slug_to_title(series_slug) if series_slug else (normalize_manga_title(page_title).title() or "Manga")
    base_origin = f"{parsed.scheme}://{parsed.netloc}" if parsed.scheme and parsed.netloc else ""
    asura_seg = "comics" if re.match(r"^/comics?/", path, flags=re.I) else "series"
    series_url = f"{base_origin}/{asura_seg}/{series_slug}" if (base_origin and series_slug and site_id == "asurascans") else (
        f"{base_origin}/title/{series_slug}" if (base_origin and series_slug and site_id == "comix") else (
            f"{base_origin}/manga/{series_slug}" if (base_origin and series_slug) else clean_url
        )
    )

    if prefix_path and base_origin:
        series_url = base_origin + prefix_path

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
    resume_scroll_ratio: float = 0.0,
    resume_page_num: int = 0,
    resume_reading_mode: str = "",
    allowed_hosts: Optional[List[str]] = None,
    img_selectors: Optional[List[str]] = None,
) -> str:
    """Script JS iniettato nel reader browser:
    - Supporta scroll verticale, pagina singola e fallback scroll_ratio.
    - Estrae automaticamente la copertina (og:image / twitter:image / img cover) e la invia al backend.
    - Invia 'open' subito e dopo 1s cosi l'ultimo capitolo aperto si aggiorna subito.
    - Su AsuraScans 404 ('Lost in the Void') reindirizza automaticamente alla ricerca della serie."""
    hosts_json = json.dumps([str(h).lower() for h in (allowed_hosts or [])])
    sels_json = json.dumps(img_selectors or ["main img", ".reading-content img", ".chapter-images img", "img"])
    resume_idx = max(0, int(resume_img_index or 0))
    resume_ratio = max(0.0, min(1.0, float(resume_scroll_ratio or 0.0)))
    resume_page = max(0, int(resume_page_num or 0))
    resume_mode_json = json.dumps(str(resume_reading_mode or "").strip().lower())

    return rf"""(function() {{
  if (window.__scenaMangaTrackerLoaded) return;
  window.__scenaMangaTrackerLoaded = true;
  var ALLOWED_HOSTS = {hosts_json};
  var IMG_SELECTORS = {sels_json};
  var RESUME_IMG_INDEX = {resume_idx};
  var RESUME_SCROLL_RATIO = {resume_ratio};
  var RESUME_PAGE_NUM = {resume_page};
  var RESUME_MODE_HINT = {resume_mode_json};
  var curHost = String(location.hostname || '').toLowerCase();
  if (ALLOWED_HOSTS.length > 0 && !ALLOWED_HOSTS.some(function(h) {{ return curHost === h || curHost.endsWith('.' + h); }})) {{
    return;
  }}

  // Auto-recovery AsuraScans 404 ("Lost in the Void" da hash slug ruotato)
  try {{
    if (/asuracomic\.net|asurascans\.com/i.test(curHost)) {{
      var bodyTxt = String((document.body && document.body.innerText) || '');
      if (/lost in the void|vanished into another dimension/i.test(bodyTxt) && !sessionStorage.getItem('__scena_asura_404_' + location.pathname)) {{
        var mSlug = location.pathname.match(/\/series\/([^\/?#]+)/i);
        if (mSlug && mSlug[1]) {{
          sessionStorage.setItem('__scena_asura_404_' + location.pathname, '1');
          var cleanQ = decodeURIComponent(mSlug[1]).replace(/-[0-9a-f]{{6,10}}$/i, '').replace(/[-_]+/g, ' ').trim();
          if (cleanQ) {{
            location.replace('https://asuracomic.net/series?name=' + encodeURIComponent(cleanQ));
            return;
          }}
        }}
      }}
    }}
  }} catch (e) {{}}

  var lastUrl = location.href;
  var lastEmitted = null;
  var dwellSec = 0;
  var maxRatio = 0;
  var currentRatio = 0;
  var currentImgIndex = 0;
  var totalImgs = 0;
  var currentPageNum = 1;
  var totalPages = 0;
  var readingMode = RESUME_MODE_HINT || 'vertical';
  var resumedDone = false;
  var resumeAttempts = 0;
  var observer = null;
  var lastSingleSrc = '';
  var seenSingleSrcs = [];

  function extractCoverUrl() {{
    try {{
      var og = document.querySelector('meta[property="og:image"], meta[name="twitter:image"], meta[property="og:image:url"]');
      if (og && og.content && /^https?:\/\//i.test(og.content)) return og.content.trim();
      var cov = document.querySelector('img[alt*="poster" i], img[alt*="cover" i], .summary_image img, .thumb img, .series-thumb img');
      if (cov) {{
        var u = cov.currentSrc || cov.src || cov.getAttribute('data-src') || '';
        if (/^https?:\/\//i.test(u)) return u.trim();
      }}
    }} catch (e) {{}}
    return '';
  }}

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

  function findPageSelect() {{
    try {{
      var sels = Array.prototype.slice.call(document.querySelectorAll('select'));
      for (var i = 0; i < sels.length; i++) {{
        var sel = sels[i];
        if (!sel.options || sel.options.length < 3) continue;
        var meta = (String(sel.id || '') + ' ' + String(sel.name || '') + ' ' + String(sel.className || '')).toLowerCase();
        var firstTxt = String(sel.options[0].textContent || '').trim().toLowerCase();
        var secondTxt = String(sel.options[1].textContent || '').trim().toLowerCase();
        var looksNumeric = /^(?:pag(?:e|ina)?\.?\s*)?1\b/.test(firstTxt) && /^(?:pag(?:e|ina)?\.?\s*)?2\b/.test(secondTxt);
        if (/page|pag|img|slide/.test(meta) || looksNumeric) return sel;
      }}
    }} catch (e) {{}}
    return null;
  }}

  function detectPageIndicator() {{
    var sel = findPageSelect();
    if (sel && sel.options && sel.options.length > 1) {{
      var idx = Math.max(0, sel.selectedIndex || 0);
      return {{ page: idx + 1, total: sel.options.length, selectEl: sel }};
    }}
    try {{
      var mUrl = location.href.match(/[?&#](?:page|p|pag)=(\d+)/i) || location.hash.match(/#(?:page[-_]?|p)(\d+)/i);
      if (mUrl && mUrl[1]) {{
        var pNum = parseInt(mUrl[1], 10);
        if (pNum >= 1) return {{ page: pNum, total: totalPages || 0, selectEl: null }};
      }}
    }} catch (e) {{}}
    try {{
      var nodes = document.querySelectorAll('[class*="page" i], [id*="page" i], [class*="counter" i], .reader-controls, header, footer');
      for (var i = 0; i < Math.min(nodes.length, 40); i++) {{
        var txt = String(nodes[i].textContent || '').trim();
        if (txt.length > 32) continue;
        var m = txt.match(/(?:pag(?:e|ina)?\.?\s*)?(\d{{1,3}})\s*(?:\/|di|of)\s*(\d{{1,3}})/i);
        if (m) {{
          var p = parseInt(m[1], 10);
          var tot = parseInt(m[2], 10);
          if (tot >= 2 && p >= 1 && p <= tot) return {{ page: p, total: tot, selectEl: null }};
        }}
      }}
    }} catch (e) {{}}
    return null;
  }}

  function computeScrollRatio() {{
    var doc = document.documentElement;
    var maxScroll = Math.max(0, (doc.scrollHeight || 0) - window.innerHeight);
    if (maxScroll <= 10) return 0;
    return Math.min(1, Math.max(0, (window.scrollY || 0) / maxScroll));
  }}

  function updateReadingState() {{
    var imgs = collectReaderImages();
    totalImgs = imgs.length;
    var pageInd = detectPageIndicator();

    if (imgs.length <= 2 && (pageInd || seenSingleSrcs.length > 1)) {{
      readingMode = 'paged';
      if (imgs.length >= 1) {{
        var curSrc = String(imgs[0].currentSrc || imgs[0].src || '');
        if (curSrc && curSrc !== lastSingleSrc) {{
          lastSingleSrc = curSrc;
          if (seenSingleSrcs.indexOf(curSrc) < 0) seenSingleSrcs.push(curSrc);
        }}
      }}
      if (pageInd) {{
        currentPageNum = pageInd.page;
        totalPages = Math.max(totalPages, pageInd.total || 0);
        currentImgIndex = Math.max(0, currentPageNum - 1);
        if (totalPages > 0) currentRatio = Math.min(1, currentPageNum / totalPages);
      }} else {{
        currentPageNum = Math.max(1, seenSingleSrcs.length);
        currentImgIndex = Math.max(0, currentPageNum - 1);
      }}
      if (currentRatio > maxRatio) maxRatio = currentRatio;
      return {{ imgs: imgs, pageInd: pageInd }};
    }}

    if (imgs.length >= 3) {{
      readingMode = 'vertical';
      totalPages = imgs.length;
      var bestIdx = currentImgIndex;
      var viewMid = window.innerHeight * 0.35;
      for (var i = 0; i < imgs.length; i++) {{
        var rect = imgs[i].getBoundingClientRect();
        if (rect.top <= viewMid && rect.bottom >= 0) bestIdx = i;
      }}
      currentImgIndex = Math.max(0, Math.min(imgs.length - 1, bestIdx));
      currentPageNum = currentImgIndex + 1;
      var imgRatio = (currentImgIndex + 1) / Math.max(1, imgs.length);
      var scRatio = computeScrollRatio();
      currentRatio = Math.max(imgRatio, scRatio);
      if (currentRatio > maxRatio) maxRatio = Math.min(1, currentRatio);
      return {{ imgs: imgs, pageInd: pageInd }};
    }}

    readingMode = 'scroll_fallback';
    currentRatio = computeScrollRatio();
    if (currentRatio > maxRatio) maxRatio = currentRatio;
    return {{ imgs: imgs, pageInd: pageInd }};
  }}

  function applyResumeIfNeeded(imgs, pageInd) {{
    if (resumedDone) return;
    var hasTarget = (RESUME_IMG_INDEX > 0 || RESUME_PAGE_NUM > 1 || RESUME_SCROLL_RATIO > 0.02);
    if (!hasTarget) {{
      resumedDone = true;
      return;
    }}
    resumeAttempts += 1;

    if (pageInd && pageInd.selectEl && (RESUME_PAGE_NUM > 1 || RESUME_IMG_INDEX > 0)) {{
      var targetIdx = RESUME_PAGE_NUM > 1 ? (RESUME_PAGE_NUM - 1) : RESUME_IMG_INDEX;
      if (targetIdx >= 0 && targetIdx < pageInd.selectEl.options.length) {{
        if (pageInd.selectEl.selectedIndex !== targetIdx) {{
          pageInd.selectEl.selectedIndex = targetIdx;
          pageInd.selectEl.dispatchEvent(new Event('change', {{ bubbles: true }}));
        }}
        resumedDone = true;
        return;
      }}
    }}

    if (readingMode === 'paged' && RESUME_PAGE_NUM > 1 && currentPageNum < RESUME_PAGE_NUM) {{
      var nextBtn = document.querySelector('a[rel="next"], button[aria-label*="next" i], .next_page, .btn-next, [class*="next-page" i]');
      if (nextBtn && resumeAttempts <= 12) {{
        try {{ nextBtn.click(); }} catch (e) {{}}
        if (currentPageNum >= RESUME_PAGE_NUM) resumedDone = true;
        return;
      }}
    }}

    if (imgs && imgs.length >= 3 && RESUME_IMG_INDEX > 0 && RESUME_IMG_INDEX < imgs.length) {{
      resumedDone = true;
      var targetImg = imgs[RESUME_IMG_INDEX];
      setTimeout(function() {{
        try {{ targetImg.scrollIntoView({{ behavior: 'auto', block: 'start' }}); }} catch (e) {{}}
      }}, 250);
      return;
    }}

    if (RESUME_SCROLL_RATIO > 0.02 && (resumeAttempts >= 4 || (imgs && imgs.length === 0))) {{
      var doc = document.documentElement;
      var maxScroll = Math.max(0, (doc.scrollHeight || 0) - window.innerHeight);
      if (maxScroll > 100) {{
        resumedDone = true;
        try {{ window.scrollTo(0, Math.round(maxScroll * RESUME_SCROLL_RATIO)); }} catch (e) {{}}
      }}
    }}
    if (resumeAttempts >= 12) resumedDone = true;
  }}

  function emitEvent(reason, overrideUrl, bare) {{
    // bare: DOM non ancora aggiornato/ripreso, invia solo l'indirizzo senza posizione
    if (!bare) updateReadingState();
    var scRatio = bare ? 0 : computeScrollRatio();
    var payload = {{
      url: overrideUrl || location.href,
      title: document.title || '',
      cover_url: bare ? '' : extractCoverUrl(),
      img_index: currentImgIndex,
      total_imgs: totalImgs,
      page_num: currentPageNum,
      total_pages: totalPages,
      reading_mode: readingMode,
      scroll_ratio: Number(scRatio.toFixed(4)),
      ratio: Number(Math.max(maxRatio, currentRatio).toFixed(4)),
      dwell_sec: dwellSec,
      reason: reason || 'tick'
    }};
    if (!overrideUrl) lastEmitted = payload;
    sendPayload(payload);
    return payload;
  }}

  function sendPayload(payload) {{
    try {{
      if (window.__scenaMangaBridge && typeof window.__scenaMangaBridge.reportProgress === 'function') {{
        window.__scenaMangaBridge.reportProgress(JSON.stringify(payload));
      }} else if (window.ScenaMangaAndroid && typeof window.ScenaMangaAndroid.reportProgress === 'function') {{
        window.ScenaMangaAndroid.reportProgress(JSON.stringify(payload));
      }}
    }} catch (e) {{}}
  }}

  window.__scenaMangaFlush = function(reason) {{
    syncUrl();
    return emitEvent(reason || 'close');
  }};

  function setupObserver() {{
    var state = updateReadingState();
    var imgs = state.imgs;
    applyResumeIfNeeded(imgs, state.pageInd);

    if (observer) {{
      try {{ observer.disconnect(); }} catch (e) {{}}
    }}
    if (imgs.length < 3) return;

    observer = new IntersectionObserver(function(entries) {{
      for (var i = 0; i < entries.length; i++) {{
        var en = entries[i];
        if (!en.isIntersecting) continue;
        var idx = imgs.indexOf(en.target);
        if (idx >= 0) {{
          currentImgIndex = idx;
          currentPageNum = idx + 1;
          var r = (idx + 1) / Math.max(1, imgs.length);
          currentRatio = r;
          if (r > maxRatio) maxRatio = Math.min(1, r);
        }}
      }}
    }}, {{ threshold: [0.15, 0.5] }});

    for (var j = 0; j < imgs.length; j++) observer.observe(imgs[j]);
  }}

  setupObserver();
  emitEvent('open', null, true);
  setTimeout(function() {{ emitEvent('open'); }}, 1000);

  try {{
    var mo = new MutationObserver(function() {{
      if (!resumedDone || totalImgs === 0) setupObserver();
    }});
    if (document.body) mo.observe(document.body, {{ childList: true, subtree: true }});
  }} catch (e) {{}}

  function pageKey(u) {{
    var h = u.indexOf('#') >= 0 ? u.slice(u.indexOf('#')) : '';
    var base = u.split('#')[0].split('?')[0].replace(/\/+$/, '');
    var q = (u.split('#')[0].split('?')[1] || '').replace(/(^|&)(page|p|pag)=\d+/gi, '');
    return base + '?' + q + (/^#[\/!]/.test(h) ? h : '');
  }}

  var openTimer = null;
  function syncUrl() {{
    if (location.href === lastUrl) return;
    var prevUrl = lastUrl;
    lastUrl = location.href;
    if (pageKey(prevUrl) === pageKey(lastUrl)) return;
    // Stato del capitolo che stai lasciando (salvato prima del cambio pagina, non letto dal DOM nuovo)
    if (lastEmitted && pageKey(lastEmitted.url) === pageKey(prevUrl)) {{
      var navPayload = JSON.parse(JSON.stringify(lastEmitted));
      navPayload.reason = 'nav';
      navPayload.dwell_sec = dwellSec;
      sendPayload(navPayload);
    }}
    dwellSec = 0;
    maxRatio = 0;
    currentRatio = 0;
    currentImgIndex = 0;
    totalImgs = 0;
    currentPageNum = 1;
    totalPages = 0;
    seenSingleSrcs = [];
    lastSingleSrc = '';
    RESUME_IMG_INDEX = 0;
    RESUME_PAGE_NUM = 0;
    RESUME_SCROLL_RATIO = 0;
    resumedDone = true;
    if (observer) {{ try {{ observer.disconnect(); }} catch (e) {{}} }}
    emitEvent('open', null, true);
    clearTimeout(openTimer);
    openTimer = setTimeout(function() {{ setupObserver(); emitEvent('open'); }}, 1000);
  }}
  window.__scenaMangaSyncUrl = syncUrl;

  ['pushState', 'replaceState'].forEach(function(name) {{
    try {{
      var orig = history[name];
      history[name] = function() {{
        var res = orig.apply(this, arguments);
        setTimeout(syncUrl, 0);
        return res;
      }};
    }} catch (e) {{}}
  }});
  window.addEventListener('popstate', syncUrl);
  window.addEventListener('hashchange', syncUrl);

  var lastTickAt = Date.now();
  var sentPos = '';
  var seenPos = '';
  setInterval(function() {{
    syncUrl();
    if (document.hidden) {{ lastTickAt = Date.now(); return; }}
    var pos = currentPageNum + ':' + currentImgIndex;
    var moved = pos !== sentPos && pos === seenPos;
    seenPos = pos;
    var due = Date.now() - lastTickAt >= 2000;
    if (due) {{
      lastTickAt = Date.now();
      dwellSec += 2;
      if (!resumedDone || totalImgs === 0 || readingMode === 'paged') setupObserver();
    }}
    if (due || moved) {{
      var p = emitEvent('tick');
      sentPos = p.page_num + ':' + p.img_index;
    }}
  }}, 500);

  window.addEventListener('pagehide', function() {{ emitEvent('unload'); }});
  window.addEventListener('beforeunload', function() {{ emitEvent('unload'); }});
}})();"""


























def normalize_chapter_key(raw: Any) -> Tuple[str, float]:
    """Normalizza un numero capitolo in chiave stringa stabile ("8", "8.5", "0") e valore float."""
    ct, cn = parse_chapter_number(raw)
    if cn < 0:
        return (ct or "", -1.0)
    if float(cn).is_integer():
        return (str(int(cn)), float(int(cn)))
    key = f"{cn:.4f}".rstrip("0").rstrip(".")
    return (key, float(cn))


class MangaReleaseProvider:
    """Interfaccia comune per i provider di controllo nuovi capitoli."""

    provider_id: str = "base"
    scope: str = "local"

    def __init__(self, http_session: requests.Session) -> None:
        self._http = http_session


class MangaUnionFeedProvider(MangaReleaseProvider):
    """Provider ITA: legge https://mangaunion.com/ultime-aggiunte (paginato con stop su gia visto)
    e usa la pagina serie come fonte di verita al bootstrap o quando rileva una novita."""

    provider_id = "mangaunion"
    scope = "local"
    BASE_FEED_URL = "https://mangaunion.com/ultime-aggiunte"

    @staticmethod
    def is_cloudflare_challenge(status_code: int, html: str) -> bool:
        if status_code in (403, 503):
            return True
        low = (html or "").lower()
        return (
            ("just a moment" in low and ("cf-browser-verification" in low or "challenge-platform" in low or "_cf_chl" in low))
            or "cf-turnstile" in low
        )

    @staticmethod
    def parse_feed_html(html: str, base_url: str = BASE_FEED_URL) -> List[Dict[str, Any]]:
        if not html:
            return []
        rx = re.compile(
            r'href=["\x27]([^"\x27]*/(?:manga|series|comic)/([^/"\x27?#]+)/(?:chapter[-_.]?|cap[-_.]?|ch[-_.]?)(\d+(?:[.-]\d+)?)[^"\x27]*)["\x27]',
            re.I,
        )
        seen_urls: set = set()
        entries: List[Dict[str, Any]] = []
        for m in rx.finditer(html):
            href = m.group(1).strip()
            slug = m.group(2).strip().lower()
            ckey, cnum = normalize_chapter_key(m.group(3))
            if not slug or cnum < 0 or not ckey:
                continue
            full_url = urllib.parse.urljoin(base_url, href)
            if full_url in seen_urls:
                continue
            seen_urls.add(full_url)
            title = slug_to_title(slug)
            entries.append({
                "series_slug": slug,
                "series_title": title,
                "norm_title": normalize_manga_title(title),
                "chapter_key": ckey,
                "chapter_num": cnum,
                "chapter_url": full_url,
            })
        return entries

    def fetch_recent_entries(
        self,
        *,
        known_urls: set,
        html_override: str = "",
        max_pages: int = 5,
    ) -> Dict[str, Any]:
        now_iso = _utc_iso()
        if html_override and html_override.strip():
            if self.is_cloudflare_challenge(200, html_override):
                return {"status": "needs_verification", "entries": [], "fetched_at": now_iso, "error": "Sfida Cloudflare attiva su MangaUnion."}
            return {"status": "ok", "entries": self.parse_feed_html(html_override), "fetched_at": now_iso, "error": ""}

        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36",
            "Accept-Language": "it-IT,it;q=0.9,en;q=0.8",
        }
        all_entries: List[Dict[str, Any]] = []
        seen_run: set = set()
        for page in range(1, max(1, int(max_pages)) + 1):
            url = self.BASE_FEED_URL if page == 1 else f"{self.BASE_FEED_URL}?page={page}"
            try:
                r = self._http.get(url, headers=headers, timeout=10.0)
            except Exception as exc:
                if page == 1:
                    return {"status": "source_error", "entries": [], "fetched_at": now_iso, "error": str(exc)}
                break
            if self.is_cloudflare_challenge(r.status_code, r.text or ""):
                if page == 1:
                    return {"status": "needs_verification", "entries": [], "fetched_at": now_iso, "error": f"Verifica Cloudflare richiesta (HTTP {r.status_code})."}
                break
            if r.status_code != 200 or not r.text:
                if page == 1:
                    return {"status": "source_error", "entries": [], "fetched_at": now_iso, "error": f"HTTP {r.status_code}"}
                break

            page_items = self.parse_feed_html(r.text, base_url=url)
            if not page_items:
                break
            hit_known = False
            for it in page_items:
                u = it["chapter_url"]
                if u in known_urls:
                    hit_known = True
                if u not in seen_run:
                    seen_run.add(u)
                    all_entries.append(it)
            if hit_known:
                break
        return {"status": "ok", "entries": all_entries, "fetched_at": now_iso, "error": ""}

    def probe_series_page(self, series_url: str) -> Dict[str, Any]:
        now_iso = _utc_iso()
        u = str(series_url or "").strip()
        if not u.startswith(("http://", "https://")) or "mangaunion" not in u.lower():
            return {"status": "not_found", "chapters": [], "publication_status": "", "fetched_at": now_iso, "error": ""}
        try:
            r = self._http.get(
                u,
                headers={
                    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36",
                    "Accept-Language": "it-IT,it;q=0.9,en;q=0.8",
                },
                timeout=9.0,
            )
        except Exception as exc:
            return {"status": "source_error", "chapters": [], "publication_status": "", "fetched_at": now_iso, "error": str(exc)}
        if self.is_cloudflare_challenge(r.status_code, r.text or ""):
            return {"status": "needs_verification", "chapters": [], "publication_status": "", "fetched_at": now_iso, "error": "Verifica Cloudflare richiesta."}
        if r.status_code != 200 or not r.text:
            return {"status": "source_error", "chapters": [], "publication_status": "", "fetched_at": now_iso, "error": f"HTTP {r.status_code}"}

        html = r.text
        chapters = self.parse_feed_html(html, base_url=u)
        pub_st = ""
        if re.search(r"\b(?:completat[oa]|conclus[oa]|completed|finished)\b", html, re.I):
            pub_st = "completed"
        elif re.search(r"\b(?:in\s+corso|ongoing|releasing)\b", html, re.I):
            pub_st = "ongoing"
        return {"status": "ok", "chapters": chapters, "publication_status": pub_st, "fetched_at": now_iso, "error": ""}


class MangaUpdatesProvider(MangaReleaseProvider):
    """Provider Globale (MangaUpdates API v1):
    - Valida rigorosamente il match (salva mu_id solo su match esatto o confermato dall'utente).
    - Restituisce i top 3 candidati per i casi incerti.
    - Usa fallback POST /v1/releases/search se latest_chapter e nullo."""

    provider_id = "mangaupdates"
    scope = "global"

    def search_candidates(self, title: str, limit: int = 3) -> List[Dict[str, Any]]:
        q = normalize_manga_title(title) or str(title or "").strip()
        if not q:
            return []
        try:
            r = self._http.post(
                "https://api.mangaupdates.com/v1/series/search",
                json={"search": q, "perpage": max(5, limit)},
                timeout=9.0,
            )
            if r.status_code != 200:
                return []
            out: List[Dict[str, Any]] = []
            for row in (r.json() or {}).get("results") or []:
                rec = (row or {}).get("record") if isinstance(row, dict) else None
                if not isinstance(rec, dict) or not rec.get("series_id"):
                    continue
                img = ((rec.get("image") or {}).get("url") or {}).get("original") or ""
                out.append({
                    "mu_id": str(rec.get("series_id")),
                    "title": str(rec.get("title") or "").strip(),
                    "year": str(rec.get("year") or ""),
                    "latest_chapter": rec.get("latest_chapter"),
                    "completed": rec.get("completed"),
                    "url": str(rec.get("url") or f"https://www.mangaupdates.com/series.html?id={rec.get('series_id')}"),
                    "cover_url": str(img),
                })
                if len(out) >= limit:
                    break
            return out
        except Exception:
            return []

    def _fetch_releases_fallback(self, title: str, mu_id: str) -> List[Dict[str, Any]]:
        chapters: List[Dict[str, Any]] = []
        try:
            r = self._http.post(
                "https://api.mangaupdates.com/v1/releases/search",
                json={"search": title, "search_type": "series", "perpage": 15, "orderby": "date"},
                timeout=9.0,
            )
            if r.status_code != 200:
                return []
            norm_t = normalize_manga_title(title)
            for row in (r.json() or {}).get("results") or []:
                rec = (row or {}).get("record") if isinstance(row, dict) else None
                if not isinstance(rec, dict):
                    continue
                rec_sid = str((rec.get("series") or {}).get("series_id") or "")
                rec_title = str(rec.get("title") or "")
                if mu_id and rec_sid and rec_sid != str(mu_id):
                    continue
                if not rec_sid and normalize_manga_title(rec_title) != norm_t:
                    continue
                ckey, cnum = normalize_chapter_key(rec.get("chapter"))
                if cnum >= 0 and ckey:
                    chapters.append({
                        "chapter_key": ckey,
                        "chapter_num": cnum,
                        "chapter_url": f"https://www.mangaupdates.com/series.html?id={mu_id}" if mu_id else "",
                        "group": str(((rec.get("groups") or [{}])[0] or {}).get("name") or ""),
                        "release_date": str(rec.get("release_date") or ""),
                    })
        except Exception:
            pass
        return chapters

    def check_series(self, title: str, mu_id: Optional[str], match_confidence: str = "") -> Dict[str, Any]:
        now_iso = _utc_iso()
        target_id = str(mu_id or "").strip()
        conf = str(match_confidence or "").strip().lower()
        rec: Optional[Dict[str, Any]] = None

        try:
            if target_id and target_id.isdigit() and conf in ("exact", "confirmed", ""):
                r = self._http.get(f"https://api.mangaupdates.com/v1/series/{target_id}", timeout=9.0)
                if r.status_code == 200 and isinstance(r.json(), dict):
                    rec = r.json()
                    conf = conf or "confirmed"
                elif r.status_code >= 500:
                    return {"status": "source_error", "fetched_at": now_iso, "error": f"MangaUpdates HTTP {r.status_code}"}

            if rec is None:
                q = normalize_manga_title(title) or title
                r = self._http.post(
                    "https://api.mangaupdates.com/v1/series/search",
                    json={"search": q, "perpage": 5},
                    timeout=9.0,
                )
                if r.status_code != 200:
                    return {"status": "source_error", "fetched_at": now_iso, "error": f"MangaUpdates HTTP {r.status_code}"}
                rows = (r.json() or {}).get("results") or []
                norm_q = normalize_manga_title(title)
                candidates: List[Dict[str, Any]] = []
                exact_rec: Optional[Dict[str, Any]] = None

                for row in rows:
                    cand = (row or {}).get("record") if isinstance(row, dict) else None
                    if not isinstance(cand, dict) or not cand.get("series_id"):
                        continue
                    img = ((cand.get("image") or {}).get("url") or {}).get("original") or ""
                    c_entry = {
                        "mu_id": str(cand.get("series_id")),
                        "title": str(cand.get("title") or "").strip(),
                        "year": str(cand.get("year") or ""),
                        "latest_chapter": cand.get("latest_chapter"),
                        "completed": cand.get("completed"),
                        "url": str(cand.get("url") or f"https://www.mangaupdates.com/series.html?id={cand.get('series_id')}"),
                        "cover_url": str(img),
                    }
                    if len(candidates) < 3:
                        candidates.append(c_entry)
                    if exact_rec is None and normalize_manga_title(c_entry["title"]) == norm_q:
                        exact_rec = cand

                if exact_rec is not None:
                    rec = exact_rec
                    target_id = str(exact_rec.get("series_id") or "")
                    conf = "exact"
                elif candidates:
                    return {
                        "status": "match_uncertain",
                        "scope": "global",
                        "confidence": "uncertain",
                        "candidates": candidates,
                        "fetched_at": now_iso,
                        "error": "Match MangaUpdates incerto: seleziona la serie corretta.",
                    }
                else:
                    return {
                        "status": "source_error",
                        "scope": "global",
                        "confidence": "none",
                        "candidates": [],
                        "fetched_at": now_iso,
                        "error": "Serie non trovata su MangaUpdates.",
                    }

            raw_latest = rec.get("latest_chapter")
            ckey, cnum = normalize_chapter_key(raw_latest) if raw_latest is not None else ("", -1.0)
            chapters: List[Dict[str, Any]] = []
            if cnum < 0:
                chapters = self._fetch_releases_fallback(str(rec.get("title") or title), target_id)
                if chapters:
                    chapters.sort(key=lambda x: float(x.get("chapter_num") or -1.0), reverse=True)
                    ckey = str(chapters[0]["chapter_key"])
                    cnum = float(chapters[0]["chapter_num"])

            completed_flag = rec.get("completed")
            pub_st = "completed" if completed_flag is True else ("ongoing" if completed_flag is False else "")
            series_url = str(rec.get("url") or (f"https://www.mangaupdates.com/series.html?id={target_id}" if target_id else ""))
            if cnum >= 0 and ckey and not chapters:
                chapters = [{"chapter_key": ckey, "chapter_num": cnum, "chapter_url": series_url}]

            return {
                "status": "ok",
                "scope": "global",
                "provider": "mangaupdates",
                "latest_key": ckey,
                "latest_num": cnum,
                "chapters": chapters,
                "url": series_url,
                "publication_status": pub_st,
                "mu_id": target_id or None,
                "confidence": conf or "exact",
                "candidates": [],
                "fetched_at": now_iso,
                "error": "",
            }
        except Exception as exc:
            return {"status": "source_error", "scope": "global", "fetched_at": now_iso, "error": str(exc)}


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
            "schema_version": 4,
            "series": {},
            "site_series": {},
            "library": {},
            "progress": {},
            "resume_points": {},
            "last_read": {},
            "release_checks": {},
            "mangaunion_feed_log": {},
            "last_release_check_at": "",
            "chapter_bookmarks": {},
            "history": [],
        }

    def _load_store(self) -> Dict[str, Any]:
        base = self._default_store()
        migrated = False
        if self._store_path.is_file():
            try:
                raw = json.loads(self._store_path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    for k in (
                        "series", "site_series", "library", "progress",
                        "resume_points", "last_read", "release_checks",
                        "mangaunion_feed_log", "chapter_bookmarks",
                    ):
                        if isinstance(raw.get(k), dict):
                            base[k] = raw[k]
                    if isinstance(raw.get("last_release_check_at"), str):
                        base["last_release_check_at"] = raw["last_release_check_at"]
                    if isinstance(raw.get("history"), list):
                        base["history"] = raw["history"][:_HISTORY_MAX_ITEMS]
            except Exception:
                pass

        # Migrazione automatica: rimuove voci mangatime:* orfane lasciate da versioni precedenti
        orphan_sids: set = set()
        for ss_id in list(base["site_series"].keys()):
            ss = base["site_series"].get(ss_id)
            if ss_id.startswith("mangatime:") or (isinstance(ss, dict) and str(ss.get("site_id") or "") == "mangatime"):
                if isinstance(ss, dict) and ss.get("series_id"):
                    orphan_sids.add(str(ss["series_id"]))
                base["site_series"].pop(ss_id, None)
                migrated = True

        if orphan_sids:
            remaining_sids = {
                str(ss.get("series_id")) for ss in base["site_series"].values() if isinstance(ss, dict) and ss.get("series_id")
            }
            for sid in orphan_sids:
                if sid not in remaining_sids:
                    base["library"].pop(sid, None)
                    base["progress"].pop(sid, None)
                    base["last_read"].pop(sid, None)
                    base["release_checks"].pop(sid, None)
                    base["series"].pop(sid, None)
                    migrated = True

        for bm_id in list(base["chapter_bookmarks"].keys()):
            bm = base["chapter_bookmarks"].get(bm_id)
            if isinstance(bm, dict) and str(bm.get("site_id") or "") == "mangatime":
                base["chapter_bookmarks"].pop(bm_id, None)
                migrated = True

        # Migrazione dominio: comix.li era registrato come sito generico "comix_li" -> ora sito "comix"
        for ss_id in list(base["site_series"].keys()):
            ss = base["site_series"].get(ss_id)
            if isinstance(ss, dict) and str(ss.get("site_id") or "") == "comix_li":
                new_id = "comix:" + ss_id.split(":", 1)[1] if ":" in ss_id else ss_id
                base["site_series"].pop(ss_id, None)
                if new_id not in base["site_series"]:
                    ss["id"] = new_id
                    ss["site_id"] = "comix"
                    if ss.get("slug"):
                        ss["url"] = "https://comix.li/title/" + str(ss["slug"])
                    base["site_series"][new_id] = ss
                migrated = True
        for bm in base["chapter_bookmarks"].values():
            if isinstance(bm, dict) and str(bm.get("site_id") or "") == "comix_li":
                bm["site_id"] = "comix"
                bm["site_name"] = "Comix"
                migrated = True

        _clean_prefix_title_rx = re.compile(r"^(?=[a-z0-9]*\d)[a-z0-9]{4,7}\s+(?=[a-z])", re.I)
        for _srec in base["series"].values():
            if isinstance(_srec, dict) and isinstance(_srec.get("title"), str):
                _nt = _clean_prefix_title_rx.sub("", _srec["title"]).strip()
                if _nt and _nt != _srec["title"]:
                    _srec["title"] = _nt
                    migrated = True
        # Pulizia titoli presi dalla pagina tipo "Nano Machine Chapter 342 Read Online" -> "Nano Machine"
        _chapter_suffix_rx = re.compile(
            r"\s+(?:chapter|chap|ch\.?|capitolo|cap\.?|episode|ep\.?)\s*\d[\d.]*(?:\s+read\s+online)?\s*$", re.I
        )
        _site_suffix_rx = re.compile(r"\s*[|•]\s*(?:asura\s*scans?|asura\s*comic|comix(?:\.(?:to|li))?|mangaunion)\s*$", re.I)
        for _srec in base["series"].values():
            if isinstance(_srec, dict) and isinstance(_srec.get("title"), str):
                _nt = _chapter_suffix_rx.sub("", _site_suffix_rx.sub("", _srec["title"])).strip()
                if _nt and _nt != _srec["title"]:
                    _srec["title"] = _nt
                    migrated = True
        if migrated:
            self._store = base
            try:
                self._save_store_locked()
            except Exception:
                pass
        return base

    def _save_store_locked(self) -> None:
        self._dir.mkdir(parents=True, exist_ok=True)
        tmp = self._store_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(self._store, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self._store_path)

    def _is_tracked_locked(self, sid: str) -> bool:
        lib = self._store["library"].get(sid)
        return bool(isinstance(lib, dict) and not lib.get("deleted_at") and lib.get("tracked", True))

    def _find_tracked_series_locked(self, parsed: Dict[str, Any], cur_sid: str, sites: Optional[List[Dict[str, Any]]] = None) -> str:
        """Se il capitolo aperto è finito su una serie NON seguita, cerca la serie seguita corrispondente
        (stesso sito + stesso slug base, oppure stesso titolo normalizzato). Restituisce '' se non c'è."""
        site_id = str(parsed.get("site_id") or "")
        def _compact(x: str) -> str:
            return re.sub(r"[\W_]+", "", str(x or "").lower())

        base = _compact(series_base_slug(str(parsed.get("series_slug") or "")))
        titles = {
            _compact(t) for t in (
                normalize_manga_title(str(parsed.get("series_title") or "")),
                normalize_manga_title(str((self._store["series"].get(cur_sid) or {}).get("title") or "")),
            ) if t
        }
        if base:
            for ss in self._store["site_series"].values():
                if not isinstance(ss, dict):
                    continue
                cand = str(ss.get("series_id") or "")
                if cand and cand != cur_sid and ss.get("site_id") == site_id and self._is_tracked_locked(cand):
                    if _compact(series_base_slug(str(ss.get("slug") or ""))) == base:
                        return cand
        # Confronto con gli indirizzi già letti della serie seguita (ultimo capitolo, progresso, pagina serie):
        # funziona anche se il collegamento sito->serie è stato spostato (es. sync o collegamento AniList)
        if base:
            for cand, lib in self._store["library"].items():
                if cand == cur_sid or not self._is_tracked_locked(cand):
                    continue
                urls = [
                    str((self._store["progress"].get(cand) or {}).get("url") or ""),
                    str((self._store.get("last_read", {}).get(cand) or {}).get("url") or ""),
                ] + [
                    str(ss.get("url") or "") for ss in self._store["site_series"].values()
                    if isinstance(ss, dict) and ss.get("series_id") == cand
                ]
                for u in urls:
                    if not u:
                        continue
                    try:
                        pu = parse_manga_url(u, sites=sites)
                    except Exception:
                        continue
                    if pu.get("site_id") == site_id and _compact(series_base_slug(str(pu.get("series_slug") or ""))) == base:
                        return cand
        if titles:
            for cand, srec in self._store["series"].items():
                if cand != cur_sid and self._is_tracked_locked(cand) and isinstance(srec, dict):
                    if _compact(normalize_manga_title(str(srec.get("title") or ""))) in titles:
                        return cand
        return ""

    def _ensure_site_and_canonical_series_locked(self, parsed: Dict[str, Any]) -> Tuple[Dict[str, Any], Dict[str, Any]]:
        site_id = parsed["site_id"]
        slug = parsed["series_slug"] or "unknown"
        ss_id = f"{site_id}:{slug}"
        now_iso = _utc_iso()

        ss = self._store["site_series"].get(ss_id)

        # Stessa serie sullo stesso sito (slug base uguale, es. hash rotante AsuraScans): riusa la voce esistente
        if not isinstance(ss, dict) and slug != "unknown":
            base_slug = series_base_slug(slug)
            matches = [
                old for old in self._store["site_series"].values()
                if isinstance(old, dict) and old.get("site_id") == site_id
                and series_base_slug(str(old.get("slug") or "")) == base_slug
            ]
            if base_slug and matches:
                matches.sort(key=lambda o: 0 if self._is_tracked_locked(str(o.get("series_id") or "")) else 1)
                ss = matches[0]
                ss["slug"] = slug
                ss["url"] = parsed["series_url"]
                ss["updated_at"] = now_iso

        if not isinstance(ss, dict):
            norm_t = normalize_manga_title(parsed["series_title"])
            existing_sid = ""
            if norm_t:
                # Preferisci una serie seguita con lo stesso titolo rispetto a una vecchia rimossa
                same_title = [
                    sid for sid, srec in self._store["series"].items()
                    if normalize_manga_title(srec.get("title") or "") == norm_t
                ]
                tracked_same = [sid for sid in same_title if self._is_tracked_locked(sid)]
                existing_sid = (tracked_same or same_title or [""])[0]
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
        hist_map = cfg.get("history_enabled") if isinstance(cfg.get("history_enabled"), dict) else {}
        history_enabled = bool(hist_map.get("manga", True))
        count_decimals = bool(cfg.get("manga_count_decimal_chapters", True))
        default_mode = str(cfg.get("manga_default_check_mode") or "auto").strip().lower()

        with self._lock:
            lib_items: List[Dict[str, Any]] = []
            ongoing_items: List[Dict[str, Any]] = []
            completed_items: List[Dict[str, Any]] = []
            new_chapters_count = 0

            for sid, lib in self._store["library"].items():
                if not isinstance(lib, dict) or lib.get("deleted_at"):
                    continue
                ser = copy.deepcopy(self._store["series"].get(sid) or {"id": sid, "title": sid, "type": "manga", "cover_url": ""})
                prog = self._store["progress"].get(sid) or {}
                last_r = self._store.get("last_read", {}).get(sid)
                rel = copy.deepcopy(self._store.get("release_checks", {}).get(sid) or {})
                linked_sites = [
                    copy.deepcopy(ss)
                    for ss in self._store["site_series"].values()
                    if isinstance(ss, dict) and ss.get("series_id") == sid
                ]

                pub_status = str(
                    lib.get("publication_status")
                    or rel.get("publication_status")
                    or ser.get("publication_status")
                    or ("completed" if str(lib.get("status") or "").lower() == "completed" else "ongoing")
                ).strip().lower()
                if pub_status not in ("ongoing", "completed", "hiatus", "unknown"):
                    pub_status = "ongoing"
                ser["publication_status"] = pub_status

                lib_copy = copy.deepcopy(lib)
                lib_copy["publication_status"] = pub_status
                lib_copy["preferred_lang"] = str(lib.get("preferred_lang") or "auto").strip().lower()
                lib_copy["notify_enabled"] = bool(lib.get("notify_enabled", pub_status != "completed"))

                read_num = max(
                    float(prog.get("chapter_num", -1.0)) if isinstance(prog, dict) and prog and not prog.get("deleted_at") else -1.0,
                    float(last_r.get("chapter_num", -1.0)) if isinstance(last_r, dict) else -1.0,
                )
                latest_num = float(rel.get("latest_chapter_num", -1.0)) if rel else -1.0
                det_map = rel.get("detected_chapters") if isinstance(rel.get("detected_chapters"), dict) else {}

                unread_list: List[Tuple[float, str, str]] = []
                base_read = max(0.0, read_num) if read_num >= 0 else -1.0
                for ckey, cinfo in det_map.items():
                    if not isinstance(cinfo, dict):
                        continue
                    cnum = float(cinfo.get("chapter_num", -1.0))
                    if cnum < 0:
                        continue
                    if not count_decimals and not float(cnum).is_integer():
                        continue
                    if base_read < 0 or cnum > base_read:
                        unread_list.append((cnum, str(ckey), str(cinfo.get("url") or "")))
                unread_list.sort(key=lambda t: t[0])

                raw_state = str(rel.get("check_state") or "").strip().lower()
                has_new = False
                unread_cnt = 0
                next_unread_text = ""
                next_unread_url = ""

                if unread_list:
                    has_new = True
                    # I capitoli rilevati possono essere pochi (es. solo l'ultimo): il conteggio reale è il divario fino all'ultimo uscito
                    gap_cnt = 0
                    if latest_num > 0 and (base_read < 0 or latest_num > base_read):
                        gap_cnt = int(latest_num) - int(max(0.0, base_read))
                    unread_cnt = max(len(unread_list), gap_cnt)
                    next_unread_text = unread_list[0][1]
                    next_unread_url = unread_list[0][2]
                elif latest_num > 0 and (base_read < 0 or latest_num > base_read):
                    if count_decimals or float(latest_num).is_integer() or int(latest_num) > int(max(0.0, base_read)):
                        has_new = True
                        unread_cnt = max(1, int(latest_num) - int(max(0.0, base_read)))
                        next_num = int(max(0.0, base_read)) + 1
                        next_unread_text = str(next_num) if next_num <= latest_num else str(rel.get("latest_chapter_text") or "")
                        next_unread_url = str(rel.get("latest_chapter_url") or "")

                if not rel or not rel.get("checked_at"):
                    check_state = "never_checked"
                elif raw_state in ("source_error", "needs_verification", "match_uncertain"):
                    check_state = raw_state
                elif has_new:
                    check_state = "has_new"
                else:
                    check_state = "up_to_date"

                source_scope = str(rel.get("source_scope") or ("local" if str(rel.get("latest_chapter_source") or "").lower() == "mangaunion" else "global"))
                release_info = {
                    "check_state": check_state,
                    "source_scope": source_scope,
                    "latest_chapter_text": str(rel.get("latest_chapter_text") or ""),
                    "latest_chapter_num": latest_num,
                    "latest_chapter_lang": str(rel.get("latest_chapter_lang") or ""),
                    "latest_chapter_source": str(rel.get("latest_chapter_source") or ""),
                    "latest_chapter_url": str(rel.get("latest_chapter_url") or ""),
                    "next_unread_chapter_text": next_unread_text,
                    "next_unread_chapter_url": next_unread_url,
                    "has_new_chapters": has_new,
                    "unread_count": unread_cnt,
                    "match_confidence": str(rel.get("match_confidence") or ser.get("mu_match_confidence") or ""),
                    "mu_candidates": copy.deepcopy(rel.get("mu_candidates") or []),
                    "error_message": str(rel.get("error_message") or ""),
                    "checked_at": str(rel.get("checked_at") or ""),
                }

                entry = {
                    "series": ser,
                    "library": lib_copy,
                    "progress": copy.deepcopy(prog) if (isinstance(prog, dict) and prog and not prog.get("deleted_at")) else None,
                    "last_read": copy.deepcopy(last_r) if isinstance(last_r, dict) else None,
                    "release_info": release_info,
                    "site_series": linked_sites,
                }
                lib_items.append(entry)
                if pub_status == "completed":
                    completed_items.append(entry)
                else:
                    ongoing_items.append(entry)
                    if has_new and lib_copy["notify_enabled"]:
                        new_chapters_count += 1

            lib_items.sort(
                key=lambda x: str(
                    (x.get("last_read") or {}).get("updated_at")
                    or (x.get("progress") or {}).get("updated_at")
                    or x["library"].get("updated_at")
                    or ""
                ),
                reverse=True,
            )
            ongoing_items.sort(
                key=lambda x: (
                    0 if x["release_info"]["has_new_chapters"] else 1,
                    -(x["release_info"]["unread_count"] or 0),
                    str(x["series"].get("title") or "").lower(),
                )
            )
            completed_items.sort(key=lambda x: str(x["series"].get("title") or "").lower())

            bookmarks = [
                copy.deepcopy(b)
                for b in self._store["chapter_bookmarks"].values()
                if isinstance(b, dict) and not b.get("deleted_at")
            ]
            bookmarks.sort(key=lambda x: str(x.get("updated_at") or ""), reverse=True)
            history = copy.deepcopy(self._store["history"][:_HISTORY_MAX_ITEMS])
            last_check = str(self._store.get("last_release_check_at") or "")

        return {
            "ok": True,
            "sites": sites,
            "library": lib_items,
            "ongoing_series": ongoing_items,
            "completed_series": completed_items,
            "new_chapters_count": new_chapters_count,
            "last_release_check_at": last_check,
            "default_check_mode": default_mode,
            "count_decimal_chapters": count_decimals,
            "chapter_bookmarks": bookmarks,
            "history": history,
            "history_enabled": history_enabled,
            "thresholds": {
                "read_scroll_ratio": float(cfg.get("manga_read_scroll_ratio", 0.85)),
                "read_dwell_sec": int(cfg.get("manga_read_dwell_sec", 25)),
                "history_delay_sec": int(cfg.get("manga_history_delay_sec", 8)),
                "auto_track_saved": bool(cfg.get("manga_auto_track_saved", True)),
                "adblock_enabled": bool(cfg.get("manga_adblock_enabled", True)),
            },
        }

    def get_resume_position(self, url: str) -> Dict[str, Any]:
        raw_url = str(url or "").strip()
        clean_url = normalize_manga_url(raw_url)
        parsed = parse_manga_url(clean_url)
        with self._lock:
            # 1) Controlla resume_points esatti (funziona anche a meta capitolo prima di raggiungere l'85%!)
            rp = self._store.get("resume_points", {}).get(clean_url) or self._store.get("resume_points", {}).get(raw_url)
            if isinstance(rp, dict):
                return {
                    "ok": True,
                    "img_index": int(rp.get("img_index") or 0),
                    "scroll_ratio": float(rp.get("scroll_ratio") or 0.0),
                    "page_num": int(rp.get("page_num") or 0),
                    "total_pages": int(rp.get("total_pages") or 0),
                    "reading_mode": str(rp.get("reading_mode") or ""),
                    "source": "resume_point",
                }
            # 2) Controlla chapter_positions / progress della serie
            ss_id = f"{parsed['site_id']}:{parsed['series_slug']}"
            ss = self._store["site_series"].get(ss_id)
            if isinstance(ss, dict):
                prog = self._store["progress"].get(str(ss.get("series_id") or ""))
                if isinstance(prog, dict):
                    ch_pos = prog.get("chapter_positions") if isinstance(prog.get("chapter_positions"), dict) else {}
                    pos_key = clean_url if clean_url in ch_pos else raw_url
                    if pos_key in ch_pos:
                        raw_p = ch_pos[pos_key]
                        if isinstance(raw_p, dict):
                            return {
                                "ok": True,
                                "img_index": int(raw_p.get("img_index") or 0),
                                "scroll_ratio": float(raw_p.get("scroll_ratio") or 0.0),
                                "page_num": int(raw_p.get("page_num") or 0),
                                "total_pages": int(raw_p.get("total_pages") or 0),
                                "reading_mode": str(raw_p.get("reading_mode") or ""),
                                "source": "progress",
                            }
                        return {"ok": True, "img_index": int(raw_p or 0), "scroll_ratio": 0.0, "page_num": 0, "total_pages": 0, "reading_mode": "", "source": "progress"}
                    if _same_url(prog.get("url"), clean_url):
                        return {
                            "ok": True,
                            "img_index": int(prog.get("img_index") or 0),
                            "scroll_ratio": float(prog.get("scroll_ratio") or 0.0),
                            "page_num": int(prog.get("page_num") or 0),
                            "total_pages": int(prog.get("total_pages") or 0),
                            "reading_mode": str(prog.get("reading_mode") or ""),
                            "source": "progress",
                        }
            # 3) Controlla segnalibri capitoli
            for b in self._store["chapter_bookmarks"].values():
                if isinstance(b, dict) and not b.get("deleted_at") and _same_url(b.get("url"), clean_url):
                    return {
                        "ok": True,
                        "img_index": int(b.get("img_index") or 0),
                        "scroll_ratio": float(b.get("scroll_ratio") or 0.0),
                        "page_num": int(b.get("page_num") or 0),
                        "total_pages": int(b.get("total_pages") or 0),
                        "reading_mode": str(b.get("reading_mode") or ""),
                        "source": "bookmark",
                    }
            # 4) Controlla cronologia
            for h in self._store["history"]:
                if isinstance(h, dict) and _same_url(h.get("url"), clean_url):
                    return {
                        "ok": True,
                        "img_index": int(h.get("img_index") or 0),
                        "scroll_ratio": float(h.get("scroll_ratio") or 0.0),
                        "page_num": int(h.get("page_num") or 0),
                        "total_pages": int(h.get("total_pages") or 0),
                        "reading_mode": str(h.get("reading_mode") or ""),
                        "source": "history",
                    }
        return {"ok": True, "img_index": 0, "scroll_ratio": 0.0, "page_num": 0, "total_pages": 0, "reading_mode": "", "source": "none"}

    def record_reader_event(
        self,
        *,
        url: str,
        title: str = "",
        cover_url: str = "",
        img_index: int = 0,
        total_imgs: int = 0,
        ratio: float = 0.0,
        dwell_sec: int = 0,
        chapter_text_override: str = "",
        scroll_ratio: float = 0.0,
        page_num: int = 0,
        total_pages: int = 0,
        reading_mode: str = "",
        reason: str = "tick",
    ) -> Dict[str, Any]:
        """Elabora eventi dal reader browser:
        - Salva automaticamente la cover_url estratta dalla pagina se la serie non ne ha ancora una.
        - All'apertura capitolo (reason='open') o uscita ('close'/'unload'/'nav'), aggiorna subito
          last_read e progress (monotono max(esistente, nuovo)) per le serie in tracking.
        - Sui tick automatici (reason='tick') mantiene le soglie configurate (ratio >= 0.85 e dwell >= 25s)."""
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
        hist_map = cfg.get("history_enabled") if isinstance(cfg.get("history_enabled"), dict) else {}
        manga_history_enabled = bool(hist_map.get("manga", True))

        clean_ratio = max(0.0, min(1.0, float(ratio or 0.0)))
        clean_scroll = max(0.0, min(1.0, float(scroll_ratio or 0.0)))
        clean_dwell = max(0, int(dwell_sec or 0))
        clean_img_idx = max(0, int(img_index or 0))
        clean_total_imgs = max(0, int(total_imgs or 0))
        clean_page_num = max(0, int(page_num or 0))
        clean_total_pages = max(0, int(total_pages or 0))
        clean_mode = str(reading_mode or "").strip().lower()[:24]
        clean_reason = str(reason or "tick").strip().lower()
        clean_cover = str(cover_url or "").strip()
        is_open_or_exit = clean_reason in ("open", "close", "unload", "nav")
        now_iso = _utc_iso()

        history_recorded = False
        chapter_marked_read = False
        highest_updated = False
        bookmark_updated = False
        sync_needed = False

        with self._lock:
            ss, ser = self._ensure_site_and_canonical_series_locked(parsed)
            sid = str(ser["id"])
            if clean_cover.startswith(("http://", "https://")) and not ser.get("cover_url"):
                ser["cover_url"] = clean_cover
                ser["updated_at"] = now_iso

            if not self._is_tracked_locked(sid) and parsed["is_chapter"]:
                tracked_sid = self._find_tracked_series_locked(parsed, sid, sites)
                if tracked_sid:
                    # Ricollega l'indirizzo del sito alla serie che stai seguendo
                    ss["series_id"] = tracked_sid
                    ss["updated_at"] = now_iso
                    sid = tracked_sid
                    ser = self._store["series"][sid]
            lib = self._store["library"].get(sid)
            is_tracked = bool(isinstance(lib, dict) and not lib.get("deleted_at") and lib.get("tracked", True))

            # In cronologia anche il capitolo su cui chiudi il reader, anche se ci resti pochi secondi
            if manga_history_enabled and (
                clean_dwell >= hist_delay or (parsed["is_chapter"] and clean_reason in ("close", "unload"))
            ):
                entry = {
                    "url": parsed["url"],
                    "site_id": parsed["site_id"],
                    "site_name": parsed["site_name"],
                    "series_id": sid,
                    "series_title": ser["title"],
                    "chapter_text": parsed["chapter_text"],
                    "chapter_num": parsed["chapter_num"],
                    "img_index": clean_img_idx,
                    "total_imgs": clean_total_imgs,
                    "scroll_ratio": round(clean_scroll, 4),
                    "page_num": clean_page_num,
                    "total_pages": clean_total_pages,
                    "reading_mode": clean_mode,
                    "ratio": round(clean_ratio, 4),
                    "visited_at": now_iso,
                }
                self._store["history"] = [h for h in self._store["history"] if not _same_url(h.get("url"), parsed["url"])]
                self._store["history"].insert(0, entry)
                self._store["history"] = self._store["history"][:_HISTORY_MAX_ITEMS]
                history_recorded = True

            if parsed["is_chapter"]:
                rp_map = self._store.setdefault("resume_points", {})
                # Un 'open'/'close' senza posizione non deve azzerare il punto di ripresa già salvato
                old_rp = rp_map.get(parsed["url"])
                keep_rp = bool(
                    is_open_or_exit and clean_img_idx == 0 and clean_scroll <= 0.0 and clean_page_num <= 1
                    and isinstance(old_rp, dict)
                    and (old_rp.get("img_index") or old_rp.get("scroll_ratio") or int(old_rp.get("page_num") or 0) > 1)
                )
                new_rp = {
                    "url": parsed["url"],
                    "series_id": sid,
                    "site_id": parsed["site_id"],
                    "chapter_text": parsed["chapter_text"],
                    "chapter_num": parsed["chapter_num"],
                    "img_index": clean_img_idx,
                    "total_imgs": clean_total_imgs,
                    "scroll_ratio": round(clean_scroll, 4),
                    "page_num": clean_page_num,
                    "total_pages": clean_total_pages,
                    "reading_mode": clean_mode,
                    "ratio": round(clean_ratio, 4),
                    "updated_at": now_iso,
                }
                rp_map[parsed["url"]] = old_rp if keep_rp else new_rp
                if len(rp_map) > 500:
                    oldest = sorted(rp_map.items(), key=lambda kv: str((kv[1] or {}).get("updated_at") or ""))[:100]
                    for k_old, _ in oldest:
                        rp_map.pop(k_old, None)

                last_r_map = self._store.setdefault("last_read", {})
                # 'nav' riguarda la pagina appena lasciata: non deve sovrascrivere il capitolo aperto adesso
                prev_last = last_r_map.get(sid)
                skip_last_read = bool(
                    clean_reason == "nav" and isinstance(prev_last, dict) and not _same_url(prev_last.get("url"), parsed["url"])
                )
                if not skip_last_read:
                    last_r_map[sid] = {
                        "url": parsed["url"],
                        "site_id": parsed["site_id"],
                        "site_name": parsed["site_name"],
                        "chapter_text": parsed["chapter_text"],
                        "chapter_num": parsed["chapter_num"],
                        "img_index": clean_img_idx,
                        "total_imgs": clean_total_imgs,
                        "scroll_ratio": round(clean_scroll, 4),
                        "page_num": clean_page_num,
                        "total_pages": clean_total_pages,
                        "reading_mode": clean_mode,
                        "ratio": round(clean_ratio, 4),
                        "updated_at": now_iso,
                    }

                existing_prog = self._store["progress"].get(sid)
                if isinstance(existing_prog, dict):
                    ch_pos = existing_prog.setdefault("chapter_positions", {})
                    ch_pos[parsed["url"]] = clean_img_idx

                norm_ser_title = normalize_manga_title(ser.get("title") or parsed.get("series_title") or "")
                cur_base_slug = re.sub(r"-[0-9a-f]{6,10}$", "", str(parsed.get("series_slug") or ""), flags=re.I)
                for bm in self._store["chapter_bookmarks"].values():
                    if not isinstance(bm, dict) or bm.get("deleted_at"):
                        continue
                    if _same_url(bm.get("url"), parsed["url"]):
                        bm["img_index"] = clean_img_idx
                        bm["scroll_ratio"] = round(clean_scroll, 4)
                        bm["page_num"] = clean_page_num
                        bm["total_pages"] = clean_total_pages
                        bm["reading_mode"] = clean_mode
                        bm["updated_at"] = now_iso
                        bookmark_updated = True
                        continue

                    same_series = bm.get("series_id") == sid
                    if not same_series and norm_ser_title:
                        bm_norm = normalize_manga_title(bm.get("series_title") or bm.get("title") or "")
                        if bm_norm and bm_norm == norm_ser_title:
                            same_series = True
                    if not same_series and cur_base_slug and bm.get("url") and bm.get("site_id") == parsed["site_id"]:
                        bm_parsed = parse_manga_url(str(bm.get("url") or ""), sites=sites, page_title=str(bm.get("title") or ""))
                        bm_base_slug = re.sub(r"-[0-9a-f]{6,10}$", "", str(bm_parsed.get("series_slug") or ""), flags=re.I)
                        if bm_base_slug and bm_base_slug == cur_base_slug:
                            same_series = True

                    if same_series:
                        bm_num = float(bm.get("chapter_num", -9999.0))
                        new_num = float(parsed["chapter_num"])
                        if new_num >= 0 and new_num >= bm_num:
                            bm["url"] = parsed["url"]
                            bm["site_id"] = parsed["site_id"]
                            bm["site_name"] = parsed["site_name"]
                            bm["series_id"] = sid
                            bm["series_title"] = ser["title"]
                            bm["chapter_text"] = parsed["chapter_text"] or bm.get("chapter_text") or ""
                            bm["chapter_num"] = new_num
                            bm["img_index"] = clean_img_idx
                            bm["scroll_ratio"] = round(clean_scroll, 4)
                            bm["page_num"] = clean_page_num
                            bm["total_pages"] = clean_total_pages
                            bm["reading_mode"] = clean_mode
                            bm["title"] = f"{ser['title']} \u00b7 Cap. {parsed['chapter_text'] or '?'}"
                            bm["updated_at"] = now_iso
                            bookmark_updated = True

            reached_read_threshold = parsed["is_chapter"] and clean_ratio >= min_ratio and clean_dwell >= min_dwell
            immediate_chapter_update = parsed["is_chapter"] and is_open_or_exit and is_tracked and auto_track
            if reached_read_threshold:
                chapter_marked_read = True

            if parsed["is_chapter"] and is_tracked and auto_track:
                prev = self._store["progress"].get(sid) if isinstance(self._store["progress"].get(sid), dict) else None
                prev_num = float(prev.get("chapter_num", -9999.0)) if prev else -9999.0
                prev_ratio = float(prev.get("ratio", 0.0)) if prev else 0.0
                prev_img = int(prev.get("img_index", 0) or 0) if prev else 0
                new_num = float(parsed["chapter_num"])
                ch_positions = dict((prev or {}).get("chapter_positions") or {})
                ch_positions[parsed["url"]] = clean_img_idx

                should_advance = (
                    prev is None
                    or new_num > prev_num
                    or (new_num == prev_num and (clean_ratio > prev_ratio or clean_img_idx > prev_img or is_open_or_exit))
                )
                if should_advance:
                    self._store["progress"][sid] = {
                        "series_id": sid,
                        "site_series_id": ss["id"],
                        "site_id": parsed["site_id"],
                        "url": parsed["url"],
                        "chapter_text": parsed["chapter_text"],
                        "chapter_num": new_num,
                        "img_index": clean_img_idx,
                        "scroll_ratio": round(clean_scroll, 4),
                        "page_num": clean_page_num,
                        "total_pages": clean_total_pages,
                        "reading_mode": clean_mode,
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

            if history_recorded or parsed["is_chapter"] or highest_updated or bookmark_updated or clean_cover:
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
            "bookmark_updated": bookmark_updated,
            "series_tracked": is_tracked,
            "series_title": str(ser.get("title") or ""),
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
        """Salva/aggiorna o rimuove una serie nella libreria Manga tracked.
        Se chiamata mentre sei su una pagina capitolo, registra subito anche il capitolo corrente."""
        now_iso = _utc_iso()
        parsed_opt: Optional[Dict[str, Any]] = None
        with self._lock:
            if series_id and series_id in self._store["series"]:
                sid = series_id
            elif url:
                parsed = parse_manga_url(url, page_title=title)
                parsed_opt = parsed
                clean_passed = re.sub(r"\s*(?:chapter|cap\.?|capitolo|ch\.?)\s*\d+.*$", "", str(title or ""), flags=re.I)
                clean_passed = re.sub(r"\s*[-–|•]\s*(?:comix\.(?:to|li)|comix|asura\s*scans?|asura\s*comic|mangaunion).*$", "", clean_passed, flags=re.I).strip()
                clean_passed = re.sub(r"^(?=[a-z0-9]*\d)[a-z0-9]{4,7}\s+", "", clean_passed, flags=re.I).strip()
                if clean_passed and not parsed["series_slug"]:
                    parsed["series_title"] = clean_passed
                    parsed["series_slug"] = re.sub(r"\s+", "-", normalize_manga_title(clean_passed))[:80]
                sites = load_manga_sites_registry()
                ss, ser = self._ensure_site_and_canonical_series_locked(parsed)
                sid = str(ser["id"])
                if not self._is_tracked_locked(sid):
                    tracked_sid = self._find_tracked_series_locked(parsed, sid, sites)
                    if tracked_sid:
                        ss["series_id"] = tracked_sid
                        ss["updated_at"] = now_iso
                        sid = tracked_sid
            else:
                raise ValueError("Specifica url o series_id")

            if tracked:
                prev_lib = self._store["library"].get(sid) if isinstance(self._store["library"].get(sid), dict) else {}
                self._store["library"][sid] = {
                    **prev_lib,
                    "series_id": sid,
                    "status": str(status or prev_lib.get("status") or "reading"),
                    "tracked": True,
                    "updated_at": now_iso,
                    "deleted_at": None,
                }
                if parsed_opt and parsed_opt.get("is_chapter") and float(parsed_opt.get("chapter_num", -1.0)) >= 0:
                    cnum = float(parsed_opt["chapter_num"])
                    ct = str(parsed_opt["chapter_text"])
                    prev_p = self._store["progress"].get(sid) if isinstance(self._store["progress"].get(sid), dict) else None
                    if prev_p is None or cnum >= float(prev_p.get("chapter_num", -1.0)):
                        self._store["progress"][sid] = {
                            "series_id": sid,
                            "site_series_id": f"{parsed_opt['site_id']}:{parsed_opt['series_slug']}",
                            "site_id": parsed_opt["site_id"],
                            "url": parsed_opt["url"],
                            "chapter_text": ct,
                            "chapter_num": cnum,
                            "img_index": 0,
                            "ratio": 0.0,
                            "read_at": now_iso,
                            "updated_at": now_iso,
                            "deleted_at": None,
                        }
                    self._store.setdefault("last_read", {})[sid] = {
                        "url": parsed_opt["url"],
                        "site_id": parsed_opt["site_id"],
                        "site_name": parsed_opt["site_name"],
                        "chapter_text": ct,
                        "chapter_num": cnum,
                        "img_index": 0,
                        "updated_at": now_iso,
                    }
            else:
                existing = self._store["library"].get(sid) or {"series_id": sid, "status": "reading"}
                existing["tracked"] = False
                existing["updated_at"] = now_iso
                existing["deleted_at"] = now_iso
                self._store["library"][sid] = existing
                # Smetti anche le eventuali voci doppie della stessa serie create in passato
                while parsed_opt:
                    dup = self._find_tracked_series_locked(parsed_opt, sid, sites)
                    if not dup:
                        break
                    self._store["library"][dup].update(tracked=False, updated_at=now_iso, deleted_at=now_iso)
            self._save_store_locked()

        self._notify_sync()
        return {"ok": True, "series_id": sid, "tracked": tracked}

    def get_page_status(self, url: str, title: str = "") -> Dict[str, Any]:
        """Stato (sola lettura) della pagina aperta: serie canonica, seguita, capitolo salvato."""
        clean_url = normalize_manga_url(url)
        out: Dict[str, Any] = {"ok": True, "series_id": "", "tracked": False, "bookmarked": False, "bookmark_id": None}
        if not clean_url.startswith(("http://", "https://")):
            return out
        sites = load_manga_sites_registry()
        parsed = parse_manga_url(clean_url, sites=sites, page_title=title)
        with self._lock:
            slug = parsed["series_slug"]
            base = series_base_slug(slug)
            cands = [
                str(ss.get("series_id") or "") for ss in self._store["site_series"].values()
                if isinstance(ss, dict) and ss.get("site_id") == parsed["site_id"] and base
                and series_base_slug(str(ss.get("slug") or "")) == base
            ]
            exact = self._store["site_series"].get(f"{parsed['site_id']}:{slug}")
            if isinstance(exact, dict):
                cands.insert(0, str(exact.get("series_id") or ""))
            sid = next((c for c in cands if self._is_tracked_locked(c)), "")
            if not sid and slug:
                sid = self._find_tracked_series_locked(parsed, cands[0] if cands else "", sites)
            out["tracked"] = bool(sid)
            out["series_id"] = sid or (cands[0] if cands else "")
            for bm_id, bm in self._store["chapter_bookmarks"].items():
                if isinstance(bm, dict) and not bm.get("deleted_at") and _same_url(bm.get("url"), clean_url):
                    out["bookmarked"] = True
                    out["bookmark_id"] = bm_id
                    break
        return out

    def remove_bookmark_by_url(self, url: str) -> Dict[str, Any]:
        now_iso = _utc_iso()
        removed = ""
        with self._lock:
            for bm_id, bm in self._store["chapter_bookmarks"].items():
                if isinstance(bm, dict) and not bm.get("deleted_at") and _same_url(bm.get("url"), url):
                    bm["deleted_at"] = now_iso
                    bm["updated_at"] = now_iso
                    removed = bm_id
            if removed:
                self._save_store_locked()
        return {"ok": True, "removed": bool(removed), "id": removed}

    def save_chapter_bookmark(
        self,
        *,
        url: str,
        title: str = "",
        chapter_text: str = "",
        img_index: int = 0,
        scroll_ratio: float = 0.0,
        page_num: int = 0,
        total_pages: int = 0,
        reading_mode: str = "",
    ) -> Dict[str, Any]:
        """Salva un capitolo di qualsiasi sito nei segnalibri globali Manga di SCENA,
        ereditando automaticamente la posizione esatta corrente (img_index, scroll_ratio, page_num, reading_mode)."""
        clean_url = normalize_manga_url(url)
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
            rp = self._store.get("resume_points", {}).get(clean_url) or {}
            eff_img = max(0, int(img_index or 0)) or int(rp.get("img_index") or 0)
            eff_scroll = float(scroll_ratio or 0.0) or float(rp.get("scroll_ratio") or 0.0)
            eff_page = max(0, int(page_num or 0)) or int(rp.get("page_num") or 0)
            eff_total_pages = max(0, int(total_pages or 0)) or int(rp.get("total_pages") or 0)
            eff_mode = str(reading_mode or "").strip().lower() or str(rp.get("reading_mode") or "")

            rec = {
                "id": bm_id,
                "url": clean_url,
                "site_id": parsed["site_id"],
                "site_name": parsed["site_name"],
                "series_id": ser["id"],
                "series_title": ser["title"],
                "chapter_text": parsed["chapter_text"] or "Capitolo",
                "chapter_num": parsed["chapter_num"],
                "img_index": eff_img,
                "scroll_ratio": round(eff_scroll, 4),
                "page_num": eff_page,
                "total_pages": eff_total_pages,
                "reading_mode": eff_mode,
                "title": f"{ser['title']} · Cap. {parsed['chapter_text']}" if parsed["chapter_text"] else ser["title"],
                "created_at": now_iso,
                "updated_at": now_iso,
                "deleted_at": None,
            }
            self._store["chapter_bookmarks"][bm_id] = rec
            self._save_store_locked()
        return {"ok": True, "bookmark": rec}

    def clear_history(self) -> Dict[str, Any]:
        with self._lock:
            cleared = len(self._store.get("history") or [])
            self._store["history"] = []
            self._save_store_locked()
        return {"ok": True, "cleared": cleared, "history": []}

    def remove_history_item(self, url: str) -> Dict[str, Any]:
        target = str(url or "").strip()
        with self._lock:
            before = len(self._store.get("history") or [])
            self._store["history"] = [h for h in (self._store.get("history") or []) if not _same_url(h.get("url"), target)]
            removed = len(self._store["history"]) < before
            if removed:
                self._save_store_locked()
        return {"ok": True, "removed": removed, "history": copy.deepcopy(self._store["history"])}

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

    def set_series_status(
        self,
        *,
        series_id: str,
        publication_status: Optional[str] = None,
        preferred_lang: Optional[str] = None,
        notify_enabled: Optional[bool] = None,
    ) -> Dict[str, Any]:
        """Aggiorna stato serie (ongoing/completed/hiatus), modalita fonte (auto/it/en/all) e notifiche."""
        sid = str(series_id or "").strip()
        if not sid:
            raise ValueError("series_id obbligatorio")
        now_iso = _utc_iso()
        with self._lock:
            lib = self._store["library"].get(sid)
            if not isinstance(lib, dict):
                raise ValueError(f"Serie non trovata in libreria: {sid}")
            ser = self._store["series"].get(sid)
            if publication_status is not None:
                ps = str(publication_status).strip().lower()
                if ps not in ("ongoing", "completed", "hiatus", "unknown"):
                    raise ValueError(f"publication_status non valido: {ps}")
                lib["publication_status"] = ps
                lib["publication_status_manual"] = True
                if isinstance(ser, dict):
                    ser["publication_status"] = ps
                    ser["updated_at"] = now_iso
                if notify_enabled is None:
                    lib["notify_enabled"] = ps != "completed"
            if preferred_lang is not None:
                pl = str(preferred_lang).strip().lower()
                if pl not in ("auto", "all", "it", "en"):
                    pl = "auto"
                lib["preferred_lang"] = pl
            if notify_enabled is not None:
                lib["notify_enabled"] = bool(notify_enabled)
            lib["updated_at"] = now_iso
            self._save_store_locked()
        self._notify_sync()
        return {"ok": True, "series_id": sid, "library": copy.deepcopy(lib)}

    def _ensure_check_sync_primitives(self) -> None:
        if not hasattr(self, "_single_flight_lock"):
            self._single_flight_lock = threading.Lock()
        if not hasattr(self, "_bg_fail_streak"):
            self._bg_fail_streak = 0

    def start_background_checker(self) -> None:
        """Avvia thread background con jitter, backoff esponenziale, single-flight e recupero all'avvio."""
        self._ensure_check_sync_primitives()
        if getattr(self, "_bg_thread", None) is not None and self._bg_thread.is_alive():
            return
        self._bg_stop_ev = threading.Event()
        self._bg_thread = threading.Thread(target=self._bg_release_loop, name="scena-manga-releases", daemon=True)
        self._bg_thread.start()

    def stop_background_checker(self) -> None:
        ev = getattr(self, "_bg_stop_ev", None)
        if ev is not None:
            ev.set()

    def _bg_release_loop(self) -> None:
        import random

        ev = getattr(self, "_bg_stop_ev", None)
        if ev is None:
            return
        cfg = load_local_config()
        if bool(cfg.get("manga_check_on_startup", True)) and bool(cfg.get("manga_notify_new_chapters", True)):
            if ev.wait(timeout=20.0 + random.uniform(0.0, 10.0)):
                return
            try:
                res = self.check_new_chapters()
                self._bg_fail_streak = 0 if res.get("ok") else min(4, self._bg_fail_streak + 1)
            except Exception:
                self._bg_fail_streak = min(4, self._bg_fail_streak + 1)

        while not ev.is_set():
            cfg = load_local_config()
            base_min = max(15, int(cfg.get("manga_notify_interval_min") or 60))
            backoff_mult = 2 ** min(3, int(getattr(self, "_bg_fail_streak", 0)))
            wait_sec = base_min * 60.0 * backoff_mult + random.uniform(0.0, 45.0)
            if ev.wait(timeout=wait_sec):
                break
            if not bool(cfg.get("manga_notify_new_chapters", True)):
                continue
            try:
                res = self.check_new_chapters()
                self._bg_fail_streak = 0 if res.get("ok") else min(4, self._bg_fail_streak + 1)
            except Exception:
                self._bg_fail_streak = min(4, self._bg_fail_streak + 1)

    def ingest_feed_html(self, source: str, html: str) -> Dict[str, Any]:
        """Endpoint POST /api/v1/manga/ingest-feed: usa lo stesso parser sia da Python sia da Electron persist:scena-manga."""
        src = str(source or "mangaunion").strip().lower()
        if src != "mangaunion":
            raise ValueError(f"Sorgente feed non supportata: {src}")
        return self.check_new_chapters(scope="it", mangaunion_html=str(html or ""))

    def set_series_progress(self, series_id: str, chapter: Any) -> Dict[str, Any]:
        """Imposta a mano il capitolo a cui sei arrivato (anche all'indietro). Aggiorna progresso e ultimo letto."""
        sid = str(series_id or "").strip()
        if not sid:
            raise ValueError("series_id obbligatorio")
        ch_text, ch_num = normalize_chapter_key(chapter)
        if ch_num < 0:
            raise ValueError("Numero di capitolo non valido")
        now_iso = _utc_iso()
        cfg = load_local_config()
        sites = load_manga_sites_registry(cfg)
        with self._lock:
            lib = self._store["library"].get(sid)
            if not isinstance(lib, dict) or lib.get("deleted_at"):
                raise ValueError("Serie non trovata in libreria")
            prev_raw = self._store["progress"].get(sid)
            prev = prev_raw if isinstance(prev_raw, dict) else {}
            last_r = self._store.setdefault("last_read", {}).get(sid)
            last_r = last_r if isinstance(last_r, dict) else {}
            rel = self._store.setdefault("release_checks", {}).get(sid)
            rel = rel if isinstance(rel, dict) else {}

            # Indirizzo del capitolo scelto: dai capitoli rilevati, dalla cronologia o dai punti di ripresa
            target_url = ""
            det = rel.get("detected_chapters") if isinstance(rel.get("detected_chapters"), dict) else {}
            for _ck, ci in det.items():
                if isinstance(ci, dict) and float(ci.get("chapter_num", -1.0)) == ch_num and ci.get("url"):
                    cand = str(ci["url"])
                    if "mangaupdates." not in cand:
                        target_url = cand
                        break
            if not target_url:
                pool = [h.get("url") for h in self._store.get("history", []) if isinstance(h, dict) and h.get("series_id") == sid]
                pool += [
                    rp.get("url")
                    for rp in self._store.get("resume_points", {}).values()
                    if isinstance(rp, dict) and rp.get("series_id") == sid
                ]
                for u in pool:
                    if not u:
                        continue
                    pu = parse_manga_url(str(u), sites=sites)
                    if pu.get("is_chapter") and float(pu.get("chapter_num", -1.0)) == ch_num:
                        target_url = str(u)
                        break
            keep_url = str(prev.get("url") or last_r.get("url") or "")
            same_ch = float(prev.get("chapter_num", -1.0)) == ch_num
            new_url = target_url or (keep_url if same_ch else "")
            if not new_url:
                ss_url = next(
                    (
                        str(ss.get("url") or "")
                        for ss in self._store["site_series"].values()
                        if isinstance(ss, dict) and ss.get("series_id") == sid and ss.get("url")
                    ),
                    "",
                )
                new_url = ss_url or keep_url

            new_site_id = str(prev.get("site_id") or "")
            if new_url:
                try:
                    pu2 = parse_manga_url(new_url, sites=sites)
                    new_site_id = str(pu2.get("site_id") or new_site_id)
                except Exception:
                    pass

            self._store["progress"][sid] = {
                **prev,
                "series_id": sid,
                "site_id": new_site_id,
                "url": new_url,
                "chapter_text": ch_text,
                "chapter_num": ch_num,
                "img_index": int(prev.get("img_index") or 0) if same_ch else 0,
                "ratio": float(prev.get("ratio") or 0.0) if same_ch else 1.0,
                "read_at": now_iso,
                "updated_at": now_iso,
                "deleted_at": None,
            }
            last_same = float(last_r.get("chapter_num", -1.0)) == ch_num
            self._store["last_read"][sid] = {
                **last_r,
                "url": new_url,
                "chapter_text": ch_text,
                "chapter_num": ch_num,
                "img_index": int(last_r.get("img_index") or 0) if last_same else 0,
                "updated_at": now_iso,
            }
            latest_num = float(rel.get("latest_chapter_num") or -1.0)
            if rel and latest_num >= 0 and ch_num >= latest_num:
                rel["last_notified_num"] = latest_num
                rel["check_state"] = "up_to_date"
                self._store["release_checks"][sid] = rel
            self._save_store_locked()
        self._notify_sync()
        return {"ok": True, "series_id": sid, "chapter_text": ch_text, "overview": self.get_overview()}

    def mark_series_as_read(self, series_id: str) -> Dict[str, Any]:
        """Segna tutti i capitoli rilevati come letti portando progress/last_read a max(esistente, latest_num)."""
        sid = str(series_id or "").strip()
        if not sid:
            raise ValueError("series_id obbligatorio")
        now_iso = _utc_iso()
        with self._lock:
            rel = self._store.get("release_checks", {}).get(sid) or {}
            latest_num = float(rel.get("latest_chapter_num") or -1.0)
            latest_txt = str(rel.get("latest_chapter_text") or "")
            latest_url = str(rel.get("latest_chapter_url") or "")
            if latest_num >= 0:
                prev = self._store["progress"].get(sid) if isinstance(self._store["progress"].get(sid), dict) else None
                prev_num = float((prev or {}).get("chapter_num", -1.0))
                if latest_num >= prev_num:
                    self._store["progress"][sid] = {
                        **(prev or {}),
                        "series_id": sid,
                        "url": latest_url or str((prev or {}).get("url") or ""),
                        "chapter_text": latest_txt or normalize_chapter_key(latest_num)[0],
                        "chapter_num": latest_num,
                        "read_at": now_iso,
                        "updated_at": now_iso,
                        "deleted_at": None,
                    }
                last_r = self._store.setdefault("last_read", {}).get(sid) or {}
                if latest_num >= float(last_r.get("chapter_num", -1.0)):
                    self._store["last_read"][sid] = {
                        **last_r,
                        "url": latest_url or str(last_r.get("url") or ""),
                        "chapter_text": latest_txt or normalize_chapter_key(latest_num)[0],
                        "chapter_num": latest_num,
                        "updated_at": now_iso,
                    }
                rel["last_notified_num"] = latest_num
                rel["check_state"] = "up_to_date"
                self._store.setdefault("release_checks", {})[sid] = rel
                self._save_store_locked()
        self._notify_sync()
        return {"ok": True, "series_id": sid, "overview": self.get_overview()}

    def confirm_mangaupdates_match(self, series_id: str, mu_id: str, title: str = "", cover_url: str = "") -> Dict[str, Any]:
        """Conferma manualmente un mu_id tra i candidati MangaUpdates e aggiorna subito il controllo della serie."""
        sid = str(series_id or "").strip()
        mid = str(mu_id or "").strip()
        if not sid or not mid:
            raise ValueError("series_id e mu_id obbligatori")
        now_iso = _utc_iso()
        with self._lock:
            ser = self._store["series"].get(sid)
            if not isinstance(ser, dict):
                raise ValueError(f"Serie non trovata: {sid}")
            ser["mu_id"] = mid
            ser["mu_match_confidence"] = "confirmed"
            if title.strip() and not ser.get("title"):
                ser["title"] = title.strip()
            if cover_url.strip() and not ser.get("cover_url"):
                ser["cover_url"] = cover_url.strip()
            ser["updated_at"] = now_iso
            rel = self._store.setdefault("release_checks", {}).get(sid) or {}
            rel["match_confidence"] = "confirmed"
            rel["mu_candidates"] = []
            self._store["release_checks"][sid] = rel
            self._save_store_locked()
        return self.check_new_chapters(series_id=sid, scope="global")

    def _resolve_effective_provider(self, lib: Dict[str, Any], linked_sites: List[Dict[str, Any]], last_r: Any, prog: Any, default_mode: str) -> str:
        """Decide il provider della serie SENZA mai mescolare contatori ITA e MU."""
        override = str(lib.get("preferred_lang") or "auto").strip().lower()
        mode = default_mode if override in ("", "auto") else override
        reading_site = str((last_r or {}).get("site_id") or (prog or {}).get("site_id") or (linked_sites[0].get("site_id") if linked_sites else "") or "").lower()
        has_mu_site = any(str(ss.get("site_id") or "") == "mangaunion" for ss in linked_sites)

        if mode == "it":
            return "mangaunion"
        if mode == "en":
            return "mangaupdates"
        if reading_site == "mangaunion" or (not reading_site and has_mu_site):
            return "mangaunion"
        return "mangaupdates"

    def check_new_chapters(self, series_id: str = "", scope: str = "all", mangaunion_html: str = "") -> Dict[str, Any]:
        """Controllo nuovi capitoli single-flight con 2 provider (MangaUnionFeedProvider + MangaUpdatesProvider)."""
        self._ensure_check_sync_primitives()
        if not self._single_flight_lock.acquire(blocking=False):
            ov = self.get_overview()
            return {"ok": True, "busy": True, "checked": 0, "updated": 0, "new_chapters_count": ov["new_chapters_count"], "overview": ov}

        try:
            cfg = load_local_config()
            default_mode = str(cfg.get("manga_default_check_mode") or "auto").strip().lower()
            target_sid = str(series_id or "").strip()
            clean_scope = str(scope or "all").strip().lower()

            with self._lock:
                candidates: List[Dict[str, Any]] = []
                known_feed_urls = set((self._store.get("mangaunion_feed_log") or {}).keys())
                for sid, lib in self._store["library"].items():
                    if not isinstance(lib, dict) or lib.get("deleted_at") or not lib.get("tracked", True):
                        continue
                    if target_sid and sid != target_sid:
                        continue
                    pub_st = str(lib.get("publication_status") or "ongoing").lower()
                    if not target_sid and pub_st == "completed":
                        continue
                    ser = copy.deepcopy(self._store["series"].get(sid) or {"id": sid, "title": sid})
                    linked = [copy.deepcopy(ss) for ss in self._store["site_series"].values() if isinstance(ss, dict) and ss.get("series_id") == sid]
                    last_r = copy.deepcopy(self._store.get("last_read", {}).get(sid))
                    prog = copy.deepcopy(self._store["progress"].get(sid))
                    prev_rel = copy.deepcopy(self._store.get("release_checks", {}).get(sid) or {})
                    provider = self._resolve_effective_provider(lib, linked, last_r, prog, default_mode)
                    if clean_scope == "it" and provider != "mangaunion":
                        continue
                    if clean_scope == "global" and provider != "mangaupdates":
                        continue
                    candidates.append({
                        "sid": sid, "series": ser, "lib": copy.deepcopy(lib),
                        "site_series": linked, "last_read": last_r, "progress": prog,
                        "prev_rel": prev_rel, "provider": provider,
                    })

            now_iso = _utc_iso()
            mu_it_provider = MangaUnionFeedProvider(self._http)
            mu_global_provider = MangaUpdatesProvider(self._http)

            need_mu_feed = bool(mangaunion_html) or any(c["provider"] == "mangaunion" for c in candidates)
            feed_res: Dict[str, Any] = {"status": "ok", "entries": [], "error": ""}
            if need_mu_feed:
                feed_res = mu_it_provider.fetch_recent_entries(
                    known_urls=known_feed_urls,
                    html_override=mangaunion_html,
                    max_pages=5,
                )
                if feed_res["status"] == "ok" and feed_res["entries"]:
                    with self._lock:
                        flog = self._store.setdefault("mangaunion_feed_log", {})
                        for en in feed_res["entries"]:
                            flog[en["chapter_url"]] = {**en, "seen_at": now_iso}
                        if len(flog) > 2000:
                            oldest_keys = sorted(flog.keys(), key=lambda k: str((flog.get(k) or {}).get("seen_at") or ""))[:400]
                            for ok_k in oldest_keys:
                                flog.pop(ok_k, None)

            with self._lock:
                all_logged = list((self._store.get("mangaunion_feed_log") or {}).values())
            feed_by_slug: Dict[str, List[Dict[str, Any]]] = {}
            feed_by_title: Dict[str, List[Dict[str, Any]]] = {}
            for item in all_logged:
                if not isinstance(item, dict):
                    continue
                if item.get("series_slug"):
                    feed_by_slug.setdefault(str(item["series_slug"]).lower(), []).append(item)
                if item.get("norm_title"):
                    feed_by_title.setdefault(str(item["norm_title"]), []).append(item)

            checked = 0
            updated_series: List[str] = []

            for c in candidates:
                sid = c["sid"]
                ser = c["series"]
                prev_rel = c["prev_rel"]
                title = str(ser.get("title") or sid)
                norm_t = normalize_manga_title(title)
                is_first_baseline = not bool(prev_rel.get("baseline_set"))

                new_rel = dict(prev_rel)
                new_rel["checked_at"] = now_iso
                det_map = dict(prev_rel.get("detected_chapters") or {})
                detected_pub_status = ""
                discovered_mu_id: Optional[str] = None
                discovered_mu_conf: str = ""
                discovered_cover_url: str = ""

                if c["provider"] == "mangaunion":
                    new_rel["source_scope"] = "local"
                    new_rel["latest_chapter_source"] = "MangaUnion"
                    new_rel["latest_chapter_lang"] = "it"
                    if feed_res["status"] in ("needs_verification", "source_error"):
                        new_rel["check_state"] = feed_res["status"]
                        new_rel["error_message"] = str(feed_res.get("error") or "")
                    else:
                        matched: List[Dict[str, Any]] = []
                        mu_ss = next((ss for ss in c["site_series"] if str(ss.get("site_id") or "") == "mangaunion"), None)
                        if mu_ss and mu_ss.get("slug"):
                            matched.extend(feed_by_slug.get(str(mu_ss["slug"]).lower()) or [])
                        if not matched and norm_t:
                            matched.extend(feed_by_title.get(norm_t) or [])

                        prev_max = float(prev_rel.get("latest_chapter_num") or -1.0)
                        feed_max = max((float(x.get("chapter_num") or -1.0) for x in matched), default=-1.0)
                        if mu_ss and mu_ss.get("url") and (is_first_baseline or feed_max > prev_max):
                            sp = mu_it_provider.probe_series_page(str(mu_ss["url"]))
                            if sp["status"] == "ok":
                                matched.extend(sp["chapters"])
                                if sp.get("publication_status"):
                                    detected_pub_status = str(sp["publication_status"])
                                if sp.get("cover_url"):
                                    discovered_cover_url = str(sp["cover_url"])
                            elif sp["status"] == "needs_verification" and not matched:
                                new_rel["check_state"] = "needs_verification"
                                new_rel["error_message"] = str(sp.get("error") or "")

                        for it in matched:
                            ck = str(it.get("chapter_key") or "")
                            cn = float(it.get("chapter_num", -1.0))
                            if ck and cn >= 0:
                                det_map[ck] = {"chapter_num": cn, "url": str(it.get("chapter_url") or ""), "seen_at": now_iso}

                        if det_map:
                            best_ck, best_obj = max(det_map.items(), key=lambda kv: float((kv[1] or {}).get("chapter_num", -1.0)))
                            new_rel["detected_chapters"] = det_map
                            new_rel["latest_chapter_text"] = best_ck
                            new_rel["latest_chapter_num"] = float(best_obj.get("chapter_num", -1.0))
                            new_rel["latest_chapter_url"] = str(best_obj.get("url") or new_rel.get("latest_chapter_url") or "")
                            new_rel["check_state"] = "ok"
                            new_rel["error_message"] = ""
                            updated_series.append(sid)
                        elif new_rel.get("check_state") != "needs_verification":
                            new_rel["check_state"] = "up_to_date"
                            new_rel["error_message"] = ""
                else:
                    new_rel["source_scope"] = "global"
                    new_rel["latest_chapter_source"] = "MangaUpdates"
                    new_rel["latest_chapter_lang"] = "global"
                    mu_res = mu_global_provider.check_series(
                        title,
                        ser.get("mu_id"),
                        match_confidence=str(ser.get("mu_match_confidence") or prev_rel.get("match_confidence") or ""),
                    )
                    st = str(mu_res.get("status") or "source_error")
                    if st == "ok":
                        for ch in mu_res.get("chapters") or []:
                            ck = str(ch.get("chapter_key") or "")
                            cn = float(ch.get("chapter_num", -1.0))
                            if ck and cn >= 0:
                                det_map[ck] = {"chapter_num": cn, "url": str(ch.get("chapter_url") or mu_res.get("url") or ""), "seen_at": now_iso}
                        if det_map:
                            new_rel["detected_chapters"] = det_map
                        if float(mu_res.get("latest_num", -1.0)) >= 0:
                            new_rel["latest_chapter_text"] = str(mu_res.get("latest_key") or "")
                            new_rel["latest_chapter_num"] = float(mu_res.get("latest_num"))
                            new_rel["latest_chapter_url"] = str(mu_res.get("url") or "")
                        new_rel["check_state"] = "ok"
                        new_rel["error_message"] = ""
                        new_rel["match_confidence"] = str(mu_res.get("confidence") or "exact")
                        new_rel["mu_candidates"] = []
                        if mu_res.get("publication_status"):
                            detected_pub_status = str(mu_res["publication_status"])
                        if mu_res.get("mu_id"):
                            discovered_mu_id = str(mu_res["mu_id"])
                            discovered_mu_conf = str(mu_res.get("confidence") or "exact")
                        if mu_res.get("cover_url"):
                            discovered_cover_url = str(mu_res["cover_url"])
                        updated_series.append(sid)
                    elif st == "match_uncertain":
                        new_rel["check_state"] = "match_uncertain"
                        new_rel["match_confidence"] = "uncertain"
                        new_rel["mu_candidates"] = list(mu_res.get("candidates") or [])
                        new_rel["error_message"] = str(mu_res.get("error") or "")
                    else:
                        new_rel["check_state"] = "source_error"
                        new_rel["error_message"] = str(mu_res.get("error") or "Errore MangaUpdates")

                if is_first_baseline and new_rel.get("check_state") in ("ok", "up_to_date"):
                    new_rel["baseline_set"] = True
                    if float(new_rel.get("latest_chapter_num") or -1.0) >= 0:
                        new_rel["last_notified_num"] = float(new_rel["latest_chapter_num"])

                checked += 1
                with self._lock:
                    self._store.setdefault("release_checks", {})[sid] = new_rel
                    if discovered_mu_id and discovered_mu_conf in ("exact", "confirmed"):
                        cur_ser = self._store["series"].get(sid)
                        if isinstance(cur_ser, dict):
                            cur_ser["mu_id"] = discovered_mu_id
                            cur_ser["mu_match_confidence"] = discovered_mu_conf
                    if discovered_cover_url:
                        cur_ser = self._store["series"].get(sid)
                        if isinstance(cur_ser, dict) and not cur_ser.get("cover_url"):
                            cur_ser["cover_url"] = discovered_cover_url
                    if detected_pub_status:
                        new_rel["publication_status"] = detected_pub_status
                        cur_lib = self._store["library"].get(sid)
                        if isinstance(cur_lib, dict) and not cur_lib.get("publication_status_manual"):
                            cur_lib["publication_status"] = detected_pub_status
                        cur_ser = self._store["series"].get(sid)
                        if isinstance(cur_ser, dict):
                            cur_ser["publication_status"] = detected_pub_status

            with self._lock:
                self._store["last_release_check_at"] = now_iso
                self._save_store_locked()

            ov = self.get_overview()
            return {
                "ok": True,
                "busy": False,
                "checked": checked,
                "updated": len(updated_series),
                "new_chapters_count": ov["new_chapters_count"],
                "overview": ov,
            }
        finally:
            self._single_flight_lock.release()













































