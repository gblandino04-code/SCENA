"""ESPN unofficial public JSON adapter (toggleable via providers.allow_unofficial)."""

from __future__ import annotations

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


_ESPN_PATHS: Dict[int, List[tuple[str, str]]] = {
    2: [("basketball", "nba"), ("basketball", "wnba"), ("basketball", "mens-college-basketball")],
    4: [("baseball", "mlb")],
    8: [("rugby", "int"), ("rugby-league", "nrl")],
    9: [("football", "nfl"), ("football", "college-football")],
    11: [("hockey", "nhl")],
}


class EspnProvider(SportDataProvider):
    """Unofficial ESPN public site API fallback for US leagues & Rugby."""

    name = "espn"
    official = False
    supported_sports = set(_ESPN_PATHS.keys())

    def __init__(self, session: Optional[requests.Session] = None, enabled: bool = True) -> None:
        super().__init__(enabled=enabled)
        self.session = session or requests.Session()
        self._league_cache: Dict[str, tuple[str, str]] = {}  # event_id -> (sport_slug, league_slug)

    def _get_json(self, url: str, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        r = self.session.get(
            url,
            params=params,
            headers={"User-Agent": "Mozilla/5.0 VAZN/1.0"},
            timeout=(4, 8),
        )
        r.raise_for_status()
        return r.json()

    def getLiveMatch(self, match_ref: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        st = int(match_ref.get("sport_type") or 0)
        paths = _ESPN_PATHS.get(st, [])
        if not paths:
            return None
        ms = int(match_ref.get("match_date_ms") or 0)
        date_str = datetime.fromtimestamp(ms / 1000.0, tz=timezone.utc).strftime("%Y%m%d") if ms > 0 else datetime.now(timezone.utc).strftime("%Y%m%d")

        cands: List[Dict[str, Any]] = []
        for s_slug, l_slug in paths:
            try:
                data = self._get_json(
                    f"https://site.api.espn.com/apis/site/v2/sports/{s_slug}/{l_slug}/scoreboard",
                    params={"dates": date_str},
                )
            except Exception:
                continue
            for ev in data.get("events") or []:
                eid = str(ev.get("id") or "")
                comps = (ev.get("competitions") or [{}])[0].get("competitors") or []
                home_n, away_n = "", ""
                for c in comps:
                    nm = (c.get("team") or {}).get("displayName") or (c.get("team") or {}).get("shortDisplayName") or ""
                    if c.get("homeAway") == "home":
                        home_n = nm
                    else:
                        away_n = nm
                start_iso = ev.get("date") or ""
                start_ts = 0.0
                if start_iso:
                    try:
                        start_ts = datetime.fromisoformat(start_iso.replace("Z", "+00:00")).timestamp()
                    except Exception:
                        pass
                cands.append({
                    "provider_match_id": eid,
                    "home": home_n,
                    "away": away_n,
                    "start_ts": start_ts,
                    "league_name": l_slug.upper(),
                    "_slug": (s_slug, l_slug),
                })

        best = pick_best_candidate(match_ref, cands)
        if not best:
            return None
        cand, conf = best
        self._league_cache[cand["provider_match_id"]] = cand["_slug"]
        return {"provider_match_id": cand["provider_match_id"], "confidence": conf}

    def _summary(self, match_id: Any, sport_type: int) -> Dict[str, Any]:
        mid = str(match_id)
        slugs = self._league_cache.get(mid)
        candidates = [slugs] if slugs else _ESPN_PATHS.get(sport_type, [])
        for s_slug, l_slug in candidates:
            try:
                data = self._get_json(
                    f"https://site.api.espn.com/apis/site/v2/sports/{s_slug}/{l_slug}/summary",
                    params={"event": mid},
                )
                if data and (data.get("header") or data.get("boxscore")):
                    self._league_cache[mid] = (s_slug, l_slug)
                    return data
            except Exception:
                continue
        return {}

    @staticmethod
    def _classify_play(st: int, text: str) -> tuple[str, int]:
        low = text.lower()
        if st == 2:
            if "three point" in low or "3pt" in low:
                return "three_pointer", 2
            if "timeout" in low:
                return "timeout", 1
            if "technical" in low:
                return "technical_foul", 2
            if "end of" in low:
                return "period_end", 1
        elif st == 9:
            if "touchdown" in low:
                return "touchdown", 3
            if "field goal" in low:
                return "field_goal", 2
            if "sack" in low:
                return "sack", 2
            if "intercept" in low or "fumble" in low:
                return "turnover", 2
        elif st == 11:
            if "goal" in low:
                return "goal", 3
            if "penalty" in low:
                return "penalty", 2
            if "power play" in low:
                return "powerplay", 2
        elif st == 4:
            if "home run" in low or "homered" in low:
                return "home_run", 3
            if "scores" in low or "rbi" in low:
                return "run", 2
        return "other", 1

    def getEvents(self, match_id: Any, **kwargs: Any) -> List[MatchEvent]:
        st = int(kwargs.get("sport_type") or 2)
        summary = self._summary(match_id, st)
        plays = summary.get("scoringPlays") or summary.get("plays") or []
        out: List[MatchEvent] = []
        for idx, p in enumerate(plays):
            txt = str(p.get("text") or p.get("type", {}).get("text") or "").strip()
            if not txt:
                continue
            ev_type, imp = self._classify_play(st, txt)
            per_obj = p.get("period") or {}
            p_num = per_obj.get("number")
            p_prefix = "Q" if st in (2, 9) else ("P" if st == 11 else "I")
            period = f"{p_prefix}{p_num}" if p_num else "full"
            clock_val = (p.get("clock") or {}).get("displayValue") or ""
            minute = None
            if ":" in clock_val:
                try:
                    minute = int(clock_val.split(":", 1)[0])
                except ValueError:
                    pass
            out.append(
                MatchEvent(
                    id=f"espn_{p.get('id') or idx}",
                    sport=st,
                    type=ev_type,
                    matchClock=MatchClock(period=period, minute=minute),
                    wallClockUtc=p.get("wallclock") or None,
                    description=txt,
                    importance=imp,
                    providerSource=self.name,
                    raw=p,
                )
            )
        return out

    def getStats(self, match_id: Any, **kwargs: Any) -> List[MatchStats]:
        st = int(kwargs.get("sport_type") or 2)
        summary = self._summary(match_id, st)
        teams = (summary.get("boxscore") or {}).get("teams") or []
        if len(teams) < 2:
            return []

        home_stats: Dict[str, Any] = {}
        away_stats: Dict[str, Any] = {}
        order: List[str] = []
        for t in teams:
            ha = t.get("homeAway")
            target = home_stats if ha == "home" else away_stats
            for s in t.get("statistics") or []:
                lbl = str(s.get("label") or s.get("name") or "")
                val = s.get("displayValue")
                if not lbl or val in (None, ""):
                    continue
                target[lbl] = val
                if lbl not in order:
                    order.append(lbl)

        rows = []
        for lbl in order:
            hv, av = home_stats.get(lbl), away_stats.get(lbl)
            if hv is None and av is None:
                continue
            rows.append(MatchStatsRow(label=lbl, home=hv, away=av))

        if not rows:
            return []
        return [
            MatchStats(
                period="full",
                groups=[MatchStatsGroup(title="Statistiche Squadra", rows=rows)],
                providerSource=self.name,
            )
        ]

    def getLineups(self, match_id: Any, **kwargs: Any) -> Dict[str, Any]:
        st = int(kwargs.get("sport_type") or 2)
        summary = self._summary(match_id, st)
        leaders = summary.get("leaders") or []
        rows = []
        for team_blk in leaders:
            tname = (team_blk.get("team") or {}).get("abbreviation") or ""
            for cat in team_blk.get("leaders") or []:
                cname = cat.get("shortDisplayName") or cat.get("displayName") or ""
                for ld in (cat.get("leaders") or [])[:1]:
                    ath = ld.get("athlete") or {}
                    rows.append({
                        "Giocatore": ath.get("shortName") or ath.get("displayName") or "",
                        "Team": tname,
                        "Cat": cname,
                        "Valore": ld.get("displayValue") or "",
                    })
        tables = [{"title": "Top Performer", "columns": ["Giocatore", "Team", "Cat", "Valore"], "rows": rows}] if rows else []
        return {"home": [], "away": [], "tables": tables}
