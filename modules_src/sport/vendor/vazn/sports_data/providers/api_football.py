"""API-Football v3 adapter (official provider, Football sport_type=1)."""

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


def _norm_stat_number(val: Any) -> Any:
    if val is None or val == "":
        return None
    if isinstance(val, (int, float)):
        return val
    s = str(val).strip()
    if s.endswith("%"):
        try:
            num = s[:-1].strip()
            return int(num) if "." not in num else float(num)
        except ValueError:
            return s
    try:
        return int(s) if "." not in s else float(s)
    except ValueError:
        return s


_APIFB_STAT_GROUPS: Dict[str, tuple[str, str, Optional[str]]] = {
    "Ball Possession": ("Possesso & Passaggi", "Possesso Palla", "%"),
    "Total passes": ("Possesso & Passaggi", "Passaggi Totali", None),
    "Passes accurate": ("Possesso & Passaggi", "Passaggi Riusciti", None),
    "Passes %": ("Possesso & Passaggi", "Precisione Passaggi", "%"),
    "Total Shots": ("Attacco & Tiri", "Tiri Totali", None),
    "Shots on Goal": ("Attacco & Tiri", "Tiri in Porta", None),
    "Shots off Goal": ("Attacco & Tiri", "Tiri Fuori", None),
    "Blocked Shots": ("Attacco & Tiri", "Tiri Bloccati", None),
    "Shots insidebox": ("Attacco & Tiri", "Tiri in Area", None),
    "Shots outsidebox": ("Attacco & Tiri", "Tiri da Fuori Area", None),
    "expected_goals": ("Attacco & Tiri", "Expected Goals (xG)", None),
    "Corner Kicks": ("Attacco & Tiri", "Calci d'Angolo", None),
    "Goalkeeper Saves": ("Disciplina & Difesa", "Parate Portiere", None),
    "Fouls": ("Disciplina & Difesa", "Falli Commessi", None),
    "Offsides": ("Disciplina & Difesa", "Fuorigioco", None),
    "Yellow Cards": ("Disciplina & Difesa", "Cartellini Gialli", None),
    "Red Cards": ("Disciplina & Difesa", "Cartellini Rossi", None),
    "goals_prevented": ("Disciplina & Difesa", "Gol Evitati", None),
}


class ApiFootballProvider(SportDataProvider):
    """API-Football v3 adapter reading credentials strictly from environment variables."""

    name = "api_football"
    official = True
    supported_sports = {1}

    def __init__(
        self,
        base_url: str = "https://v3.football.api-sports.io",
        session: Optional[requests.Session] = None,
        enabled: bool = True,
    ) -> None:
        super().__init__(enabled=enabled)
        self.base_url = base_url.rstrip("/")
        self.session = session or requests.Session()
        self._last_fixture: Optional[Dict[str, Any]] = None

    def _api_key(self) -> str:
        return (
            os.environ.get("API_FOOTBALL_KEY")
            or os.environ.get("APISPORTS_KEY")
            or ""
        ).strip()

    def _get_json(self, path: str, params: Dict[str, Any]) -> Dict[str, Any]:
        key = self._api_key()
        if not key:
            raise RuntimeError("API_FOOTBALL_KEY non configurata nelle variabili d'ambiente")
        hdrs = {"x-apisports-key": key}
        r = self.session.get(f"{self.base_url}{path}", params=params, headers=hdrs, timeout=10)
        if r.status_code == 429:
            raise RuntimeError("HTTP 429 rate limit API-Football")
        r.raise_for_status()
        return r.json()

    def getLiveMatch(self, matchRef: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        if not self.enabled or not self._api_key() or not matchRef:
            return None
        match_ms = int(matchRef.get("match_date_ms") or 0)
        date_str = (
            datetime.fromtimestamp(match_ms / 1000.0, tz=timezone.utc).strftime("%Y-%m-%d")
            if match_ms > 0
            else datetime.now(timezone.utc).strftime("%Y-%m-%d")
        )
        params = {"live": "all"} if matchRef.get("is_live") else {"date": date_str}
        data = self._get_json("/fixtures", params=params)
        fixtures = data.get("response") or []
        if not fixtures and matchRef.get("is_live"):
            data = self._get_json("/fixtures", params={"date": date_str})
            fixtures = data.get("response") or []

        candidates = []
        for fx in fixtures:
            f_info = fx.get("fixture") or {}
            teams = fx.get("teams") or {}
            lg = fx.get("league") or {}
            candidates.append({
                "provider_match_id": f_info.get("id"),
                "home_name": (teams.get("home") or {}).get("name", ""),
                "away_name": (teams.get("away") or {}).get("name", ""),
                "start_ts": f_info.get("timestamp") or 0,
                "league_name": lg.get("name", ""),
                "raw": fx,
            })
        matched = pick_best_candidate(matchRef, candidates)
        if not matched:
            return None
        cand, conf = matched
        self._last_fixture = cand["raw"]
        return {
            "provider_match_id": cand["provider_match_id"],
            "confidence": conf,
            "raw": cand["raw"],
        }

    def parse_events_payload(self, matchId: Any, resp_items: List[Dict[str, Any]], home_team_id: Optional[int] = None) -> List[MatchEvent]:
        events: List[MatchEvent] = []
        for idx, ev in enumerate(resp_items or []):
            t_info = ev.get("time") or {}
            elapsed = t_info.get("elapsed")
            extra = t_info.get("extra")
            ev_type_raw = str(ev.get("type") or "").strip().lower()
            detail = str(ev.get("detail") or "").strip()
            d_low = detail.lower()
            comments = str(ev.get("comments") or "").strip()

            team_obj = ev.get("team") or {}
            t_id = team_obj.get("id")
            if home_team_id is not None and t_id is not None:
                team_side = "home" if int(t_id) == int(home_team_id) else "away"
            else:
                team_side = team_obj.get("name") or None

            player_name = (ev.get("player") or {}).get("name")
            assist_name = (ev.get("assist") or {}).get("name")

            ev_type = "other"
            subtype: Optional[str] = None
            importance = 1

            if ev_type_raw == "goal":
                importance = 3
                if "own goal" in d_low:
                    ev_type = "own_goal"
                elif "missed" in d_low:
                    ev_type = "penalty_missed"
                    importance = 2
                elif "penalty" in d_low:
                    ev_type = "penalty_goal"
                    subtype = "penalty"
                else:
                    ev_type = "goal"
            elif ev_type_raw == "card":
                if "yellow" in d_low and "red" in d_low:
                    ev_type = "second_yellow"
                    importance = 3
                elif "second yellow" in d_low:
                    ev_type = "second_yellow"
                    importance = 3
                elif "red" in d_low:
                    ev_type = "red_card"
                    importance = 3
                else:
                    ev_type = "yellow_card"
                    importance = 2
            elif ev_type_raw == "subst":
                ev_type = "substitution"
                importance = 1
                if assist_name and player_name:
                    player_name = f"{assist_name} ← {player_name}"
            elif ev_type_raw == "var":
                ev_type = "var"
                subtype = "goal_cancelled" if "cancelled" in d_low or "no goal" in d_low else "var_review"
                importance = 3
            else:
                ev_type = "other"
                subtype = ev_type_raw or None
                importance = 1

            period = "1H" if (elapsed is not None and int(elapsed) <= 45) else ("2H" if (elapsed is not None and int(elapsed) <= 90) else "ET")
            clock = MatchClock(
                period=period,
                minute=int(elapsed) if elapsed is not None else None,
                second=None,
                added=int(extra) if extra is not None else None,
            )
            desc = detail or ev_type_raw or "Evento"
            if player_name:
                desc = f"{desc}: {player_name}"
            if comments:
                desc = f"{desc} ({comments})"

            events.append(
                MatchEvent(
                    id=f"apifb:{matchId}:{idx}:{ev_type}:{elapsed}:{extra}",
                    sport=1,
                    type=ev_type,
                    subtype=subtype,
                    matchClock=clock,
                    wallClockUtc=None,
                    team=team_side,
                    player=player_name,
                    description=desc,
                    importance=importance,
                    providerSource=self.name,
                    raw=ev,
                )
            )
        return events

    def getEvents(self, matchId: Any, **ctx: Any) -> List[MatchEvent]:
        if not self.enabled or not matchId:
            return []
        data = self._get_json("/fixtures/events", params={"fixture": int(matchId)})
        home_id = ctx.get("home_team_id")
        return self.parse_events_payload(matchId, data.get("response") or [], home_team_id=home_id)

    def parse_stats_payload(self, resp_items: List[Dict[str, Any]]) -> List[MatchStats]:
        if not resp_items or len(resp_items) < 2:
            return []
        home_stats = {s.get("type"): s.get("value") for s in (resp_items[0].get("statistics") or []) if s.get("type")}
        away_stats = {s.get("type"): s.get("value") for s in (resp_items[1].get("statistics") or []) if s.get("type")}

        grouped: Dict[str, List[MatchStatsRow]] = {}
        seen_keys = set()
        for raw_key in list(home_stats.keys()) + list(away_stats.keys()):
            if raw_key in seen_keys:
                continue
            seen_keys.add(raw_key)
            hv = _norm_stat_number(home_stats.get(raw_key))
            av = _norm_stat_number(away_stats.get(raw_key))
            # Hide missing fields rather than inventing fake zeros
            if hv is None and av is None:
                continue
            gtitle, label, unit = _APIFB_STAT_GROUPS.get(raw_key, ("Altre Statistiche", str(raw_key), None))
            grouped.setdefault(gtitle, []).append(MatchStatsRow(label=label, home=hv, away=av, unit=unit))

        if not grouped:
            return []
        groups = [MatchStatsGroup(title=t, rows=r) for t, r in grouped.items() if r]
        return [
            MatchStats(
                period="full",
                groups=groups,
                providerSource=self.name,
                updatedAtUtc=datetime.now(timezone.utc).isoformat(),
            )
        ]

    def getStats(self, matchId: Any, **ctx: Any) -> List[MatchStats]:
        if not self.enabled or not matchId:
            return []
        data = self._get_json("/fixtures/statistics", params={"fixture": int(matchId)})
        return self.parse_stats_payload(data.get("response") or [])

    def parse_lineups_payload(self, resp_items: List[Dict[str, Any]], players_items: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
        rating_map: Dict[int, Any] = {}
        for team_blk in players_items or []:
            for p_entry in team_blk.get("players") or []:
                pid = (p_entry.get("player") or {}).get("id")
                stats_arr = p_entry.get("statistics") or []
                if pid and stats_arr:
                    rating = (stats_arr[0].get("games") or {}).get("rating")
                    if rating is not None:
                        rating_map[int(pid)] = rating

        sides: List[List[Dict[str, Any]]] = [[], []]
        for idx, team_blk in enumerate(resp_items[:2]):
            for item in team_blk.get("startXI") or []:
                pl = item.get("player") or {}
                pid = pl.get("id")
                sides[idx].append({
                    "name": pl.get("name", ""),
                    "number": str(pl.get("number") or ""),
                    "starter": True,
                    "position": pl.get("pos") or "",
                    "rating": rating_map.get(int(pid)) if pid else None,
                })
            for item in team_blk.get("substitutes") or []:
                pl = item.get("player") or {}
                pid = pl.get("id")
                sides[idx].append({
                    "name": pl.get("name", ""),
                    "number": str(pl.get("number") or ""),
                    "starter": False,
                    "position": pl.get("pos") or "",
                    "rating": rating_map.get(int(pid)) if pid else None,
                })
        return {"home": sides[0], "away": sides[1], "providerSource": self.name}

    def getLineups(self, matchId: Any, **ctx: Any) -> Dict[str, Any]:
        if not self.enabled or not matchId:
            return {"home": [], "away": [], "providerSource": self.name}
        lu_data = self._get_json("/fixtures/lineups", params={"fixture": int(matchId)})
        pl_data = {}
        try:
            pl_data = self._get_json("/fixtures/players", params={"fixture": int(matchId)})
        except Exception:
            pl_data = {}
        return self.parse_lineups_payload(lu_data.get("response") or [], pl_data.get("response") or [])
