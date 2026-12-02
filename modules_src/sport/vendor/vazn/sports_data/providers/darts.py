"""Darts provider adapter (Sportradar PDC / dartsapi.com, sport_type=18)."""

from __future__ import annotations

import os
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


class DartsProvider(SportDataProvider):
    """PDC Darts adapter using DARTSAPI_KEY or SPORTRADAR_KEY from env."""

    name = "darts_api"
    official = True
    supported_sports = {18}

    def __init__(self, base_url: str = "https://api.dartsapi.com/v1", session: Optional[requests.Session] = None, enabled: bool = True) -> None:
        super().__init__(enabled=enabled)
        self.base_url = base_url.rstrip("/")
        self.session = session or requests.Session()

    def _key(self) -> str:
        return (os.environ.get("DARTSAPI_KEY") or os.environ.get("SPORTRADAR_KEY") or "").strip()

    def _get(self, path: str, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        key = self._key()
        if not key:
            raise RuntimeError("DARTSAPI_KEY / SPORTRADAR_KEY non configurata nelle variabili d'ambiente")
        r = self.session.get(f"{self.base_url}{path}", params=params, headers={"Authorization": f"Bearer {key}"}, timeout=(4, 8))
        r.raise_for_status()
        return r.json()

    def getLiveMatch(self, match_ref: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        data = self._get("/matches/live")
        cands = []
        for m in data.get("matches") or []:
            cands.append({
                "provider_match_id": str(m.get("id") or ""),
                "home": (m.get("player1") or {}).get("name") or m.get("home") or "",
                "away": (m.get("player2") or {}).get("name") or m.get("away") or "",
                "league_name": m.get("tournament") or "PDC Darts",
            })
        best = pick_best_candidate(match_ref, cands)
        if not best:
            return None
        cand, conf = best
        return {"provider_match_id": cand["provider_match_id"], "confidence": conf}

    def getEvents(self, match_id: Any, **kwargs: Any) -> List[MatchEvent]:
        data = self._get(f"/matches/{match_id}/events")
        out: List[MatchEvent] = []
        for idx, ev in enumerate(data.get("events") or []):
            t = str(ev.get("type") or "").lower()
            score_val = int(ev.get("score") or 0)
            if "nine" in t:
                etype, imp = "nine_darter", 3
            elif score_val == 180 or "180" in t:
                etype, imp = "180", 2
            elif "checkout" in t and score_val >= 100:
                etype, imp = "high_checkout", 3
            elif "leg" in t or "set" in t:
                etype, imp = "set_won", 2
            else:
                etype, imp = "other", 1
            out.append(
                MatchEvent(
                    id=f"darts_{match_id}_{idx}",
                    sport=18,
                    type=etype,
                    matchClock=MatchClock(period=f"Leg {ev.get('leg') or 1}"),
                    player=ev.get("player"),
                    description=str(ev.get("description") or f"{etype} {score_val or ''}".strip()),
                    importance=imp,
                    providerSource=self.name,
                    raw=ev,
                )
            )
        return out

    def getStats(self, match_id: Any, **kwargs: Any) -> List[MatchStats]:
        data = self._get(f"/matches/{match_id}/stats")
        p1 = data.get("player1") or {}
        p2 = data.get("player2") or {}
        rows = []
        for k, label, unit in [
            ("three_dart_avg", "Media a 3 Freccette", None),
            ("count_180", "180", None),
            ("count_140_plus", "140+", None),
            ("count_100_plus", "100+", None),
            ("checkout_pct", "Checkout %", "%"),
            ("highest_checkout", "Checkout Più Alto", None),
        ]:
            if p1.get(k) is None and p2.get(k) is None:
                continue
            rows.append(MatchStatsRow(label=label, home=p1.get(k), away=p2.get(k), unit=unit))
        if not rows:
            return []
        return [MatchStats(period="full", groups=[MatchStatsGroup(title="Statistiche Freccette", rows=rows)], providerSource=self.name)]

    def getLineups(self, match_id: Any, **kwargs: Any) -> Dict[str, Any]:
        return {"home": [], "away": []}
