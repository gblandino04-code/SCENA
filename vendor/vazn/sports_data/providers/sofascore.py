"""Sofascore unofficial fallback adapter (Football & Tennis). Can be disabled with 1 global flag."""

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


_SOFA_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Referer": "https://www.sofascore.com/",
    "Origin": "https://www.sofascore.com",
}

_PERIOD_CODE_MAP = {
    "ALL": "full",
    "1ST": "1H",
    "2ND": "2H",
    "ET1": "ET1",
    "ET2": "ET2",
}


class SofascoreProvider(SportDataProvider):
    """Unofficial Sofascore adapter for Football (1) and Tennis (3)."""

    name = "sofascore"
    official = False
    supported_sports = {1, 3}

    def __init__(
        self,
        base_url: str = "https://api.sofascore.com/api/v1",
        session: Optional[requests.Session] = None,
        enabled: bool = True,
    ) -> None:
        super().__init__(enabled=enabled)
        self.base_url = base_url.rstrip("/")
        self.session = session or requests.Session()

    def _get_json(self, path: str) -> Dict[str, Any]:
        r = self.session.get(f"{self.base_url}{path}", headers=_SOFA_HEADERS, timeout=10)
        if r.status_code == 429:
            raise RuntimeError("HTTP 429 rate limit Sofascore")
        r.raise_for_status()
        return r.json()

    def getLiveMatch(self, matchRef: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        if not self.enabled or not matchRef:
            return None
        st = int(matchRef.get("sport_type", 1) or 1)
        sport_slug = "tennis" if st == 3 else "football"
        paths = [f"/sport/{sport_slug}/events/live"]
        match_ms = int(matchRef.get("match_date_ms") or 0)
        date_str = (
            datetime.fromtimestamp(match_ms / 1000.0, tz=timezone.utc).strftime("%Y-%m-%d")
            if match_ms > 0
            else datetime.now(timezone.utc).strftime("%Y-%m-%d")
        )
        if not matchRef.get("is_live"):
            paths.append(f"/sport/{sport_slug}/scheduled-events/{date_str}")

        candidates = []
        for p in paths:
            try:
                data = self._get_json(p)
            except Exception:
                continue
            for ev in data.get("events") or []:
                candidates.append({
                    "provider_match_id": ev.get("id"),
                    "home_name": (ev.get("homeTeam") or {}).get("name", ""),
                    "away_name": (ev.get("awayTeam") or {}).get("name", ""),
                    "start_ts": ev.get("startTimestamp") or 0,
                    "league_name": (ev.get("tournament") or {}).get("name", ""),
                    "raw": ev,
                })
            if candidates and matchRef.get("is_live"):
                break
        matched = pick_best_candidate(matchRef, candidates)
        if not matched:
            return None
        cand, conf = matched
        return {
            "provider_match_id": cand["provider_match_id"],
            "confidence": conf,
            "raw": cand["raw"],
        }

    def parse_incidents_payload(self, matchId: Any, incidents: List[Dict[str, Any]], sport_type: int = 1) -> List[MatchEvent]:
        events: List[MatchEvent] = []
        for idx, inc in enumerate(reversed(incidents or [])):
            inc_type = str(inc.get("incidentType") or "").lower()
            inc_class = str(inc.get("incidentClass") or "").lower()
            is_home = inc.get("isHome")
            team_side = "home" if is_home is True else ("away" if is_home is False else None)

            minute = inc.get("time")
            added = inc.get("addedTime")
            secs = inc.get("timeSeconds")
            wall_utc: Optional[str] = None
            if inc.get("createdAtTimestamp"):
                wall_utc = datetime.fromtimestamp(float(inc["createdAtTimestamp"]), tz=timezone.utc).isoformat()

            player_name = (inc.get("player") or {}).get("name")
            sub_out = (inc.get("playerOut") or {}).get("name")
            sub_in = (inc.get("playerIn") or {}).get("name")
            desc = str(inc.get("text") or inc.get("reason") or inc_class or inc_type or "Evento").strip()

            ev_type = "other"
            subtype: Optional[str] = inc_class or None
            importance = 1

            if sport_type == 3:
                if inc_type == "period":
                    ev_type = "set_won"
                    importance = 3
                elif "break" in inc_class or "break" in desc.lower():
                    ev_type = "break"
                    importance = 3
                elif "tiebreak" in inc_class or "tiebreak" in desc.lower():
                    ev_type = "tiebreak"
                    importance = 2
                elif "point" in inc_class:
                    ev_type = "set_point"
                    importance = 2
                clock = MatchClock(
                    period=f"set{inc.get('set') or 1}",
                    minute=int(minute) if minute is not None else None,
                    second=int(secs) if secs is not None else None,
                )
            else:
                if inc_type == "goal":
                    importance = 3
                    if inc_class == "owngoal":
                        ev_type = "own_goal"
                    elif inc_class == "penalty":
                        ev_type = "penalty_goal"
                    else:
                        ev_type = "goal"
                    h_sc, a_sc = inc.get("homeScore"), inc.get("awayScore")
                    sc_txt = f" [{h_sc}-{a_sc}]" if (h_sc is not None and a_sc is not None) else ""
                    desc = f"{'Gol' if ev_type == 'goal' else ev_type} {player_name or ''}{sc_txt}".strip()
                elif inc_type == "injarpenalty" or inc_type == "missedpenalty":
                    ev_type = "penalty_missed"
                    importance = 2
                elif inc_type == "card":
                    if inc_class in ("red", "yellowred"):
                        ev_type = "second_yellow" if inc_class == "yellowred" else "red_card"
                        importance = 3
                    else:
                        ev_type = "yellow_card"
                        importance = 2
                    desc = f"Cartellino {inc_class}: {player_name or ''}".strip()
                elif inc_type == "substitution":
                    ev_type = "substitution"
                    importance = 1
                    player_name = f"{sub_in or '?'} ← {sub_out or '?'}"
                    desc = f"Sostituzione: entra {sub_in or '?'}, esce {sub_out or '?'}"
                elif inc_type == "var":
                    ev_type = "var"
                    importance = 3
                    if inc.get("confirmed") is False or "cancel" in desc.lower():
                        subtype = "goal_cancelled"
                elif inc_type == "period":
                    ev_type = "halftime" if str(inc.get("text") or "").upper() in ("HT", "1ST") else "period_end"
                    importance = 2
                else:
                    ev_type = "other"
                    importance = 1

                period = "1H" if (minute is not None and int(minute) <= 45) else ("2H" if (minute is not None and int(minute) <= 90) else "ET")
                clock = MatchClock(
                    period=period,
                    minute=int(minute) if minute is not None else None,
                    second=None,
                    added=int(added) if added is not None else None,
                )

            events.append(
                MatchEvent(
                    id=f"sofa:{matchId}:{inc.get('id') or idx}:{ev_type}",
                    sport=sport_type,
                    type=ev_type,
                    subtype=subtype,
                    matchClock=clock,
                    wallClockUtc=wall_utc,
                    team=team_side,
                    player=player_name,
                    description=desc,
                    importance=importance,
                    providerSource=self.name,
                    raw=inc,
                )
            )
        return events

    def getEvents(self, matchId: Any, **ctx: Any) -> List[MatchEvent]:
        if not self.enabled or not matchId:
            return []
        st = int(ctx.get("sport_type", 1) or 1)
        data = self._get_json(f"/event/{matchId}/incidents")
        return self.parse_incidents_payload(matchId, data.get("incidents") or [], sport_type=st)

    def parse_statistics_payload(self, stats_blocks: List[Dict[str, Any]]) -> List[MatchStats]:
        out: List[MatchStats] = []
        now_iso = datetime.now(timezone.utc).isoformat()
        for blk in stats_blocks or []:
            raw_period = str(blk.get("period") or "ALL").upper()
            period = _PERIOD_CODE_MAP.get(raw_period, raw_period.lower())
            groups: List[MatchStatsGroup] = []
            for grp in blk.get("groups") or []:
                rows: List[MatchStatsRow] = []
                for item in grp.get("statisticsItems") or []:
                    hv = item.get("homeValue") if item.get("homeValue") is not None else item.get("home")
                    av = item.get("awayValue") if item.get("awayValue") is not None else item.get("away")
                    if hv is None and av is None:
                        continue
                    name = str(item.get("name") or "").strip()
                    unit = "%" if ("%" in str(item.get("home") or "") or "possession" in name.lower()) else None
                    rows.append(MatchStatsRow(label=name, home=hv, away=av, unit=unit))
                if rows:
                    groups.append(MatchStatsGroup(title=str(grp.get("groupName") or "Statistiche"), rows=rows))
            if groups:
                out.append(MatchStats(period=period, groups=groups, providerSource=self.name, updatedAtUtc=now_iso))
        return out

    def getStats(self, matchId: Any, **ctx: Any) -> List[MatchStats]:
        if not self.enabled or not matchId:
            return []
        data = self._get_json(f"/event/{matchId}/statistics")
        return self.parse_statistics_payload(data.get("statistics") or [])

    def getLineups(self, matchId: Any, **ctx: Any) -> Dict[str, Any]:
        if not self.enabled or not matchId or int(ctx.get("sport_type", 1) or 1) != 1:
            return {"home": [], "away": [], "providerSource": self.name}
        data = self._get_json(f"/event/{matchId}/lineups")

        def _parse_side(side_obj: Dict[str, Any]) -> List[Dict[str, Any]]:
            players = []
            for p_entry in (side_obj or {}).get("players") or []:
                pl = p_entry.get("player") or {}
                stats = p_entry.get("statistics") or {}
                players.append({
                    "name": pl.get("name", ""),
                    "number": str(p_entry.get("shirtNumber") or pl.get("jerseyNumber") or ""),
                    "starter": not bool(p_entry.get("substitute")),
                    "position": p_entry.get("position") or pl.get("position") or "",
                    "rating": stats.get("rating"),
                })
            return players

        return {
            "home": _parse_side(data.get("home") or {}),
            "away": _parse_side(data.get("away") or {}),
            "providerSource": self.name,
        }
