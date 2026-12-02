"""Multi-sport Team & Athlete Hub data service (ESPN Public API + TheSportsDB).

Provides real, up-to-date team/athlete search, crests, club metadata,
season standings/records, match history (past results & upcoming fixtures),
current squad/roster, and season statistics across all major sports.
"""

from __future__ import annotations

import re
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, Tuple

import requests

from transfermarkt_service import TransfermarktService

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)

HUB_SPORTS: List[Tuple[str, str]] = [
    ("all", "Tutti gli Sport"),
    ("soccer", "Calcio"),
    ("basketball", "Basket"),
    ("tennis", "Tennis"),
    ("football", "Football USA"),
    ("hockey", "Hockey"),
    ("baseball", "Baseball"),
    ("motorsport", "Motorsport / F1"),
    ("rugby", "Rugby"),
    ("volleyball", "Pallavolo"),
    ("handball", "Pallamano"),
    ("cricket", "Cricket"),
    ("mma", "MMA / Boxe"),
    ("other", "Altri Sport"),
]

_SPORT_LABEL_IT: Dict[str, str] = {
    "soccer": "Calcio",
    "football": "Football USA",
    "american football": "Football USA",
    "basketball": "Basket",
    "tennis": "Tennis",
    "hockey": "Hockey",
    "ice hockey": "Hockey",
    "baseball": "Baseball",
    "racing": "Motorsport",
    "motorsport": "Motorsport",
    "rugby": "Rugby",
    "rugby-league": "Rugby",
    "cricket": "Cricket",
    "volleyball": "Pallavolo",
    "handball": "Pallamano",
    "mma": "MMA / UFC",
    "fighting": "Boxe / MMA",
    "boxing": "Boxe",
    "golf": "Golf",
    "cycling": "Ciclismo",
}

_ESPN_SPORT_MATCH: Dict[str, Tuple[str, ...]] = {
    "soccer": ("soccer",),
    "basketball": ("basketball",),
    "tennis": ("tennis",),
    "football": ("football",),
    "hockey": ("hockey",),
    "baseball": ("baseball",),
    "motorsport": ("racing", "motorsport"),
    "rugby": ("rugby", "rugby-league"),
    "cricket": ("cricket",),
    "mma": ("mma", "boxing", "fighting"),
}

_TSDB_SPORT_MATCH: Dict[str, Tuple[str, ...]] = {
    "soccer": ("soccer",),
    "basketball": ("basketball",),
    "tennis": ("tennis",),
    "football": ("american football",),
    "hockey": ("ice hockey",),
    "baseball": ("baseball",),
    "motorsport": ("motorsport",),
    "rugby": ("rugby",),
    "volleyball": ("volleyball",),
    "handball": ("handball",),
    "cricket": ("cricket",),
    "mma": ("fighting", "mma", "boxing"),
}

_INDIVIDUAL_SPORTS = {"tennis", "mma", "golf", "boxing", "fighting"}

_QUERY_ALIASES: Dict[str, str] = {
    "roma": "AS Roma",
    "lazio": "SS Lazio",
    "napoli": "SSC Napoli",
    "psg": "Paris Saint-Germain",
    "juve": "Juventus",
    "inter": "Inter Milan",
    "milan": "AC Milan",
    "barca": "Barcelona",
    "man utd": "Manchester United",
    "man united": "Manchester United",
    "man city": "Manchester City",
    "spurs": "Tottenham",
    "bayern monaco": "Bayern Munich",
    "real": "Real Madrid",
    "lakers": "Los Angeles Lakers",
    "celtics": "Boston Celtics",
    "warriors": "Golden State Warriors",
    "bulls": "Chicago Bulls",
    "knicks": "New York Knicks",
    "ferrari": "Scuderia Ferrari",
}

_POS_TRANSLATIONS: Dict[str, Tuple[str, int]] = {
    "goalkeeper": ("Portieri", 0),
    "g": ("Portieri", 0),
    "gk": ("Portieri", 0),
    "defender": ("Difensori", 1),
    "d": ("Difensori", 1),
    "df": ("Difensori", 1),
    "midfielder": ("Centrocampisti", 2),
    "m": ("Centrocampisti", 2),
    "mf": ("Centrocampisti", 2),
    "forward": ("Attaccanti", 3),
    "striker": ("Attaccanti", 3),
    "f": ("Attaccanti", 3),
    "fw": ("Attaccanti", 3),
    "point guard": ("Playmaker / Guardie", 0),
    "shooting guard": ("Playmaker / Guardie", 0),
    "guard": ("Guardie", 0),
    "small forward": ("Ali", 1),
    "power forward": ("Ali", 1),
    "center": ("Centri", 2),
}

_STAT_LABELS_IT: Dict[str, str] = {
    "gamesplayed": "Partite Giocate",
    "wins": "Vittorie",
    "ties": "Pareggi",
    "draws": "Pareggi",
    "losses": "Sconfitte",
    "points": "Punti",
    "pointsfor": "Gol / Punti Fatti",
    "pointsagainst": "Gol / Punti Subiti",
    "pointdifferential": "Differenza Reti / Punti",
    "winpercent": "% Vittorie",
    "homewins": "Vittorie in Casa",
    "hometies": "Pareggi in Casa",
    "homelosses": "Sconfitte in Casa",
    "homepointsfor": "Gol Fatti (Casa)",
    "homepointsagainst": "Gol Subiti (Casa)",
    "awaywins": "Vittorie Trasferta",
    "awayties": "Pareggi Trasferta",
    "awaylosses": "Sconfitte Trasferta",
    "awaypointsfor": "Gol Fatti (Trasf.)",
    "awaypointsagainst": "Gol Subiti (Trasf.)",
    "streak": "Striscia",
    "rank": "Posizione",
    "avgpointsfor": "Media Punti Fatti",
    "avgpointsagainst": "Media Punti Subiti",
}


def _norm(s: Any) -> str:
    txt = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", " ", txt).strip()


def _fmt_iso_date(iso_str: str) -> Tuple[str, str]:
    raw = str(iso_str or "").strip()
    if not raw:
        return "", ""
    try:
        clean = raw.replace("Z", "+00:00")
        dt = datetime.fromisoformat(clean)
        return dt.strftime("%d/%m/%Y"), dt.strftime("%H:%M")
    except Exception:
        m = re.match(r"^(\d{4})-(\d{2})-(\d{2})", raw)
        if m:
            return f"{m.group(3)}/{m.group(2)}/{m.group(1)}", ""
        return raw[:10], ""


def _fmt_num(val: Any) -> str:
    if val is None or val == "":
        return "-"
    if isinstance(val, bool):
        return "Sì" if val else "No"
    if isinstance(val, float):
        if abs(val - round(val)) < 1e-6:
            return str(int(round(val)))
        return f"{val:.2f}"
    return str(val)


def _sport_to_it(raw_sport: str) -> str:
    s = str(raw_sport or "").strip().lower()
    return _SPORT_LABEL_IT.get(s) or (raw_sport.title() if raw_sport else "Sport")


def _extract_score_str(score_obj: Any) -> str:
    if score_obj is None:
        return ""
    if isinstance(score_obj, dict):
        dv = score_obj.get("displayValue")
        if dv is not None and str(dv).strip() != "":
            return str(dv).strip()
        val = score_obj.get("value")
        if val is not None:
            return _fmt_num(val)
        return ""
    return str(score_obj).strip()


class TeamHubService:
    """Fetches real team & athlete search results and full profiles across all sports."""

    def __init__(
        self,
        local_logo_resolver: Optional[Callable[..., Optional[str]]] = None,
        cache_ttl_sec: float = 300.0,
    ) -> None:
        self.local_logo_resolver = local_logo_resolver
        self.cache_ttl_sec = float(cache_ttl_sec)
        self._cache: Dict[str, Tuple[float, Any]] = {}
        self._pool = ThreadPoolExecutor(max_workers=8, thread_name_prefix="vazn_hub")
        self.tm = TransfermarktService(cache_ttl_sec=cache_ttl_sec)

    def _new_session(self) -> requests.Session:
        s = requests.Session()
        s.headers.update({"User-Agent": USER_AGENT, "Accept": "application/json"})
        return s

    def _cache_get(self, key: str) -> Any:
        entry = self._cache.get(key)
        if entry and (time.time() - entry[0]) < self.cache_ttl_sec:
            return entry[1]
        return None

    def _cache_set(self, key: str, value: Any) -> Any:
        self._cache[key] = (time.time(), value)
        return value

    def _get_json(self, url: str, params: Optional[Dict[str, Any]] = None, timeout: float = 6.0) -> Optional[Dict[str, Any]]:
        try:
            r = self._new_session().get(url, params=params, timeout=timeout)
            if r.status_code == 200 and r.text:
                return r.json()
        except Exception:
            pass
        return None

    def _resolve_local_logo(self, name: str, sport_label: str, is_player: bool = False) -> Optional[str]:
        if not callable(self.local_logo_resolver) or not name:
            return None
        try:
            sec = "athletes" if is_player else "teams"
            return self.local_logo_resolver(sec, name, sport_name=sport_label)
        except Exception:
            return None

    # ------------------------------------------------------------------
    # 1. SEARCH TEAMS & ATHLETES (Transfermarkt.it for Football + ESPN/TSDB for all other sports)
    # ------------------------------------------------------------------
    def search_entities(
        self,
        query: str,
        sport_key: str = "all",
        limit: int = 18,
        entity_filter: str = "all",
    ) -> List[Dict[str, Any]]:
        q_raw = str(query or "").strip()
        if len(q_raw) < 2:
            return []
        q_exp = _QUERY_ALIASES.get(_norm(q_raw), q_raw)
        ck = f"search:{sport_key}:{entity_filter}:{_norm(q_exp)}:{limit}"
        cached = self._cache_get(ck)
        if cached is not None:
            return cached

        # 1) Calcio -> Transfermarkt.it primario (squadre + giocatori con foto e valore di mercato!)
        if sport_key == "soccer":
            tm_hits = self.tm.search(q_raw, entity_filter=entity_filter, limit=limit)
            if not tm_hits and _norm(q_exp) != _norm(q_raw):
                tm_hits = self.tm.search(q_exp, entity_filter=entity_filter, limit=limit)
            for h in tm_hits:
                if h.get("kind") == "tm_club" and not h.get("local_logo_path"):
                    h["local_logo_path"] = self._resolve_local_logo(h["name"], "Calcio", is_player=False)
            if tm_hits:
                return self._cache_set(ck, tm_hits[:limit])

        fut_tm = (
            self._pool.submit(self.tm.search, q_raw, entity_filter, 10)
            if sport_key == "all"
            else None
        )

        want_players = (entity_filter != "team") and (sport_key in _INDIVIDUAL_SPORTS or sport_key == "all" or entity_filter == "player")
        want_teams = (entity_filter != "player") and (sport_key not in ("tennis",))

        fut_espn_t = (
            self._pool.submit(
                self._get_json,
                "https://site.api.espn.com/apis/common/v3/search",
                {"query": q_exp, "limit": 16, "type": "team"},
            )
            if want_teams
            else None
        )
        fut_espn_p = (
            self._pool.submit(
                self._get_json,
                "https://site.api.espn.com/apis/common/v3/search",
                {"query": q_exp, "limit": 10, "type": "player"},
            )
            if want_players
            else None
        )
        fut_tsdb_t = (
            self._pool.submit(
                self._get_json,
                "https://www.thesportsdb.com/api/v1/json/123/searchteams.php",
                {"t": q_exp},
            )
            if want_teams
            else None
        )
        fut_tsdb_p = (
            self._pool.submit(
                self._get_json,
                "https://www.thesportsdb.com/api/v1/json/123/searchplayers.php",
                {"p": q_exp},
            )
            if want_players and sport_key != "all"
            else None
        )

        espn_teams_raw = ((fut_espn_t.result() if fut_espn_t else None) or {}).get("items") or []
        espn_players_raw = ((fut_espn_p.result() if fut_espn_p else None) or {}).get("items") or []
        tsdb_teams_raw = ((fut_tsdb_t.result() if fut_tsdb_t else None) or {}).get("teams") or []
        tsdb_players_raw = ((fut_tsdb_p.result() if fut_tsdb_p else None) or {}).get("player") or []

        results: List[Dict[str, Any]] = []
        by_key: Dict[Tuple[str, str], Dict[str, Any]] = {}

        def _sport_matches(raw_sp: str, source: str) -> bool:
            if sport_key == "all":
                return True
            sp_low = str(raw_sp or "").strip().lower()
            if sport_key == "other":
                known = set()
                for vals in (_ESPN_SPORT_MATCH if source == "espn" else _TSDB_SPORT_MATCH).values():
                    known.update(vals)
                return sp_low not in known
            allowed = (_ESPN_SPORT_MATCH if source == "espn" else _TSDB_SPORT_MATCH).get(sport_key, ())
            return any(a in sp_low for a in allowed)

        # ESPN teams
        for it in espn_teams_raw:
            sp = str(it.get("sport") or "").strip().lower()
            lg = str(it.get("league") or "").strip()
            tid = str(it.get("id") or "").strip()
            name = str(it.get("displayName") or it.get("name") or "").strip()
            if not name or not tid or not sp or not lg:
                continue
            if not _sport_matches(sp, "espn"):
                continue
            logos = it.get("logos") or []
            logo_url = str((logos[0] or {}).get("href") or "").strip() if logos else ""
            sp_label = _sport_to_it(sp)
            desc = str(it.get("description") or lg.upper()).strip()
            dedup = (_norm(name), sp_label.lower())
            rec = {
                "kind": "team",
                "name": name,
                "sport_raw": sp,
                "sport_label": sp_label,
                "league": desc,
                "espn_sport": sp,
                "espn_league": lg,
                "espn_id": tid,
                "tsdb_id": None,
                "tsdb_raw": None,
                "logo_url": logo_url,
                "local_logo_path": self._resolve_local_logo(name, sp_label, is_player=False),
            }
            if dedup not in by_key:
                by_key[dedup] = rec
                results.append(rec)

        # Merge / add TheSportsDB teams (covers Volleyball, Handball, F1 constructors, etc.)
        for tm in tsdb_teams_raw:
            sp = str(tm.get("strSport") or "").strip().lower()
            name = str(tm.get("strTeam") or "").strip()
            tid = str(tm.get("idTeam") or "").strip()
            if not name or not tid:
                continue
            if not _sport_matches(sp, "tsdb"):
                continue
            sp_label = _sport_to_it(sp)
            dedup = (_norm(name), sp_label.lower())
            # Also try matching existing ESPN entry by substring (e.g. "Roma" vs "AS Roma")
            matched_existing = by_key.get(dedup)
            if matched_existing is None:
                n_ts = _norm(name)
                for (ek, esp), erec in by_key.items():
                    if esp == sp_label.lower() and (n_ts == ek or n_ts in ek.split() or ek in n_ts.split()):
                        matched_existing = erec
                        break
            if matched_existing is not None:
                if not matched_existing.get("tsdb_id"):
                    matched_existing["tsdb_id"] = tid
                    matched_existing["tsdb_raw"] = tm
                if not matched_existing.get("logo_url"):
                    matched_existing["logo_url"] = str(tm.get("strBadge") or "").strip()
                continue
            rec = {
                "kind": "team",
                "name": name,
                "sport_raw": sp,
                "sport_label": sp_label,
                "league": str(tm.get("strLeague") or sp_label).strip(),
                "espn_sport": None,
                "espn_league": None,
                "espn_id": None,
                "tsdb_id": tid,
                "tsdb_raw": tm,
                "logo_url": str(tm.get("strBadge") or "").strip(),
                "local_logo_path": self._resolve_local_logo(name, sp_label, is_player=False),
            }
            by_key[dedup] = rec
            results.append(rec)

        # ESPN players (especially for Tennis, MMA, Boxing, or all-sports search)
        for it in espn_players_raw:
            sp = str(it.get("sport") or "").strip().lower()
            lg = str(it.get("league") or "").strip()
            pid = str(it.get("id") or "").strip()
            name = str(it.get("displayName") or "").strip()
            if not name or not pid:
                continue
            if sport_key == "all" and sp not in _INDIVIDUAL_SPORTS:
                continue
            if not _sport_matches(sp, "espn"):
                continue
            hs = it.get("headshot") or {}
            fl = it.get("flag") or {}
            logo_url = str(hs.get("href") or fl.get("href") or "").strip()
            sp_label = _sport_to_it(sp)
            dedup = (_norm(name), sp_label.lower())
            if dedup in by_key:
                continue
            rec = {
                "kind": "player",
                "name": name,
                "sport_raw": sp,
                "sport_label": sp_label,
                "league": str(it.get("description") or lg.upper() or sp_label).strip(),
                "espn_sport": sp,
                "espn_league": lg,
                "espn_id": pid,
                "tsdb_id": None,
                "tsdb_raw": None,
                "logo_url": logo_url,
                "local_logo_path": self._resolve_local_logo(name, sp_label, is_player=True),
            }
            by_key[dedup] = rec
            results.append(rec)

        # TSDB players (fallback for individual sports)
        for pl in tsdb_players_raw:
            sp = str(pl.get("strSport") or "").strip().lower()
            name = str(pl.get("strPlayer") or "").strip()
            pid = str(pl.get("idPlayer") or "").strip()
            if not name or not pid or not _sport_matches(sp, "tsdb"):
                continue
            sp_label = _sport_to_it(sp)
            dedup = (_norm(name), sp_label.lower())
            if dedup in by_key:
                by_key[dedup]["tsdb_raw"] = by_key[dedup].get("tsdb_raw") or pl
                continue
            rec = {
                "kind": "player",
                "name": name,
                "sport_raw": sp,
                "sport_label": sp_label,
                "league": str(pl.get("strNationality") or sp_label).strip(),
                "espn_sport": None,
                "espn_league": None,
                "espn_id": None,
                "tsdb_id": pid,
                "tsdb_raw": pl,
                "logo_url": str(pl.get("strCutout") or pl.get("strThumb") or "").strip(),
                "local_logo_path": self._resolve_local_logo(name, sp_label, is_player=True),
            }
            by_key[dedup] = rec
            results.append(rec)

        # Rank: top-tier main team match first (avoid ranking Women/U21 ahead unless explicitly queried)
        qn = _norm(q_raw)
        qen = _norm(q_exp)
        want_women = any(w in qn for w in ("women", "femmin", "wnba", "wchampions"))
        _TOP_LEAGUES = {"ita.1", "eng.1", "esp.1", "ger.1", "fra.1", "uefa.champions", "nba", "nfl", "nhl", "mlb", "atp"}

        def _strip_prefix(s: str) -> str:
            return re.sub(r"^(as|ac|fc|cf|ss|ssc|sc|cd|ud|rc)\s+", "", s).strip()

        def _rank(r: Dict[str, Any]) -> Tuple[int, int, int, int, int, str]:
            rn = _norm(r["name"])
            rns = _strip_prefix(rn)
            elg = str(r.get("espn_league") or "").lower()
            lg_low = str(r.get("league") or "").lower()
            is_women = any(k in elg or k in lg_low for k in ("wchampions", "women", "nwsl", "wnba", ".w."))
            women_pen = 0 if (want_women or not is_women) else 1
            exact = 0 if (rn in (qn, qen) or rns in (qn, _strip_prefix(qen))) else (
                1 if (rn.startswith(qn) or rn.startswith(qen) or rns.startswith(qn)) else 2
            )
            top_lg = 0 if elg in _TOP_LEAGUES else 1
            has_espn = 0 if r.get("espn_id") else 1
            has_logo = 0 if (r.get("local_logo_path") or r.get("logo_url")) else 1
            return (women_pen, exact, top_lg, has_espn, has_logo, rn)

        results.sort(key=_rank)

        # In modalità "Tutti gli Sport", integra i risultati calcio da Transfermarkt.it (evitando doppioni ESPN soccer)
        tm_all = (fut_tm.result() if fut_tm else None) or []
        if tm_all:
            for h in tm_all:
                if h.get("kind") == "tm_club" and not h.get("local_logo_path"):
                    h["local_logo_path"] = self._resolve_local_logo(h["name"], "Calcio", is_player=False)
            non_soccer = [r for r in results if str(r.get("sport_label") or "").lower() != "calcio"]
            merged: List[Dict[str, Any]] = []
            # Metti prima Transfermarkt se la query ha un match forte su club/giocatore calcio, altrimenti alterna
            qn_low = _norm(q_raw)
            tm_strong = any(
                qn_low in _norm(h["name"]) or _norm(h["name"]) in qn_low
                for h in tm_all[:3]
            )
            if tm_strong or not non_soccer:
                merged.extend(tm_all)
                merged.extend(non_soccer)
            else:
                merged.extend(non_soccer)
                merged.extend(tm_all)
            results = merged

        return self._cache_set(ck, results[:limit])

    # ------------------------------------------------------------------
    # 2. FULL TEAM / ATHLETE PROFILE
    # ------------------------------------------------------------------
    def fetch_entity_profile(self, item: Dict[str, Any]) -> Dict[str, Any]:
        kind = str(item.get("kind") or "team")
        if kind == "tm_club":
            prof = self.tm.fetch_club_profile(str(item.get("tm_id") or ""), str(item.get("tm_slug") or "club"))
            if not prof.get("local_logo_path"):
                prof["local_logo_path"] = self._resolve_local_logo(prof.get("name") or "", "Calcio", is_player=False)
            return prof
        if kind == "tm_player":
            return self.tm.fetch_player_profile(str(item.get("tm_id") or ""), str(item.get("tm_slug") or "player"))

        ck = f"profile:{kind}:{item.get('espn_sport')}:{item.get('espn_league')}:{item.get('espn_id')}:{item.get('tsdb_id')}:{_norm(item.get('name'))}"
        cached = self._cache_get(ck)
        if cached is not None:
            return cached

        if kind == "player":
            prof = self._fetch_player_profile(item)
        else:
            prof = self._fetch_team_profile(item)
        return self._cache_set(ck, prof)

    def _fetch_team_profile(self, item: Dict[str, Any]) -> Dict[str, Any]:
        name = str(item.get("name") or "Squadra").strip()
        sp = item.get("espn_sport")
        lg = item.get("espn_league")
        eid = item.get("espn_id")
        tsdb_raw = item.get("tsdb_raw")
        tsdb_id = item.get("tsdb_id")

        futs: Dict[str, Any] = {}
        if sp and lg and eid:
            base = f"https://site.api.espn.com/apis/site/v2/sports/{sp}/{lg}/teams/{eid}"
            futs["espn_detail"] = self._pool.submit(self._get_json, base)
            futs["espn_roster"] = self._pool.submit(self._get_json, f"{base}/roster")
            futs["espn_sched"] = self._pool.submit(self._get_json, f"{base}/schedule")
            futs["espn_fixt"] = self._pool.submit(self._get_json, f"{base}/schedule", {"fixture": "true"})
            futs["espn_stats"] = self._pool.submit(self._get_json, f"{base}/statistics")

        if tsdb_raw is None:
            futs["tsdb_search"] = self._pool.submit(
                self._get_json,
                "https://www.thesportsdb.com/api/v1/json/123/searchteams.php",
                {"t": name},
            )
        elif tsdb_id and not (sp and lg and eid):
            futs["tsdb_last"] = self._pool.submit(
                self._get_json,
                "https://www.thesportsdb.com/api/v1/json/123/eventslast.php",
                {"id": tsdb_id},
            )
            futs["tsdb_next"] = self._pool.submit(
                self._get_json,
                "https://www.thesportsdb.com/api/v1/json/123/eventsnext.php",
                {"id": tsdb_id},
            )
            futs["tsdb_players"] = self._pool.submit(
                self._get_json,
                "https://www.thesportsdb.com/api/v1/json/123/lookup_all_players.php",
                {"id": tsdb_id},
            )

        res = {k: f.result() for k, f in futs.items()}

        # Match TSDB team metadata if searched
        if tsdb_raw is None and res.get("tsdb_search"):
            cands = (res["tsdb_search"] or {}).get("teams") or []
            n_target = _norm(name)
            sp_it = str(item.get("sport_label") or "").lower()
            for tm in cands:
                if _sport_to_it(tm.get("strSport") or "").lower() == sp_it:
                    tn = _norm(tm.get("strTeam"))
                    if tn == n_target or tn in n_target or n_target in tn:
                        tsdb_raw = tm
                        break
            if tsdb_raw is None and cands:
                for tm in cands:
                    if _sport_to_it(tm.get("strSport") or "").lower() == sp_it:
                        tsdb_raw = tm
                        break

        sources: List[str] = []
        espn_team = ((res.get("espn_detail") or {}).get("team")) or {}
        if espn_team:
            sources.append("ESPN")
        if tsdb_raw:
            sources.append("TheSportsDB")

        # Core metadata
        disp_name = str(espn_team.get("displayName") or (tsdb_raw or {}).get("strTeam") or name).strip()
        sport_label = str(item.get("sport_label") or _sport_to_it(sp or (tsdb_raw or {}).get("strSport") or "")).strip()
        league = str(
            (espn_team.get("defaultLeague") or {}).get("name")
            or (tsdb_raw or {}).get("strLeague")
            or item.get("league")
            or ""
        ).strip()
        standing = str(espn_team.get("standingSummary") or "").strip()
        stadium = str(
            (espn_team.get("franchise") or {}).get("venue", {}).get("fullName")
            or (tsdb_raw or {}).get("strStadium")
            or ""
        ).strip()
        founded = str((tsdb_raw or {}).get("intFormedYear") or "").strip()
        capacity = str((tsdb_raw or {}).get("intStadiumCapacity") or "").strip()
        country = str((tsdb_raw or {}).get("strCountry") or "").strip()
        bio = str(
            (tsdb_raw or {}).get("strDescriptionIT")
            or (tsdb_raw or {}).get("strDescriptionEN")
            or ""
        ).strip()

        espn_logos = espn_team.get("logos") or []
        logo_url = (
            str((espn_logos[0] or {}).get("href") or "").strip()
            if espn_logos
            else str((tsdb_raw or {}).get("strBadge") or item.get("logo_url") or "").strip()
        )
        local_logo = item.get("local_logo_path") or self._resolve_local_logo(disp_name, sport_label, is_player=False)

        # Record & Key KPI stats
        record_summary = ""
        key_stats: List[Tuple[str, str]] = []
        season_stats: List[Tuple[str, List[Tuple[str, str]]]] = []
        rec_items = (espn_team.get("record") or {}).get("items") or []
        if rec_items:
            primary_rec = rec_items[0]
            record_summary = str(primary_rec.get("summary") or "").strip()
            stat_map: Dict[str, Any] = {}
            for st in primary_rec.get("stats") or []:
                sn = str(st.get("name") or "").strip().lower()
                if sn:
                    stat_map[sn] = st.get("displayValue") if st.get("displayValue") not in (None, "") else st.get("value")

            if standing:
                key_stats.append(("Classifica", standing))
            if record_summary:
                key_stats.append(("Bilancio (V-P-S)", record_summary))
            for k_raw, lbl_it in (
                ("points", "Punti"),
                ("gamesplayed", "Partite Giocate"),
                ("wins", "Vittorie"),
                ("ties", "Pareggi"),
                ("losses", "Sconfitte"),
                ("pointsfor", "Gol / Punti Fatti"),
                ("pointsagainst", "Gol / Punti Subiti"),
                ("pointdifferential", "Differenza Reti"),
                ("winpercent", "% Vittorie"),
            ):
                if k_raw in stat_map and stat_map[k_raw] is not None:
                    val_s = _fmt_num(stat_map[k_raw])
                    if k_raw == "winpercent":
                        try:
                            fv = float(stat_map[k_raw])
                            val_s = f"{fv * 100:.1f}%" if fv <= 1.0 else f"{fv:.1f}%"
                        except Exception:
                            pass
                    key_stats.append((lbl_it, val_s))

            # Home / Away breakdown in season_stats
            rec_rows: List[Tuple[str, str]] = []
            for sn, sv in stat_map.items():
                lbl = _STAT_LABELS_IT.get(sn)
                if lbl and sv is not None:
                    rec_rows.append((lbl, _fmt_num(sv)))
            if rec_rows:
                season_stats.append(("Rendimento Stagionale", rec_rows))

        # Parse ESPN /statistics categories if present
        espn_stats_data = res.get("espn_stats") or {}
        stat_cats = (
            ((espn_stats_data.get("results") or {}).get("stats") or {}).get("categories")
            or ((espn_stats_data.get("splits") or {}).get("categories"))
            or []
        )
        for cat in stat_cats:
            cname = str(cat.get("displayName") or cat.get("name") or "Statistiche").strip()
            rows: List[Tuple[str, str]] = []
            for st in (cat.get("stats") or [])[:18]:
                slbl = str(st.get("displayName") or st.get("shortDisplayName") or st.get("name") or "").strip()
                sval = st.get("displayValue") if st.get("displayValue") not in (None, "") else _fmt_num(st.get("value"))
                if slbl and sval not in ("", "-"):
                    rows.append((slbl, str(sval)))
            if rows:
                season_stats.append((cname, rows))

        # Parse Roster (handles both flat athlete list [soccer/NBA] & position-grouped list [NFL/NHL/MLB])
        roster: List[Dict[str, Any]] = []
        raw_athletes = (res.get("espn_roster") or {}).get("athletes") or []
        flat_athletes: List[Tuple[str, Dict[str, Any]]] = []
        for entry in raw_athletes:
            if isinstance(entry, dict) and isinstance(entry.get("items"), list):
                grp_pos = str(entry.get("position") or "").strip()
                for sub in entry["items"]:
                    if isinstance(sub, dict):
                        flat_athletes.append((grp_pos, sub))
            elif isinstance(entry, dict):
                flat_athletes.append(("", entry))

        for grp_hint, ath in flat_athletes:
            aname = str(ath.get("displayName") or ath.get("fullName") or "").strip()
            if not aname:
                continue
            pos_obj = ath.get("position")
            if isinstance(pos_obj, dict):
                pos_raw = str(pos_obj.get("displayName") or pos_obj.get("name") or pos_obj.get("abbreviation") or grp_hint).strip()
            else:
                pos_raw = str(pos_obj or grp_hint).strip()
            pos_it, pos_ord = _POS_TRANSLATIONS.get(pos_raw.lower(), (pos_raw or "Giocatori", 4))
            jersey = str(ath.get("jersey") or "").strip()
            age = str(ath.get("age") or "").strip()
            height = str(ath.get("displayHeight") or "").strip()
            nat = str(ath.get("citizenship") or (ath.get("birthPlace") or {}).get("country") or "").strip()
            hs = ath.get("headshot")
            hs_url = str(hs.get("href") or "").strip() if isinstance(hs, dict) else ""
            roster.append({
                "name": aname,
                "jersey": jersey,
                "position": pos_raw or pos_it,
                "position_group": pos_it,
                "pos_order": pos_ord,
                "age": age,
                "height": height,
                "nationality": nat,
                "headshot_url": hs_url,
            })

        # Fallback TSDB players if ESPN roster is empty
        if not roster and res.get("tsdb_players"):
            for pl in (res["tsdb_players"] or {}).get("player") or []:
                aname = str(pl.get("strPlayer") or "").strip()
                if not aname:
                    continue
                pos_raw = str(pl.get("strPosition") or "Giocatore").strip()
                pos_it, pos_ord = _POS_TRANSLATIONS.get(pos_raw.lower(), (pos_raw, 4))
                roster.append({
                    "name": aname,
                    "jersey": str(pl.get("strNumber") or "").strip(),
                    "position": pos_raw,
                    "position_group": pos_it,
                    "pos_order": pos_ord,
                    "age": "",
                    "height": str(pl.get("strHeight") or "").strip(),
                    "nationality": str(pl.get("strNationality") or "").strip(),
                    "headshot_url": str(pl.get("strCutout") or pl.get("strThumb") or "").strip(),
                })

        roster.sort(key=lambda r: (r["pos_order"], int(r["jersey"]) if r["jersey"].isdigit() else 999, r["name"]))

        # Parse Schedule: Recent Matches + Upcoming Fixtures
        recent_matches: List[Dict[str, Any]] = []
        upcoming_matches: List[Dict[str, Any]] = []
        seen_ev_ids = set()

        def _ingest_espn_events(ev_list: List[Dict[str, Any]]) -> None:
            for ev in ev_list:
                ev_id = str(ev.get("id") or "")
                if ev_id and ev_id in seen_ev_ids:
                    continue
                if ev_id:
                    seen_ev_ids.add(ev_id)
                comps = ev.get("competitions") or []
                if not comps:
                    continue
                c0 = comps[0]
                competitors = c0.get("competitors") or []
                if len(competitors) < 2:
                    continue
                home_c = next((c for c in competitors if c.get("homeAway") == "home"), competitors[0])
                away_c = next((c for c in competitors if c.get("homeAway") == "away"), competitors[1])
                h_tm = home_c.get("team") or {}
                a_tm = away_c.get("team") or {}
                h_name = str(h_tm.get("displayName") or h_tm.get("shortDisplayName") or "Casa").strip()
                a_name = str(a_tm.get("displayName") or a_tm.get("shortDisplayName") or "Ospiti").strip()
                h_sc = _extract_score_str(home_c.get("score"))
                a_sc = _extract_score_str(away_c.get("score"))
                is_home = str(h_tm.get("id") or "") == str(eid or "") or _norm(h_name) == _norm(disp_name)
                completed = bool(((c0.get("status") or {}).get("type") or {}).get("completed"))
                date_str, time_str = _fmt_iso_date(str(ev.get("date") or ""))
                comp_name = str((ev.get("league") or {}).get("name") or (ev.get("season") or {}).get("displayName") or league).strip()
                sort_iso = str(ev.get("date") or "")

                if completed and h_sc != "" and a_sc != "":
                    my_c = home_c if is_home else away_c
                    opp_c = away_c if is_home else home_c
                    w_me = my_c.get("winner")
                    w_opp = opp_c.get("winner")
                    if w_me is True:
                        res_code = "W"
                    elif w_opp is True:
                        res_code = "L"
                    else:
                        try:
                            v1, v2 = float(h_sc), float(a_sc)
                            if v1 == v2:
                                res_code = "D"
                            elif (v1 > v2 and is_home) or (v2 > v1 and not is_home):
                                res_code = "W"
                            else:
                                res_code = "L"
                        except Exception:
                            res_code = "D"
                    recent_matches.append({
                        "date": date_str,
                        "time": time_str,
                        "sort_iso": sort_iso,
                        "competition": comp_name,
                        "home": h_name,
                        "away": a_name,
                        "home_score": h_sc,
                        "away_score": a_sc,
                        "result": res_code,
                        "is_home": is_home,
                    })
                else:
                    upcoming_matches.append({
                        "date": date_str,
                        "time": time_str,
                        "sort_iso": sort_iso,
                        "competition": comp_name,
                        "home": h_name,
                        "away": a_name,
                        "is_home": is_home,
                    })

        _ingest_espn_events((res.get("espn_sched") or {}).get("events") or [])
        _ingest_espn_events((res.get("espn_fixt") or {}).get("events") or [])

        # Fallback TSDB recent/upcoming matches if ESPN schedule unavailable
        if not recent_matches and res.get("tsdb_last"):
            for ev in (res["tsdb_last"] or {}).get("results") or []:
                h_name = str(ev.get("strHomeTeam") or "").strip()
                a_name = str(ev.get("strAwayTeam") or "").strip()
                h_sc = str(ev.get("intHomeScore") if ev.get("intHomeScore") is not None else "").strip()
                a_sc = str(ev.get("intAwayScore") if ev.get("intAwayScore") is not None else "").strip()
                is_home = _norm(h_name) == _norm(disp_name)
                date_str, _ = _fmt_iso_date(str(ev.get("dateEvent") or ""))
                res_code = ""
                if h_sc.isdigit() and a_sc.isdigit():
                    vi, va = int(h_sc), int(a_sc)
                    res_code = "D" if vi == va else ("W" if (vi > va and is_home) or (va > vi and not is_home) else "L")
                recent_matches.append({
                    "date": date_str,
                    "time": str(ev.get("strTime") or "")[:5],
                    "sort_iso": str(ev.get("dateEvent") or ""),
                    "competition": str(ev.get("strLeague") or league).strip(),
                    "home": h_name,
                    "away": a_name,
                    "home_score": h_sc,
                    "away_score": a_sc,
                    "result": res_code,
                    "is_home": is_home,
                })

        if not upcoming_matches and res.get("tsdb_next"):
            for ev in (res["tsdb_next"] or {}).get("events") or []:
                date_str, _ = _fmt_iso_date(str(ev.get("dateEvent") or ""))
                h_name = str(ev.get("strHomeTeam") or "").strip()
                a_name = str(ev.get("strAwayTeam") or "").strip()
                upcoming_matches.append({
                    "date": date_str,
                    "time": str(ev.get("strTime") or "")[:5],
                    "sort_iso": str(ev.get("dateEvent") or ""),
                    "competition": str(ev.get("strLeague") or league).strip(),
                    "home": h_name,
                    "away": a_name,
                    "is_home": _norm(h_name) == _norm(disp_name),
                })

        recent_matches.sort(key=lambda x: x.get("sort_iso") or "", reverse=True)
        upcoming_matches.sort(key=lambda x: x.get("sort_iso") or "")

        form = [m["result"] for m in recent_matches[:5] if m.get("result") in ("W", "D", "L")]

        return {
            "kind": "team",
            "name": disp_name,
            "sport_label": sport_label,
            "league": league,
            "country": country,
            "founded": founded,
            "stadium": stadium,
            "capacity": capacity,
            "standing": standing,
            "record_summary": record_summary,
            "logo_url": logo_url,
            "local_logo_path": local_logo,
            "bio": bio,
            "form": form,
            "key_stats": key_stats,
            "roster": roster,
            "recent_matches": recent_matches,
            "upcoming_matches": upcoming_matches[:20],
            "season_stats": season_stats,
            "sources": sources or ["Locale"],
        }

    def _fetch_player_profile(self, item: Dict[str, Any]) -> Dict[str, Any]:
        name = str(item.get("name") or "Atleta").strip()
        sp = item.get("espn_sport")
        lg = item.get("espn_league")
        pid = item.get("espn_id")
        tsdb_raw = item.get("tsdb_raw")

        futs: Dict[str, Any] = {}
        if sp and lg and pid:
            futs["espn_ov"] = self._pool.submit(
                self._get_json,
                f"https://site.web.api.espn.com/apis/common/v3/sports/{sp}/{lg}/athletes/{pid}/overview",
            )
            futs["espn_ath"] = self._pool.submit(
                self._get_json,
                f"https://site.web.api.espn.com/apis/common/v3/sports/{sp}/{lg}/athletes/{pid}",
            )
        if tsdb_raw is None:
            futs["tsdb_p"] = self._pool.submit(
                self._get_json,
                "https://www.thesportsdb.com/api/v1/json/123/searchplayers.php",
                {"p": name},
            )

        res = {k: f.result() for k, f in futs.items()}
        if tsdb_raw is None and res.get("tsdb_p"):
            plrs = (res["tsdb_p"] or {}).get("player") or []
            if plrs:
                tsdb_raw = plrs[0]

        ath = ((res.get("espn_ath") or {}).get("athlete")) or {}
        sources = []
        if ath:
            sources.append("ESPN")
        if tsdb_raw:
            sources.append("TheSportsDB")

        disp_name = str(ath.get("displayName") or (tsdb_raw or {}).get("strPlayer") or name).strip()
        sport_label = str(item.get("sport_label") or _sport_to_it(sp or (tsdb_raw or {}).get("strSport") or "")).strip()
        country = str((ath.get("birthPlace") or {}).get("country") or (tsdb_raw or {}).get("strNationality") or "").strip()
        bio = str((tsdb_raw or {}).get("strDescriptionIT") or (tsdb_raw or {}).get("strDescriptionEN") or "").strip()

        hs = ath.get("headshot")
        logo_url = (
            str(hs.get("href") or "").strip()
            if isinstance(hs, dict)
            else str((tsdb_raw or {}).get("strCutout") or (tsdb_raw or {}).get("strThumb") or item.get("logo_url") or "").strip()
        )
        local_logo = item.get("local_logo_path") or self._resolve_local_logo(disp_name, sport_label, is_player=True)

        key_stats: List[Tuple[str, str]] = []
        if ath.get("age"):
            key_stats.append(("Età", str(ath["age"])))
        if ath.get("displayHeight"):
            key_stats.append(("Altezza", str(ath["displayHeight"])))
        if ath.get("displayWeight"):
            key_stats.append(("Peso", str(ath["displayWeight"])))
        if country:
            key_stats.append(("Nazionalità", country))
        if (tsdb_raw or {}).get("dateBorn"):
            key_stats.append(("Data di nascita", str(tsdb_raw["dateBorn"])))
        if (tsdb_raw or {}).get("strTeam"):
            key_stats.append(("Team / Circuito", str(tsdb_raw["strTeam"])))

        season_stats: List[Tuple[str, List[Tuple[str, str]]]] = []
        ov = res.get("espn_ov") or {}
        st_block = ov.get("statistics") or {}
        st_names = st_block.get("displayNames") or st_block.get("names") or []
        st_splits = st_block.get("splits") or []
        if st_names and st_splits:
            rows = []
            vals = (st_splits[0] or {}).get("stats") or []
            for lbl, val in zip(st_names, vals):
                if lbl and val not in (None, ""):
                    rows.append((str(lbl), str(val)))
            if rows:
                season_stats.append((str((st_splits[0] or {}).get("displayName") or "Statistiche Stagione"), rows))

        return {
            "kind": "player",
            "name": disp_name,
            "sport_label": sport_label,
            "league": str(item.get("league") or sport_label).strip(),
            "country": country,
            "founded": "",
            "stadium": "",
            "capacity": "",
            "standing": "",
            "record_summary": "",
            "logo_url": logo_url,
            "local_logo_path": local_logo,
            "bio": bio,
            "form": [],
            "key_stats": key_stats,
            "roster": [],
            "recent_matches": [],
            "upcoming_matches": [],
            "season_stats": season_stats,
            "sources": sources or ["Locale"],
        }
