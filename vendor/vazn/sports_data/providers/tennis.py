"""Official Sportradar Tennis v3 adapter (key via SPORTRADAR_KEY, fallback Sofascore)."""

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


class SportradarTennisProvider(SportDataProvider):
    """Official Sportradar Tennis point-by-point summary & timeline adapter."""

    name = "sportradar_tennis"
    official = True
    supported_sports = {3}

    def __init__(self, base_url: str = "https://api.sportradar.com/tennis/trial/v3/en", session: Optional[requests.Session] = None, enabled: bool = True) -> None:
        super().__init__(enabled=enabled)
        self.base_url = base_url.rstrip("/")
        self.session = session or requests.Session()

    def _key(self) -> str:
        return (os.environ.get("SPORTRADAR_KEY") or "").strip()

    def _get(self, path: str) -> Dict[str, Any]:
        key = self._key()
        if not key:
            raise RuntimeError("SPORTRADAR_KEY non configurata nelle variabili d'ambiente")
        r = self.session.get(f"{self.base_url}{path}", params={"api_key": key}, timeout=(4, 9))
        r.raise_for_status()
        return r.json()

    def getLiveMatch(self, match_ref: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        data = self._get("/schedules/live/summaries.json")
        cands = []
        for item in data.get("summaries") or []:
            se = item.get("sport_event") or {}
            sid = se.get("id")
            if not sid:
                continue
            comps = se.get("competitors") or []
            cands.append({
                "provider_match_id": sid,
                "home": comps[0].get("name", "") if len(comps) > 0 else "",
                "away": comps[1].get("name", "") if len(comps) > 1 else "",
                "league_name": ((se.get("sport_event_context") or {}).get("competition") or {}).get("name") or "Tennis",
            })
        best = pick_best_candidate(match_ref, cands)
        if not best:
            return None
        cand, conf = best
        return {"provider_match_id": cand["provider_match_id"], "confidence": conf}

    def getEvents(self, match_id: Any, **kwargs: Any) -> List[MatchEvent]:
        tl = self._get(f"/sport_events/{match_id}/timeline.json")
        out: List[MatchEvent] = []
        for idx, ev in enumerate(tl.get("timeline") or []):
            t = str(ev.get("type") or "")
            if t == "break_point":
                etype, imp = "break_point", 2
            elif t == "set_ended":
                etype, imp = "set_won", 3
            elif t == "tiebreak_started":
                etype, imp = "tiebreak", 2
            elif t == "medical_timeout":
                etype, imp = "medical_timeout", 2
            else:
                etype, imp = "other", 1
            out.append(
                MatchEvent(
                    id=f"sr_ten_{ev.get('id') or idx}",
                    sport=3,
                    type=etype,
                    subtype=t or None,
                    matchClock=MatchClock(period=f"set{ev.get('period') or 1}"),
                    wallClockUtc=ev.get("time"),
                    team="home" if ev.get("competitor") == "home" else ("away" if ev.get("competitor") == "away" else None),
                    description=str(ev.get("description") or t.replace("_", " ").title()),
                    importance=imp,
                    providerSource=self.name,
                    raw=ev,
                )
            )
        return out

    def getStats(self, match_id: Any, **kwargs: Any) -> List[MatchStats]:
        data = self._get(f"/sport_events/{match_id}/summary.json")
        totals = ((data.get("statistics") or {}).get("totals") or {}).get("competitors") or []
        if len(totals) < 2:
            return []
        st0 = (totals[0].get("statistics") or {})
        st1 = (totals[1].get("statistics") or {})
        rows = []
        for key, label in [
            ("aces", "Ace"),
            ("double_faults", "Doppi Falli"),
            ("first_serve_points_won", "Punti 1ª Servizio"),
            ("second_serve_points_won", "Punti 2ª Servizio"),
            ("breakpoints_won", "Palle Break Vinte"),
            ("winners", "Vincenti"),
            ("unforced_errors", "Errori Non Forzati"),
        ]:
            if st0.get(key) is None and st1.get(key) is None:
                continue
            rows.append(MatchStatsRow(label=label, home=st0.get(key), away=st1.get(key)))
        if not rows:
            return []
        return [MatchStats(period="full", groups=[MatchStatsGroup(title="Statistiche Tennis", rows=rows)], providerSource=self.name)]

    def getLineups(self, match_id: Any, **kwargs: Any) -> Dict[str, Any]:
        return {"home": [], "away": []}
