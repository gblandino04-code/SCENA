"""Cricket providers: Sportmonks (official, ball-by-ball) + CricketData.org fallback."""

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


class SportmonksCricketProvider(SportDataProvider):
    """Official Sportmonks Cricket API v2.0 adapter (token via SPORTMONKS_TOKEN)."""

    name = "sportmonks_cricket"
    official = True
    supported_sports = {6}

    def __init__(self, base_url: str = "https://cricket.sportmonks.com/api/v2.0", session: Optional[requests.Session] = None, enabled: bool = True) -> None:
        super().__init__(enabled=enabled)
        self.base_url = base_url.rstrip("/")
        self.session = session or requests.Session()

    def _token(self) -> str:
        return (os.environ.get("SPORTMONKS_TOKEN") or "").strip()

    def _get(self, path: str, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        tok = self._token()
        if not tok:
            raise RuntimeError("SPORTMONKS_TOKEN non configurato nelle variabili d'ambiente")
        q = dict(params or {})
        q["api_token"] = tok
        r = self.session.get(f"{self.base_url}{path}", params=q, timeout=(4, 9))
        r.raise_for_status()
        return r.json()

    def getLiveMatch(self, match_ref: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        data = self._get("/livescores")
        cands = []
        for fx in data.get("data") or []:
            fid = fx.get("id")
            if not fid:
                continue
            loc = (fx.get("localteam") or {}).get("name") or ""
            vis = (fx.get("visitorteam") or {}).get("name") or ""
            cands.append({
                "provider_match_id": str(fid),
                "home": loc,
                "away": vis,
                "league_name": (fx.get("league") or {}).get("name") or "Cricket",
            })
        best = pick_best_candidate(match_ref, cands)
        if not best:
            return None
        cand, conf = best
        return {"provider_match_id": cand["provider_match_id"], "confidence": conf}

    def _fixture(self, match_id: Any) -> Dict[str, Any]:
        data = self._get(f"/fixtures/{match_id}", {"include": "balls,batting,bowling,runs,localteam,visitorteam"})
        return data.get("data") or {}

    def getEvents(self, match_id: Any, **kwargs: Any) -> List[MatchEvent]:
        fx = self._fixture(match_id)
        out: List[MatchEvent] = []
        for idx, b in enumerate(fx.get("balls") or []):
            score_info = b.get("score") or {}
            runs = int(score_info.get("runs") or 0)
            is_wkt = bool(score_info.get("is_wicket") or b.get("wicket"))
            six = bool(score_info.get("six") or runs == 6)
            four = bool(score_info.get("four") or runs == 4)
            if is_wkt:
                etype, imp = "wicket", 3
            elif six:
                etype, imp = "boundary_6", 2
            elif four:
                etype, imp = "boundary_4", 2
            else:
                etype, imp = "other", 1

            ball_num = b.get("ball")
            over_int = int(float(ball_num)) if ball_num is not None else None
            batsman = (b.get("batsman") or {}).get("fullname")
            desc = str(score_info.get("name") or f"Over {ball_num}: {runs} runs")
            out.append(
                MatchEvent(
                    id=f"sm_ball_{b.get('id') or idx}",
                    sport=6,
                    type=etype,
                    matchClock=MatchClock(period=str(b.get("scoreboard") or "S1"), minute=over_int),
                    player=batsman,
                    description=desc,
                    importance=imp,
                    providerSource=self.name,
                    raw=b,
                )
            )
        return out

    def getStats(self, match_id: Any, **kwargs: Any) -> List[MatchStats]:
        fx = self._fixture(match_id)
        runs_list = fx.get("runs") or []
        rows = []
        if runs_list:
            r0 = runs_list[0] if len(runs_list) >= 1 else {}
            r1 = runs_list[1] if len(runs_list) >= 2 else {}
            rows.append(MatchStatsRow(label="Punteggio / Wicket", home=f"{r0.get('score', '-')}/{r0.get('wickets', '-')}", away=f"{r1.get('score', '-')}/{r1.get('wickets', '-')}"))
            if r0.get("overs") is not None or r1.get("overs") is not None:
                rows.append(MatchStatsRow(label="Overs", home=r0.get("overs"), away=r1.get("overs")))
        if not rows:
            return []
        return [MatchStats(period="full", groups=[MatchStatsGroup(title="Innings & Run Rate", rows=rows)], providerSource=self.name)]

    def getLineups(self, match_id: Any, **kwargs: Any) -> Dict[str, Any]:
        fx = self._fixture(match_id)
        bat_rows = []
        for b in fx.get("batting") or []:
            bat_rows.append({
                "Giocatore": (b.get("batsman") or {}).get("fullname") or b.get("player_id") or "",
                "R": b.get("score", 0),
                "B": b.get("ball", 0),
                "4s": b.get("four_x", 0),
                "6s": b.get("six_x", 0),
                "SR": b.get("rate", 0),
            })
        tables = [{"title": "Scorecard Batting", "columns": ["Giocatore", "R", "B", "4s", "6s", "SR"], "rows": bat_rows}] if bat_rows else []
        return {"home": [], "away": [], "tables": tables}


class CricketDataProvider(SportDataProvider):
    """Official CricketData.org (cricapi.com/v1) fallback provider (key via CRICKETDATA_KEY)."""

    name = "cricketdata"
    official = True
    supported_sports = {6}

    def __init__(self, base_url: str = "https://api.cricapi.com/v1", session: Optional[requests.Session] = None, enabled: bool = True) -> None:
        super().__init__(enabled=enabled)
        self.base_url = base_url.rstrip("/")
        self.session = session or requests.Session()

    def _key(self) -> str:
        return (os.environ.get("CRICKETDATA_KEY") or "").strip()

    def _get(self, path: str, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        key = self._key()
        if not key:
            raise RuntimeError("CRICKETDATA_KEY non configurata nelle variabili d'ambiente")
        q = dict(params or {})
        q["apikey"] = key
        r = self.session.get(f"{self.base_url}{path}", params=q, timeout=(4, 9))
        r.raise_for_status()
        return r.json()

    def getLiveMatch(self, match_ref: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        data = self._get("/currentMatches", {"offset": 0})
        cands = []
        for m in data.get("data") or []:
            teams = m.get("teams") or []
            cands.append({
                "provider_match_id": str(m.get("id") or ""),
                "home": teams[0] if len(teams) > 0 else m.get("name", ""),
                "away": teams[1] if len(teams) > 1 else "",
                "league_name": m.get("matchType") or "Cricket",
            })
        best = pick_best_candidate(match_ref, cands)
        if not best:
            return None
        cand, conf = best
        return {"provider_match_id": cand["provider_match_id"], "confidence": conf}

    def getEvents(self, match_id: Any, **kwargs: Any) -> List[MatchEvent]:
        data = self._get("/match_bbb", {"id": str(match_id)})
        bbb = (data.get("data") or {}).get("bbb") or []
        out = []
        for idx, b in enumerate(bbb):
            runs = int(b.get("r") or 0)
            is_wkt = bool(b.get("w") or b.get("wicket"))
            etype = "wicket" if is_wkt else ("boundary_6" if runs == 6 else ("boundary_4" if runs == 4 else "other"))
            out.append(
                MatchEvent(
                    id=f"cdata_{match_id}_{idx}",
                    sport=6,
                    type=etype,
                    matchClock=MatchClock(period=str(b.get("inning") or "I1"), minute=int(float(b.get("over") or 0))),
                    player=b.get("batsman"),
                    description=str(b.get("comment") or f"Over {b.get('over')}: {runs}"),
                    importance=3 if is_wkt else (2 if runs in (4, 6) else 1),
                    providerSource=self.name,
                    raw=b,
                )
            )
        return out

    def getStats(self, match_id: Any, **kwargs: Any) -> List[MatchStats]:
        data = self._get("/match_scorecard", {"id": str(match_id)})
        scores = (data.get("data") or {}).get("score") or []
        if not scores:
            return []
        s0 = scores[0]
        s1 = scores[1] if len(scores) > 1 else {}
        rows = [
            MatchStatsRow(label="Punteggio", home=f"{s0.get('r', '-')}/{s0.get('w', '-')}", away=f"{s1.get('r', '-')}/{s1.get('w', '-')}" if s1 else "-"),
            MatchStatsRow(label="Overs", home=s0.get("o"), away=s1.get("o") if s1 else None),
        ]
        return [MatchStats(period="full", groups=[MatchStatsGroup(title="Cricket Scorecard", rows=rows)], providerSource=self.name)]

    def getLineups(self, match_id: Any, **kwargs: Any) -> Dict[str, Any]:
        return {"home": [], "away": []}
