"""Official MLB Stats API adapter (statsapi.mlb.com, sport_type=4) with live UTC timestamps."""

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


class MlbStatsProvider(SportDataProvider):
    """Official statsapi.mlb.com live feed adapter supporting UTC timestamps & box score."""

    name = "mlb_statsapi"
    official = True
    supported_sports = {4}

    def __init__(self, base_url: str = "https://statsapi.mlb.com", session: Optional[requests.Session] = None, enabled: bool = True) -> None:
        super().__init__(enabled=enabled)
        self.base_url = base_url.rstrip("/")
        self.session = session or requests.Session()

    def _get(self, path: str, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        r = self.session.get(f"{self.base_url}{path}", params=params, timeout=(4, 9))
        r.raise_for_status()
        return r.json()

    def getLiveMatch(self, match_ref: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        ms = int(match_ref.get("match_date_ms") or 0)
        d = datetime.fromtimestamp(ms / 1000.0, tz=timezone.utc).strftime("%Y-%m-%d") if ms > 0 else datetime.now(timezone.utc).strftime("%Y-%m-%d")
        data = self._get("/api/v1/schedule", {"sportId": 1, "date": d})
        cands = []
        for db in data.get("dates") or []:
            for g in db.get("games") or []:
                pk = g.get("gamePk")
                if not pk:
                    continue
                teams = g.get("teams") or {}
                cands.append({
                    "provider_match_id": str(pk),
                    "home": ((teams.get("home") or {}).get("team") or {}).get("name") or "",
                    "away": ((teams.get("away") or {}).get("team") or {}).get("name") or "",
                    "league_name": "MLB",
                })
        best = pick_best_candidate(match_ref, cands)
        if not best:
            return None
        cand, conf = best
        return {"provider_match_id": cand["provider_match_id"], "confidence": conf}

    def _live_feed(self, game_pk: Any) -> Dict[str, Any]:
        return self._get(f"/api/v1.1/game/{game_pk}/feed/live")

    def getEvents(self, match_id: Any, **kwargs: Any) -> List[MatchEvent]:
        feed = self._live_feed(match_id)
        all_plays = ((feed.get("liveData") or {}).get("plays") or {}).get("allPlays") or []
        out: List[MatchEvent] = []
        seen_innings = set()
        for idx, pl in enumerate(all_plays):
            about = pl.get("about") or {}
            res = pl.get("result") or {}
            inning = about.get("inning") or 1
            half = "Top" if about.get("isTopInning") else "Bot"
            inkey = f"{half}{inning}"
            if inkey not in seen_innings:
                seen_innings.add(inkey)
                out.append(
                    MatchEvent(
                        id=f"mlb_in_{match_id}_{inkey}",
                        sport=4,
                        type="period_start",
                        matchClock=MatchClock(period=inkey, minute=int(inning)),
                        wallClockUtc=about.get("startTime"),
                        description=f"Inizio {half} {inning}",
                        importance=1,
                        providerSource=self.name,
                    )
                )
            ev_name = str(res.get("event") or "")
            is_scoring = bool(about.get("isScoringPlay"))
            if "Home Run" in ev_name:
                etype, imp = "home_run", 3
            elif is_scoring or int(res.get("rbi") or 0) > 0:
                etype, imp = "run", 2
            elif "Pitching Substitution" in ev_name:
                etype, imp = "pitcher_change", 1
            elif res.get("type") == "atBat":
                etype, imp = "other", 1
            else:
                continue

            batter = ((pl.get("matchup") or {}).get("batter") or {}).get("fullName")
            desc = str(res.get("description") or ev_name or "Giocata")
            out.append(
                MatchEvent(
                    id=f"mlb_{about.get('atBatIndex', idx)}",
                    sport=4,
                    type=etype,
                    subtype=ev_name or None,
                    matchClock=MatchClock(period=inkey, minute=int(inning)),
                    wallClockUtc=about.get("endTime") or about.get("startTime"),
                    team="away" if about.get("isTopInning") else "home",
                    player=batter,
                    description=desc,
                    importance=imp,
                    providerSource=self.name,
                    raw=pl,
                )
            )
        return out

    def getStats(self, match_id: Any, **kwargs: Any) -> List[MatchStats]:
        feed = self._live_feed(match_id)
        ls = (feed.get("liveData") or {}).get("linescore") or {}
        teams = ls.get("teams") or {}
        ht = teams.get("home") or {}
        at = teams.get("away") or {}
        rows = []
        for k, lbl in [("runs", "Punti (R)"), ("hits", "Valide (H)"), ("errors", "Errori (E)"), ("leftOnBase", "LOB")]:
            if ht.get(k) is None and at.get(k) is None:
                continue
            rows.append(MatchStatsRow(label=lbl, home=ht.get(k), away=at.get(k)))
        if not rows:
            return []
        return [
            MatchStats(
                period="full",
                groups=[MatchStatsGroup(title="Linescore MLB", rows=rows)],
                providerSource=self.name,
            )
        ]

    def getLineups(self, match_id: Any, **kwargs: Any) -> Dict[str, Any]:
        feed = self._live_feed(match_id)
        box_teams = ((feed.get("liveData") or {}).get("boxscore") or {}).get("teams") or {}
        tables = []
        for side, title in [("away", "Battitori Ospiti"), ("home", "Battitori Casa")]:
            players = (box_teams.get(side) or {}).get("players") or {}
            rows = []
            for pdata in players.values():
                bat = (pdata.get("stats") or {}).get("batting") or {}
                if not bat or bat.get("atBats") is None:
                    continue
                person = pdata.get("person") or {}
                rows.append({
                    "Giocatore": person.get("fullName") or "",
                    "AB": bat.get("atBats", 0),
                    "R": bat.get("runs", 0),
                    "H": bat.get("hits", 0),
                    "RBI": bat.get("rbi", 0),
                    "HR": bat.get("homeRuns", 0),
                })
            if rows:
                tables.append({"title": title, "columns": ["Giocatore", "AB", "R", "H", "RBI", "HR"], "rows": rows})
        return {"home": [], "away": [], "tables": tables}
