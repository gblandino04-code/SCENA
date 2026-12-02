"""Lichess Official Broadcast API adapter for Chess (sport_type=90, subtype='chess')."""

from __future__ import annotations

import json
import re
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


class LichessBroadcastProvider(SportDataProvider):
    """Official Lichess.org Broadcast API adapter (public, zero key needed)."""

    name = "lichess_broadcast"
    official = True
    supported_sports = {90}

    def __init__(self, base_url: str = "https://lichess.org", session: Optional[requests.Session] = None, enabled: bool = True) -> None:
        super().__init__(enabled=enabled)
        self.base_url = base_url.rstrip("/")
        self.session = session or requests.Session()

    def supports(self, sport_type: int) -> bool:
        return self.enabled and int(sport_type) == 90

    def getLiveMatch(self, match_ref: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        r = self.session.get(
            f"{self.base_url}/api/broadcast",
            params={"nb": 25},
            headers={"Accept": "application/x-ndjson, application/json"},
            timeout=(4, 8),
        )
        r.raise_for_status()
        cands = []
        for ln in r.text.splitlines():
            ln = ln.strip()
            if not ln:
                continue
            try:
                obj = json.loads(ln)
            except Exception:
                continue
            tour = obj.get("tour") or {}
            rounds = obj.get("rounds") or []
            active_rnd = next((rn for rn in rounds if rn.get("ongoing")), rounds[-1] if rounds else None)
            if not active_rnd or not active_rnd.get("id"):
                continue
            title = str(tour.get("name") or "")
            cands.append({
                "provider_match_id": str(active_rnd["id"]),
                "title": f"{title} {active_rnd.get('name') or ''}".strip(),
                "home": title,
                "away": "",
                "league_name": "Chess Broadcast",
            })
        best = pick_best_candidate(match_ref, cands, min_confidence=0.45)
        if not best:
            return None
        cand, conf = best
        return {"provider_match_id": cand["provider_match_id"], "confidence": conf}

    def _fetch_round_pgn_games(self, round_id: Any) -> List[Dict[str, str]]:
        r = self.session.get(f"{self.base_url}/api/broadcast/round/{round_id}.pgn", timeout=(4, 9))
        r.raise_for_status()
        games: List[Dict[str, str]] = []
        blocks = re.split(r"\n\s*\n(?=\[Event )", r.text.strip())
        for blk in blocks:
            if not blk.strip():
                continue
            tags = dict(re.findall(r'^\[(\w+)\s+"([^"]*)"\]', blk, flags=re.MULTILINE))
            games.append({
                "white": tags.get("White", "?"),
                "black": tags.get("Black", "?"),
                "result": tags.get("Result", "*"),
                "opening": tags.get("Opening", ""),
                "moves": re.sub(r"^\[.*\]\s*$", "", blk, flags=re.MULTILINE).strip(),
            })
        return games

    def getEvents(self, match_id: Any, **kwargs: Any) -> List[MatchEvent]:
        games = self._fetch_round_pgn_games(match_id)
        out: List[MatchEvent] = []
        for idx, g in enumerate(games[:20]):
            res = g.get("result", "*")
            if res in ("1-0", "0-1", "1/2-1/2"):
                etype, imp = "finish", 2
                desc = f"{g['white']} vs {g['black']} → {res}"
            else:
                etype, imp = "other", 1
                desc = f"In corso: {g['white']} vs {g['black']}"
            out.append(
                MatchEvent(
                    id=f"lichess_{match_id}_{idx}",
                    sport=90,
                    type=etype,
                    matchClock=MatchClock(period="Round"),
                    player=g["white"],
                    description=desc,
                    importance=imp,
                    providerSource=self.name,
                    raw=g,
                )
            )
        return out

    def getStats(self, match_id: Any, **kwargs: Any) -> List[MatchStats]:
        games = self._fetch_round_pgn_games(match_id)
        if not games:
            return []
        finished = sum(1 for g in games if g["result"] in ("1-0", "0-1", "1/2-1/2"))
        ongoing = len(games) - finished
        rows = [
            MatchStatsRow(label="Scacchiere Totali", home=len(games), away=""),
            MatchStatsRow(label="Partite Terminate / In Corso", home=finished, away=ongoing),
        ]
        return [MatchStats(period="full", groups=[MatchStatsGroup(title="Lichess Round PGN", rows=rows)], providerSource=self.name)]

    def getLineups(self, match_id: Any, **kwargs: Any) -> Dict[str, Any]:
        games = self._fetch_round_pgn_games(match_id)
        rows = [
            {"Bianco": g["white"], "Nero": g["black"], "Esito": g["result"], "Apertura": g["opening"]}
            for g in games[:20]
        ]
        tables = [{"title": "Scacchiere Round", "columns": ["Bianco", "Nero", "Esito", "Apertura"], "rows": rows}] if rows else []
        return {"home": [], "away": [], "tables": tables}
