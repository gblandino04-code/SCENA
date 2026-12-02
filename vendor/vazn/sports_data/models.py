"""Normalized domain models and provider interface for VAZN sports data."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional, Set


@dataclass
class MatchClock:
    period: str = "1H"
    minute: Optional[int] = None
    second: Optional[int] = None
    added: Optional[int] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "period": self.period,
            "minute": self.minute,
            "second": self.second,
            "added": self.added,
        }


@dataclass
class MatchEvent:
    id: str
    sport: int
    type: str
    matchClock: MatchClock
    description: str
    importance: int = 1
    providerSource: str = ""
    subtype: Optional[str] = None
    wallClockUtc: Optional[str] = None
    team: Optional[str] = None
    player: Optional[str] = None
    raw: Optional[Dict[str, Any]] = None

    def __post_init__(self) -> None:
        self.importance = max(1, min(3, int(self.importance or 1)))

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "sport": self.sport,
            "type": self.type,
            "subtype": self.subtype,
            "matchClock": self.matchClock.to_dict() if isinstance(self.matchClock, MatchClock) else self.matchClock,
            "wallClockUtc": self.wallClockUtc,
            "team": self.team,
            "player": self.player,
            "description": self.description,
            "importance": self.importance,
            "providerSource": self.providerSource,
            "raw": self.raw,
        }


@dataclass
class MatchStatsRow:
    label: str
    home: Any
    away: Any
    unit: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        d: Dict[str, Any] = {
            "label": self.label,
            "home": self.home,
            "away": self.away,
        }
        if self.unit:
            d["unit"] = self.unit
        return d


@dataclass
class MatchStatsGroup:
    title: str
    rows: List[MatchStatsRow] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "title": self.title,
            "rows": [r.to_dict() if isinstance(r, MatchStatsRow) else r for r in self.rows],
        }


@dataclass
class MatchStats:
    period: str = "full"
    groups: List[MatchStatsGroup] = field(default_factory=list)
    providerSource: str = ""
    updatedAtUtc: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "period": self.period,
            "groups": [g.to_dict() if isinstance(g, MatchStatsGroup) else g for g in self.groups],
            "providerSource": self.providerSource,
            "updatedAtUtc": self.updatedAtUtc,
        }


class SportDataProvider(ABC):
    """Base adapter interface implemented by all sports data providers."""

    name: str = "base"
    official: bool = True
    supported_sports: Set[int] = set()

    def __init__(self, enabled: bool = True) -> None:
        self.enabled = bool(enabled)

    def supports(self, sport_type: int) -> bool:
        return self.enabled and (int(sport_type) in self.supported_sports)

    @abstractmethod
    def getLiveMatch(self, matchRef: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Resolve/fetch normalized match info from an app match reference."""

    @abstractmethod
    def getEvents(self, matchId: Any, **ctx: Any) -> List[MatchEvent]:
        """Return normalized MatchEvent list for a provider match ID."""

    @abstractmethod
    def getStats(self, matchId: Any, **ctx: Any) -> List[MatchStats]:
        """Return normalized MatchStats per period for a provider match ID."""

    @abstractmethod
    def getLineups(self, matchId: Any, **ctx: Any) -> Dict[str, Any]:
        """Return normalized home/away lineups when available."""
