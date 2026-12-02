"""The Racing API adapter for Horse Racing (sport_type=90, subtype='racing'). Racecards & results only."""

from __future__ import annotations

import os
from typing import Any, Dict, List, Optional

import requests

from ..matcher import pick_best_candidate
from ..models import (
    MatchEvent,
    MatchStats,
    MatchStatsGroup,
    MatchStatsRow,
    SportDataProvider,
)


class TheRacingApiProvider(SportDataProvider):
    """Official The Racing API adapter (results/racecard only, zero fabricated live in-race events)."""

    name = "theracingapi"
    official = True
    supported_sports = {90}

    def __init__(self, base_url: str = "https://api.theracingapi.com/v1", session: Optional[requests.Session] = None, enabled: bool = True) -> None:
        super().__init__(enabled=enabled)
        self.base_url = base_url.rstrip("/")
        self.session = session or requests.Session()
        self._race_cache: Dict[str, Dict[str, Any]] = {}

    def _auth(self) -> tuple[str, str]:
        return (
            os.environ.get("RACING_API_USER") or "",
            os.environ.get("RACING_API_PASS") or "",
        )

    def _get(self, path: str, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        u, p = self._auth()
        if not u or not p:
            raise RuntimeError("RACING_API_USER / RACING_API_PASS non configurati nelle variabili d'ambiente")
        r = self.session.get(f"{self.base_url}{path}", params=params, auth=(u, p), timeout=(4, 8))
        r.raise_for_status()
        return r.json()

    def getLiveMatch(self, match_ref: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        data = self._get("/racecards/standard")
        cands = []
        for rc in data.get("racecards") or []:
            rid = str(rc.get("race_id") or "")
            if not rid:
                continue
            title = f"{rc.get('course') or ''} {rc.get('race_name') or ''}".strip()
            cands.append({
                "provider_match_id": rid,
                "title": title,
                "home": title,
                "away": "",
                "league_name": rc.get("course") or "Ippica",
                "_raw": rc,
            })
        best = pick_best_candidate(match_ref, cands, min_confidence=0.45)
        if not best:
            return None
        cand, conf = best
        self._race_cache[cand["provider_match_id"]] = cand["_raw"]
        return {"provider_match_id": cand["provider_match_id"], "confidence": conf}

    def getEvents(self, match_id: Any, **kwargs: Any) -> List[MatchEvent]:
        # Explicitly documented contract: results/racecard only — NO live in-running events.
        return []

    def getStats(self, match_id: Any, **kwargs: Any) -> List[MatchStats]:
        rc = self._race_cache.get(str(match_id)) or {}
        rows = []
        for k, label in [("distance_f", "Distanza"), ("going", "Terreno"), ("surface", "Superficie")]:
            if rc.get(k):
                rows.append(MatchStatsRow(label=label, home=rc.get(k), away=""))
        if not rows:
            return []
        return [MatchStats(period="full", groups=[MatchStatsGroup(title="Racecard Ippica", rows=rows)], providerSource=self.name)]

    def getLineups(self, match_id: Any, **kwargs: Any) -> Dict[str, Any]:
        rc = self._race_cache.get(str(match_id)) or {}
        runners = rc.get("runners") or []
        rows = [
            {"#": r.get("number") or "", "Cavallo": r.get("horse") or "", "Fantino": r.get("jockey") or "", "Quota": r.get("odds") or ""}
            for r in runners
            if isinstance(r, dict) and r.get("horse")
        ]
        tables = [{"title": "Partenti / Racecard", "columns": ["#", "Cavallo", "Fantino", "Quota"], "rows": rows}] if rows else []
        return {"home": [], "away": [], "tables": tables}
