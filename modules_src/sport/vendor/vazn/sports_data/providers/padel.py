"""Premier Padel public data adapter (sport_type=90, subtype='padel')."""

from __future__ import annotations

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


class PremierPadelProvider(SportDataProvider):
    """Premier Padel public live scoreboard adapter."""

    name = "premier_padel"
    official = True
    supported_sports = {90}

    def __init__(self, base_url: str = "https://www.premierpadel.com/api", session: Optional[requests.Session] = None, enabled: bool = True) -> None:
        super().__init__(enabled=enabled)
        self.base_url = base_url.rstrip("/")
        self.session = session or requests.Session()
        self._last_match: Dict[str, Dict[str, Any]] = {}

    def _get(self, path: str) -> Dict[str, Any]:
        r = self.session.get(f"{self.base_url}{path}", timeout=(4, 8))
        r.raise_for_status()
        return r.json()

    def getLiveMatch(self, match_ref: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        data = self._get("/matches/live")
        cands = []
        for m in data.get("matches") or []:
            mid = str(m.get("id") or "")
            if not mid:
                continue
            cands.append({
                "provider_match_id": mid,
                "home": m.get("team1") or "",
                "away": m.get("team2") or "",
                "league_name": m.get("tournament") or "Premier Padel",
                "_raw": m,
            })
        best = pick_best_candidate(match_ref, cands)
        if not best:
            return None
        cand, conf = best
        self._last_match[cand["provider_match_id"]] = cand["_raw"]
        return {"provider_match_id": cand["provider_match_id"], "confidence": conf}

    def getEvents(self, match_id: Any, **kwargs: Any) -> List[MatchEvent]:
        m = self._last_match.get(str(match_id)) or {}
        out: List[MatchEvent] = []
        for idx, s in enumerate(m.get("sets") or []):
            out.append(
                MatchEvent(
                    id=f"padel_{match_id}_s{idx+1}",
                    sport=90,
                    type="set_won",
                    matchClock=MatchClock(period=f"set{idx+1}"),
                    description=f"Set {idx+1}: {s.get('home', 0)}-{s.get('away', 0)}",
                    importance=2,
                    providerSource=self.name,
                    raw=s,
                )
            )
        return out

    def getStats(self, match_id: Any, **kwargs: Any) -> List[MatchStats]:
        m = self._last_match.get(str(match_id)) or {}
        st = m.get("stats") or {}
        rows = []
        for k, label in [("aces", "Ace"), ("winners", "Vincenti"), ("break_points", "Palle Break")]:
            pair = st.get(k)
            if isinstance(pair, (list, tuple)) and len(pair) >= 2:
                rows.append(MatchStatsRow(label=label, home=pair[0], away=pair[1]))
        if not rows:
            return []
        return [MatchStats(period="full", groups=[MatchStatsGroup(title="Statistiche Padel", rows=rows)], providerSource=self.name)]

    def getLineups(self, match_id: Any, **kwargs: Any) -> Dict[str, Any]:
        return {"home": [], "away": []}
