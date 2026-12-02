"""API-Sports unified adapter covering Basket(2), Rugby(8), NFL(9), AFL(10), Hockey(11), Volleyball(13), MMA(14), Handball(16)."""

from __future__ import annotations

import os
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import requests

from ..matcher import pick_best_candidate
from ..models import (
    MatchClock,
    MatchEvent,
    MatchStats,
    MatchStatsGroup,
    MatchStatsRow,
    SportDataProvider,
)


_APISPORTS_ENDPOINTS: Dict[int, Dict[str, str]] = {
    2: {"host": "https://v1.basketball.api-sports.io", "list": "/games", "label": "Basket"},
    8: {"host": "https://v1.rugby.api-sports.io", "list": "/games", "label": "Rugby"},
    9: {"host": "https://v1.american-football.api-sports.io", "list": "/games", "label": "Football USA"},
    10: {"host": "https://v1.afl.api-sports.io", "list": "/games", "label": "Aussie Rules"},
    11: {"host": "https://v1.hockey.api-sports.io", "list": "/games", "label": "Hockey"},
    13: {"host": "https://v1.volleyball.api-sports.io", "list": "/games", "label": "Pallavolo"},
    14: {"host": "https://v1.mma.api-sports.io", "list": "/fights", "label": "MMA"},
    16: {"host": "https://v1.handball.api-sports.io", "list": "/games", "label": "Pallamano"},
}

_EVENT_KEYWORD_MAP: Dict[int, List[tuple[str, str, int]]] = {
    2: [("3pt", "three_pointer", 2), ("three", "three_pointer", 2), ("timeout", "timeout", 1), ("technical", "technical_foul", 2), ("end", "period_end", 1)],
    8: [("try", "try", 3), ("conversion", "conversion", 2), ("penalty", "penalty", 2), ("yellow", "yellow_card", 2), ("red", "red_card", 3), ("sub", "substitution", 1)],
    9: [("touchdown", "touchdown", 3), ("field goal", "field_goal", 2), ("interception", "turnover", 2), ("fumble", "turnover", 2), ("sack", "sack", 2), ("challenge", "var", 2)],
    11: [("goal", "goal", 3), ("powerplay", "powerplay", 2), ("penalty", "penalty", 2), ("shootout", "shootout", 3)],
    13: [("set", "set_won", 2), ("timeout", "timeout", 1), ("challenge", "var", 2)],
    14: [("ko", "finish", 3), ("tko", "finish", 3), ("submission", "finish", 3), ("knockdown", "knockdown", 3), ("takedown", "takedown", 2), ("round", "period_start", 1)],
    16: [("goal", "goal", 3), ("2 min", "two_min", 2), ("red", "red_card", 3), ("7m", "penalty", 2), ("timeout", "timeout", 1)],
}


class ApiSportsProvider(SportDataProvider):
    """Official API-Sports dedicated endpoints reader (key via APISPORTS_KEY env var)."""

    name = "api_sports"
    official = True
    supported_sports = set(_APISPORTS_ENDPOINTS.keys())

    def __init__(self, session: Optional[requests.Session] = None, enabled: bool = True) -> None:
        super().__init__(enabled=enabled)
        self.session = session or requests.Session()
        self._last_game_by_key: Dict[str, Dict[str, Any]] = {}

    def _api_key(self) -> str:
        return (os.environ.get("APISPORTS_KEY") or os.environ.get("API_FOOTBALL_KEY") or "").strip()

    def _get(self, host: str, path: str, params: Dict[str, Any]) -> Dict[str, Any]:
        key = self._api_key()
        if not key:
            raise RuntimeError("APISPORTS_KEY non configurata nelle variabili d'ambiente")
        r = self.session.get(
            f"{host}{path}",
            params=params,
            headers={"x-apisports-key": key},
            timeout=(4, 8),
        )
        r.raise_for_status()
        return r.json()

    @staticmethod
    def _extract_names(g: Dict[str, Any]) -> tuple[str, str]:
        teams = g.get("teams") or {}
        if teams:
            return str((teams.get("home") or {}).get("name") or ""), str((teams.get("away") or {}).get("name") or "")
        fighters = g.get("fighters") or {}
        if fighters:
            return str((fighters.get("first") or {}).get("name") or ""), str((fighters.get("second") or {}).get("name") or "")
        return str(g.get("name") or ""), ""

    def getLiveMatch(self, match_ref: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        st = int(match_ref.get("sport_type", 0) or 0)
        ep = _APISPORTS_ENDPOINTS.get(st)
        if not ep:
            return None
        ms = int(match_ref.get("match_date_ms") or 0)
        date_str = datetime.fromtimestamp(ms / 1000.0, tz=timezone.utc).strftime("%Y-%m-%d") if ms > 0 else datetime.now(timezone.utc).strftime("%Y-%m-%d")
        data = self._get(ep["host"], ep["list"], {"date": date_str})
        cands = []
        for g in data.get("response") or []:
            gid = g.get("id")
            if not gid:
                continue
            h_name, a_name = self._extract_names(g)
            cands.append({
                "provider_match_id": str(gid),
                "home": h_name,
                "away": a_name,
                "start_ts": g.get("timestamp") or 0,
                "league_name": str((g.get("league") or {}).get("name") or ""),
                "_raw": g,
            })
        best = pick_best_candidate(match_ref, cands)
        if not best:
            return None
        cand, conf = best
        self._last_game_by_key[f"{st}:{cand['provider_match_id']}"] = cand["_raw"]
        return {"provider_match_id": cand["provider_match_id"], "confidence": conf, "raw": cand["_raw"]}

    def _fetch_game(self, st: int, pmid: Any) -> Dict[str, Any]:
        ep = _APISPORTS_ENDPOINTS.get(st)
        if not ep:
            return {}
        k = f"{st}:{pmid}"
        if k in self._last_game_by_key:
            return self._last_game_by_key[k]
        data = self._get(ep["host"], ep["list"], {"id": str(pmid)})
        resp = data.get("response") or []
        if resp and isinstance(resp[0], dict):
            self._last_game_by_key[k] = resp[0]
            return resp[0]
        return {}

    def getEvents(self, match_id: Any, **kwargs: Any) -> List[MatchEvent]:
        st = int(kwargs.get("sport_type") or 2)
        ep = _APISPORTS_ENDPOINTS.get(st)
        if not ep:
            return []
        raw_events: List[Dict[str, Any]] = []
        if st in (8, 9, 11):
            try:
                res = self._get(ep["host"], f"{ep['list']}/events", {"id" if st == 9 else "game": str(match_id)})
                raw_events = res.get("response") or []
            except Exception:
                raw_events = []

        rules = _EVENT_KEYWORD_MAP.get(st, [])
        out: List[MatchEvent] = []
        for idx, ev in enumerate(raw_events):
            txt = str(ev.get("comment") or ev.get("type") or ev.get("description") or "").strip()
            low = txt.lower()
            mapped_type = "other"
            imp = 1
            for kw, etype, eimp in rules:
                if kw in low:
                    mapped_type, imp = etype, eimp
                    break
            minute = ev.get("minute")
            out.append(
                MatchEvent(
                    id=f"aps_{st}_{match_id}_{idx}",
                    sport=st,
                    type=mapped_type,
                    matchClock=MatchClock(period=str(ev.get("period") or "full"), minute=int(minute) if str(minute).isdigit() else None),
                    team=None,
                    player=str((ev.get("player") or {}).get("name") or "") if isinstance(ev.get("player"), dict) else (ev.get("player") or None),
                    description=txt or mapped_type,
                    importance=imp,
                    providerSource=self.name,
                    raw=ev,
                )
            )
        return out

    def getStats(self, match_id: Any, **kwargs: Any) -> List[MatchStats]:
        st = int(kwargs.get("sport_type") or 2)
        g = self._fetch_game(st, match_id)
        if not g:
            return []
        scores = g.get("scores") or {}
        rows: List[MatchStatsRow] = []
        h_sc = scores.get("home") or {}
        a_sc = scores.get("away") or {}
        if isinstance(h_sc, dict) and isinstance(a_sc, dict):
            for k in sorted(set(h_sc.keys()) & set(a_sc.keys())):
                hv, av = h_sc.get(k), a_sc.get(k)
                if hv is None and av is None:
                    continue
                rows.append(MatchStatsRow(label=str(k).replace("_", " ").title(), home=hv, away=av))
        elif h_sc not in (None, "") or a_sc not in (None, ""):
            rows.append(MatchStatsRow(label="Punteggio", home=h_sc, away=a_sc))

        if not rows:
            return []
        return [
            MatchStats(
                period="full",
                groups=[MatchStatsGroup(title="Punteggi & Parziali", rows=rows)],
                providerSource=self.name,
            )
        ]

    def getLineups(self, match_id: Any, **kwargs: Any) -> Dict[str, Any]:
        return {"home": [], "away": []}
