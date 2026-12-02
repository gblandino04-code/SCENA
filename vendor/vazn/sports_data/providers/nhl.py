"""Official NHL API adapter (api-web.nhle.com, sport_type=11) with play-by-play coordinates."""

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


def _mmss_to_min_sec(mmss: str) -> tuple[Optional[int], Optional[int]]:
    if not mmss or ":" not in mmss:
        return None, None
    try:
        m, s = mmss.split(":", 1)
        return int(m), int(s)
    except ValueError:
        return None, None


class NhlProvider(SportDataProvider):
    """Official NHL api-web.nhle.com adapter providing play-by-play & boxscore stats."""

    name = "nhl_api"
    official = True
    supported_sports = {11}

    def __init__(self, base_url: str = "https://api-web.nhle.com/v1", session: Optional[requests.Session] = None, enabled: bool = True) -> None:
        super().__init__(enabled=enabled)
        self.base_url = base_url.rstrip("/")
        self.session = session or requests.Session()

    def _get(self, path: str) -> Dict[str, Any]:
        r = self.session.get(f"{self.base_url}{path}", headers={"Accept": "application/json"}, timeout=(4, 8))
        r.raise_for_status()
        return r.json()

    def getLiveMatch(self, match_ref: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        ms = int(match_ref.get("match_date_ms") or 0)
        date_str = datetime.fromtimestamp(ms / 1000.0, tz=timezone.utc).strftime("%Y-%m-%d") if ms > 0 else "now"
        data = self._get(f"/score/{date_str}")
        cands = []
        for g in data.get("games") or []:
            gid = g.get("id")
            if not gid:
                continue
            ht = g.get("homeTeam") or {}
            at = g.get("awayTeam") or {}
            cands.append({
                "provider_match_id": str(gid),
                "home": (ht.get("name") or {}).get("default") or ht.get("abbrev") or "",
                "away": (at.get("name") or {}).get("default") or at.get("abbrev") or "",
                "league_name": "NHL",
            })
        best = pick_best_candidate(match_ref, cands)
        if not best:
            return None
        cand, conf = best
        return {"provider_match_id": cand["provider_match_id"], "confidence": conf}

    def getEvents(self, match_id: Any, **kwargs: Any) -> List[MatchEvent]:
        pbp = self._get(f"/gamecenter/{match_id}/play-by-play")
        home_id = (pbp.get("homeTeam") or {}).get("id")
        away_id = (pbp.get("awayTeam") or {}).get("id")
        roster_map = {
            p.get("playerId"): f"{(p.get('firstName') or {}).get('default', '')} {(p.get('lastName') or {}).get('default', '')}".strip()
            for p in (pbp.get("rosterSpots") or [])
        }
        out: List[MatchEvent] = []
        for idx, pl in enumerate(pbp.get("plays") or []):
            tkey = str(pl.get("typeDescKey") or "")
            if tkey == "goal":
                ev_type, imp = "goal", 3
            elif tkey == "penalty":
                ev_type, imp = "penalty", 2
            elif tkey == "period-end":
                ev_type, imp = "period_end", 1
            elif tkey == "period-start":
                ev_type, imp = "period_start", 1
            elif tkey in ("shootout-complete", "game-end"):
                ev_type, imp = "period_end", 2
            else:
                # Only keep meaningful timeline events + fallback other for shots on goal / hits
                if tkey not in ("shot-on-goal", "hit", "blocked-shot"):
                    continue
                ev_type, imp = "other", 1

            det = pl.get("details") or {}
            owner = det.get("eventOwnerTeamId")
            side = "home" if owner == home_id else ("away" if owner == away_id else None)
            pnum = (pl.get("periodDescriptor") or {}).get("number") or 1
            p_type = (pl.get("periodDescriptor") or {}).get("periodType") or ""
            period = "SO" if p_type == "SO" else ("OT" if p_type == "OT" else f"P{pnum}")
            m, s = _mmss_to_min_sec(str(pl.get("timeInPeriod") or ""))
            abs_min = (int(pnum) - 1) * 20 + m if m is not None else None
            pid = det.get("scoringPlayerId") or det.get("committedByPlayerId") or det.get("shootingPlayerId")
            player_name = roster_map.get(pid) if pid else None
            desc = f"{tkey.replace('-', ' ').title()}"
            if player_name:
                desc = f"{desc}: {player_name}"
            if det.get("xCoord") is not None and det.get("yCoord") is not None:
                desc += f" ({det['xCoord']}, {det['yCoord']})"

            out.append(
                MatchEvent(
                    id=f"nhl_{pl.get('eventId') or idx}",
                    sport=11,
                    type=ev_type,
                    subtype=tkey,
                    matchClock=MatchClock(period=period, minute=abs_min, second=s),
                    team=side,
                    player=player_name,
                    description=desc,
                    importance=imp,
                    providerSource=self.name,
                    raw=pl,
                )
            )
        return out

    def getStats(self, match_id: Any, **kwargs: Any) -> List[MatchStats]:
        box = self._get(f"/gamecenter/{match_id}/boxscore")
        ht = box.get("homeTeam") or {}
        at = box.get("awayTeam") or {}
        rows: List[MatchStatsRow] = []
        for field, label in [
            ("sog", "Tiri in Porta"),
            ("faceoffWinningPctg", "Faceoff %"),
            ("powerPlayConversion", "Power Play"),
            ("pim", "Minuti Penalità (PIM)"),
            ("hits", "Hit"),
            ("blocks", "Tiri Bloccati"),
        ]:
            hv, av = ht.get(field), at.get(field)
            if hv is None and av is None:
                continue
            rows.append(MatchStatsRow(label=label, home=hv, away=av))
        if not rows:
            return []
        return [
            MatchStats(
                period="full",
                groups=[MatchStatsGroup(title="Statistiche Hockey NHL", rows=rows)],
                providerSource=self.name,
            )
        ]

    def getLineups(self, match_id: Any, **kwargs: Any) -> Dict[str, Any]:
        return {"home": [], "away": []}
