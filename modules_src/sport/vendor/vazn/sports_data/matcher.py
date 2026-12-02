"""Fuzzy match linker (teams/players + date/time + competition), cache & manual override."""

from __future__ import annotations

import json
import os
import re
import threading
import unicodedata
from difflib import SequenceMatcher
from typing import Any, Dict, Iterable, List, Optional, Tuple


_CLUB_STOPWORDS = {
    "fc", "cf", "sc", "ac", "as", "ss", "us", "cd", "ud", "sd", "rc", "bk", "fk", "sk",
    "afc", "cfc", "club", "clube", "deportivo", "atletico", "real", "sporting", "calcio",
    "basket", "baloncesto", "hockey", "vc", "bc", "hc", "u21", "u23", "u20", "u19", "w", "women",
}

_NATION_ALIASES = {
    "italia": "italy",
    "inghilterra": "england",
    "spagna": "spain",
    "francia": "france",
    "germania": "germany",
    "portogallo": "portugal",
    "olanda": "netherlands",
    "paesi bassi": "netherlands",
    "belgio": "belgium",
    "svizzera": "switzerland",
    "brasile": "brazil",
    "stati uniti": "usa",
    "united states": "usa",
    "messico": "mexico",
    "croazia": "croatia",
    "polonia": "poland",
    "svezia": "sweden",
    "norvegia": "norway",
    "danimarca": "denmark",
    "scozia": "scotland",
    "galles": "wales",
    "irlanda": "ireland",
    "grecia": "greece",
    "turchia": "turkey",
    "ucraina": "ukraine",
    "giappone": "japan",
    "corea del sud": "south korea",
    "marocco": "morocco",
    "egitto": "egypt",
    "costa d avorio": "ivory coast",
    "sudafrica": "south africa",
    "cile": "chile",
}


def normalize_entity_name(name: str, strip_club_words: bool = True) -> str:
    if not name:
        return ""
    txt = unicodedata.normalize("NFKD", str(name))
    txt = "".join(ch for ch in txt if not unicodedata.combining(ch))
    txt = re.sub(r"[^a-zA-Z0-9]+", " ", txt.lower()).strip()
    if not txt:
        return ""
    if txt in _NATION_ALIASES:
        txt = _NATION_ALIASES[txt]
    if strip_club_words:
        tokens = [t for t in txt.split() if t not in _CLUB_STOPWORDS]
        if tokens:
            return " ".join(tokens)
    return " ".join(txt.split())


def name_similarity(a: str, b: str) -> float:
    na_raw = normalize_entity_name(a, strip_club_words=False)
    nb_raw = normalize_entity_name(b, strip_club_words=False)
    na = normalize_entity_name(a, strip_club_words=True)
    nb = normalize_entity_name(b, strip_club_words=True)
    if not na or not nb:
        return 0.0
    if na == nb or na_raw == nb_raw:
        return 1.0
    if na in nb or nb in na:
        shorter = min(len(na), len(nb))
        longer = max(len(na), len(nb))
        if shorter >= 4:
            return max(0.86, shorter / max(1, longer))
    ta = set(na.split())
    tb = set(nb.split())
    jacc = len(ta & tb) / max(1, len(ta | tb))
    seq = SequenceMatcher(None, na, nb).ratio()
    return max(seq, 0.45 * seq + 0.55 * jacc)


def score_match_candidate(
    app_match: Dict[str, Any],
    cand: Dict[str, Any],
    max_time_diff_sec: int = 12 * 3600,
) -> float:
    """Compute fuzzy match confidence [0..1] across teams/players, timestamp, and league."""
    app_home = (app_match.get("home") or {}).get("name") or app_match.get("event_title") or ""
    app_away = (app_match.get("away") or {}).get("name") or ""
    cand_home = cand.get("home_name") or cand.get("title") or ""
    cand_away = cand.get("away_name") or ""

    # Include multilingual alternatives if present on app_match
    home_variants = [app_home] + list((app_match.get("home") or {}).get("all_names") or [])
    away_variants = [app_away] + list((app_match.get("away") or {}).get("all_names") or [])

    if app_away and cand_away:
        h_sim = max((name_similarity(hv, cand_home) for hv in home_variants if hv), default=0.0)
        a_sim = max((name_similarity(av, cand_away) for av in away_variants if av), default=0.0)
        # Also allow occasional swapped home/away order at slightly lower score
        h_swap = max((name_similarity(hv, cand_away) for hv in home_variants if hv), default=0.0)
        a_swap = max((name_similarity(av, cand_home) for av in away_variants if av), default=0.0)
        straight = 0.5 * (h_sim + a_sim)
        swapped = 0.46 * (h_swap + a_swap)
        # Penalize heavily if only one side matches poorly
        if straight >= swapped:
            entity_score = straight if (min(h_sim, a_sim) >= 0.45) else straight * 0.55
        else:
            entity_score = swapped if (min(h_swap, a_swap) >= 0.55) else swapped * 0.55
    else:
        title_a = app_match.get("event_title") or app_home
        title_b = cand.get("title") or cand_home
        entity_score = name_similarity(title_a, title_b)

    # Timestamp proximity bonus/penalty
    app_ms = int(app_match.get("match_date_ms") or 0)
    cand_ts = float(cand.get("start_ts") or 0)
    time_score = 0.5
    if app_ms > 0 and cand_ts > 0:
        diff = abs((app_ms / 1000.0) - cand_ts)
        if diff > max_time_diff_sec:
            return 0.0
        if diff <= 1800:
            time_score = 1.0
        elif diff <= 7200:
            time_score = 0.85
        elif diff <= 21600:
            time_score = 0.65
        else:
            time_score = 0.4

    app_league = app_match.get("league_name") or ""
    cand_league = cand.get("league_name") or ""
    league_score = name_similarity(app_league, cand_league) if (app_league and cand_league) else 0.5

    return round(0.70 * entity_score + 0.20 * time_score + 0.10 * league_score, 4)


def pick_best_candidate(
    app_match: Dict[str, Any],
    candidates: Iterable[Dict[str, Any]],
    min_confidence: float = 0.68,
) -> Optional[Tuple[Dict[str, Any], float]]:
    best_cand = None
    best_score = 0.0
    for c in candidates:
        s = score_match_candidate(app_match, c)
        if s > best_score:
            best_score = s
            best_cand = c
    if best_cand is not None and best_score >= min_confidence:
        return best_cand, best_score
    return None


def detect_alt_sport_subtype(match: Dict[str, Any]) -> str:
    """Detect granular sub-sport for category 90 ('Altri')."""
    st = int(match.get("sport_type", 0) or 0)
    if st != 90:
        return ""
    hay = normalize_entity_name(
        f"{match.get('league_name', '')} {match.get('event_title', '')} "
        f"{(match.get('home') or {}).get('name', '')} {(match.get('away') or {}).get('name', '')}",
        strip_club_words=False,
    )
    rules = [
        ("chess", ("chess", "scacchi", "lichess", "fide", "grandmaster")),
        ("padel", ("padel", "premier padel", "dubai p1", "madrid p1", "major padel")),
        ("horse_racing", ("horse racing", "ippica", "derby", "turf", "races", "jockey", "cheltenham", "ascot")),
        ("golf", ("golf", "pga", "lpga", "annika", "dp world tour", "masters", "ryder cup", "schwab cup")),
        ("alpine_ski", ("ski", "sci", "slalom", "downhill", "giant slalom", "fis alpine")),
        ("figure_skating", ("figure skating", "pattinaggio di figura", "ice dance", "skate america", "isu grand prix")),
        ("speed_skating", ("speed skating", "pattinaggio di velocita", "short track")),
        ("open_water_swimming", ("oceanman", "open water", "nuoto", "swimming")),
        ("table_tennis", ("table tennis", "tennistavolo", "ping pong", "mltt", "wtt")),
    ]
    for sub, kws in rules:
        if any(k in hay for k in kws):
            return sub
    return "other_alt"


class MatchMappingStore:
    """Thread-safe persistent cache + manual override registry for stream->provider match IDs."""

    def __init__(self, file_path: str) -> None:
        self.file_path = file_path
        os.makedirs(os.path.dirname(file_path), exist_ok=True)
        self._lock = threading.Lock()
        self._data: Dict[str, Dict[str, Any]] = self._load()

    def _load(self) -> Dict[str, Dict[str, Any]]:
        if not os.path.isfile(self.file_path):
            return {}
        try:
            with open(self.file_path, "r", encoding="utf-8") as f:
                obj = json.load(f)
                return obj if isinstance(obj, dict) else {}
        except Exception:
            return {}

    def _save(self) -> None:
        tmp = f"{self.file_path}.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self._data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, self.file_path)

    def get_mapping(self, app_match_id: Any, provider_name: str) -> Optional[Dict[str, Any]]:
        key = str(app_match_id)
        with self._lock:
            entry = (self._data.get(key) or {}).get(provider_name)
            return dict(entry) if isinstance(entry, dict) else None

    def set_mapping(
        self,
        app_match_id: Any,
        provider_name: str,
        provider_match_id: Any,
        confidence: float = 1.0,
        manual_override: bool = False,
        note: str = "",
    ) -> Dict[str, Any]:
        import time

        key = str(app_match_id)
        rec = {
            "provider_match_id": str(provider_match_id),
            "confidence": float(confidence),
            "manual_override": bool(manual_override),
            "note": str(note or ""),
            "updated_at": time.time(),
        }
        with self._lock:
            existing = self._data.get(key, {}).get(provider_name)
            # Never overwrite an explicit manual override with automatic fuzzy matching
            if existing and existing.get("manual_override") and not manual_override:
                return dict(existing)
            self._data.setdefault(key, {})[provider_name] = rec
            self._save()
            return dict(rec)

    def delete_mapping(self, app_match_id: Any, provider_name: Optional[str] = None) -> bool:
        key = str(app_match_id)
        with self._lock:
            if key not in self._data:
                return False
            if provider_name:
                removed = provider_name in self._data[key]
                self._data[key].pop(provider_name, None)
                if not self._data[key]:
                    self._data.pop(key, None)
            else:
                self._data.pop(key, None)
                removed = True
            self._save()
            return removed

    def list_all(self) -> Dict[str, Dict[str, Any]]:
        with self._lock:
            return {k: dict(v) for k, v in self._data.items()}
