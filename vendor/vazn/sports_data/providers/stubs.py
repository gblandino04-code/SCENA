"""Stub provider for unverified sports (Golf, Ciclismo, Atletica, Badminton, Sci, Pattinaggio, Nuoto acque libere, Tennistavolo)."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from ..models import MatchEvent, MatchStats, SportDataProvider


class StubSportProvider(SportDataProvider):
    """Interface-ready stub provider returning 'nessun dato disponibile' without inventing events."""

    name = "stub_unverified"
    official = True
    supported_sports = {12, 15, 17, 19, 90}

    def getLiveMatch(self, match_ref: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        return None

    def getEvents(self, match_id: Any, **kwargs: Any) -> List[MatchEvent]:
        return []

    def getStats(self, match_id: Any, **kwargs: Any) -> List[MatchStats]:
        return []

    def getLineups(self, match_id: Any, **kwargs: Any) -> Dict[str, Any]:
        return {
            "home": [],
            "away": [],
            "message": "nessun dato disponibile",
        }
