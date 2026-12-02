"""OpenF1 live Motorsport adapter (api.openf1.org/v1, sport_type=7)."""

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


class OpenF1Provider(SportDataProvider):
    """Official OpenF1 telemetry/race_control/pit/intervals/weather adapter."""

    name = "openf1"
    official = True
    supported_sports = {7}

    def __init__(self, base_url: str = "https://api.openf1.org/v1", session: Optional[requests.Session] = None, enabled: bool = True) -> None:
        super().__init__(enabled=enabled)
        self.base_url = base_url.rstrip("/")
        self.session = session or requests.Session()

    def _get(self, path: str, params: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
        r = self.session.get(f"{self.base_url}{path}", params=params, timeout=(4, 9))
        r.raise_for_status()
        data = r.json()
        return data if isinstance(data, list) else []

    def getLiveMatch(self, match_ref: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        ms = int(match_ref.get("match_date_ms") or 0)
        year = datetime.fromtimestamp(ms / 1000.0, tz=timezone.utc).year if ms > 0 else datetime.now(timezone.utc).year
        sessions = self._get("/sessions", {"year": year})
        cands = []
        for s in sessions:
            sk = s.get("session_key")
            if not sk:
                continue
            title = f"{s.get('country_name') or ''} {s.get('circuit_short_name') or ''} {s.get('session_name') or ''}".strip()
            start_ts = 0.0
            if s.get("date_start"):
                try:
                    start_ts = datetime.fromisoformat(str(s["date_start"]).replace("Z", "+00:00")).timestamp()
                except Exception:
                    pass
            cands.append({
                "provider_match_id": str(sk),
                "title": title,
                "home": title,
                "away": "",
                "start_ts": start_ts,
                "league_name": "Formula 1",
            })
        best = pick_best_candidate(match_ref, cands, min_confidence=0.48)
        if not best:
            return None
        cand, conf = best
        return {"provider_match_id": cand["provider_match_id"], "confidence": conf}

    def _driver_map(self, session_key: Any) -> Dict[int, Dict[str, Any]]:
        drivers = self._get("/drivers", {"session_key": session_key})
        out: Dict[int, Dict[str, Any]] = {}
        for d in drivers:
            num = d.get("driver_number")
            if num is not None:
                out[int(num)] = d
        return out

    def getEvents(self, match_id: Any, **kwargs: Any) -> List[MatchEvent]:
        sk = str(match_id)
        drv_map = self._driver_map(sk)
        out: List[MatchEvent] = []

        # 1. Race Control (flags, safety car, VSC, penalties, DRS, start)
        for idx, rc in enumerate(self._get("/race_control", {"session_key": sk})):
            msg = str(rc.get("message") or rc.get("category") or "").strip()
            low = msg.lower()
            cat = str(rc.get("category") or "").lower()
            flag = str(rc.get("flag") or "").upper()
            if "safety car" in cat or "safety car" in low or "vsc" in low:
                etype, imp = "safety_car", 3
            elif "penalty" in low or "time penalty" in low:
                etype, imp = "penalty", 2
            elif "lights out" in low or "race started" in low or "green light" in low:
                etype, imp = "period_start", 3
            elif flag in ("RED", "YELLOW", "DOUBLE YELLOW", "CHEQUERED") or cat == "flag":
                etype, imp = "flag", 3 if flag == "RED" else 2
            else:
                etype, imp = "other", 1

            dnum = rc.get("driver_number")
            dname = (drv_map.get(int(dnum)) or {}).get("name_acronym") if dnum is not None else None
            lap = rc.get("lap_number")
            out.append(
                MatchEvent(
                    id=f"f1_rc_{sk}_{idx}",
                    sport=7,
                    type=etype,
                    subtype=flag or cat or None,
                    matchClock=MatchClock(period="Gara", minute=int(lap) if lap is not None else None),
                    wallClockUtc=rc.get("date"),
                    player=dname,
                    description=msg,
                    importance=imp,
                    providerSource=self.name,
                    raw=rc,
                )
            )

        # 2. Pit stops
        for idx, pit in enumerate(self._get("/pit", {"session_key": sk})):
            dnum = pit.get("driver_number")
            dname = (drv_map.get(int(dnum)) or {}).get("name_acronym") or f"#{dnum}"
            dur = pit.get("pit_duration")
            lap = pit.get("lap_number")
            dur_s = f" ({dur}s)" if dur is not None else ""
            out.append(
                MatchEvent(
                    id=f"f1_pit_{sk}_{idx}",
                    sport=7,
                    type="pit_stop",
                    matchClock=MatchClock(period="Gara", minute=int(lap) if lap is not None else None),
                    wallClockUtc=pit.get("date"),
                    player=dname,
                    description=f"Pit Stop {dname}{dur_s}",
                    importance=2,
                    providerSource=self.name,
                    raw=pit,
                )
            )

        # 3. Optional team radio highlights
        try:
            radios = self._get("/team_radio", {"session_key": sk})
            for idx, rad in enumerate(radios[-8:]):
                dnum = rad.get("driver_number")
                dname = (drv_map.get(int(dnum)) or {}).get("name_acronym") or f"#{dnum}"
                out.append(
                    MatchEvent(
                        id=f"f1_rad_{sk}_{idx}",
                        sport=7,
                        type="other",
                        subtype="team_radio",
                        matchClock=MatchClock(period="Gara"),
                        wallClockUtc=rad.get("date"),
                        player=dname,
                        description=f"Team Radio: {dname}",
                        importance=1,
                        providerSource=self.name,
                        raw=rad,
                    )
                )
        except Exception:
            pass

        out.sort(key=lambda e: str(e.wallClockUtc or ""))
        return out

    def getStats(self, match_id: Any, **kwargs: Any) -> List[MatchStats]:
        sk = str(match_id)
        positions = self._get("/position", {"session_key": sk})
        intervals = self._get("/intervals", {"session_key": sk})
        weather = self._get("/weather", {"session_key": sk})
        drv_map = self._driver_map(sk)

        latest_pos: Dict[int, Dict[str, Any]] = {}
        for p in positions:
            if p.get("driver_number") is not None:
                latest_pos[int(p["driver_number"])] = p
        ordered = sorted(latest_pos.values(), key=lambda x: int(x.get("position") or 99))

        latest_int: Dict[int, Dict[str, Any]] = {}
        for iv in intervals:
            if iv.get("driver_number") is not None:
                latest_int[int(iv["driver_number"])] = iv

        standings_rows: List[MatchStatsRow] = []
        for p in ordered[:10]:
            dnum = int(p["driver_number"])
            drv = drv_map.get(dnum) or {}
            acr = drv.get("name_acronym") or f"#{dnum}"
            iv = latest_int.get(dnum) or {}
            gap = iv.get("gap_to_leader")
            gap_str = f"+{gap}s" if gap not in (None, 0, "0") else "LEADER"
            standings_rows.append(
                MatchStatsRow(label=f"P{p.get('position')} {acr}", home=gap_str, away=drv.get("team_name") or "")
            )

        weather_rows: List[MatchStatsRow] = []
        if weather:
            w = weather[-1]
            for fld, lbl, unit in [
                ("track_temperature", "Temp. Pista", "°C"),
                ("air_temperature", "Temp. Aria", "°C"),
                ("humidity", "Umidità", "%"),
                ("wind_speed", "Vento", "m/s"),
                ("rainfall", "Pioggia", None),
            ]:
                if w.get(fld) is not None:
                    weather_rows.append(MatchStatsRow(label=lbl, home=w.get(fld), away="", unit=unit))

        groups = []
        if standings_rows:
            groups.append(MatchStatsGroup(title="Classifica Live & Intervalli", rows=standings_rows))
        if weather_rows:
            groups.append(MatchStatsGroup(title="Meteo Circuito", rows=weather_rows))
        if not groups:
            return []
        return [MatchStats(period="race", groups=groups, providerSource=self.name)]

    def getLineups(self, match_id: Any, **kwargs: Any) -> Dict[str, Any]:
        sk = str(match_id)
        drv_map = self._driver_map(sk)
        positions = self._get("/position", {"session_key": sk})
        intervals = self._get("/intervals", {"session_key": sk})
        stints = self._get("/stints", {"session_key": sk})
        laps = self._get("/laps", {"session_key": sk})

        latest_pos: Dict[int, int] = {}
        for p in positions:
            if p.get("driver_number") is not None and p.get("position") is not None:
                latest_pos[int(p["driver_number"])] = int(p["position"])
        latest_int = {int(iv["driver_number"]): iv for iv in intervals if iv.get("driver_number") is not None}
        latest_stint = {int(st["driver_number"]): st for st in stints if st.get("driver_number") is not None}
        latest_lap = {int(lp["driver_number"]): lp for lp in laps if lp.get("driver_number") is not None}

        rows = []
        leader_num = None
        for dnum, pos in sorted(latest_pos.items(), key=lambda kv: kv[1]):
            if pos == 1 and leader_num is None:
                leader_num = dnum
            drv = drv_map.get(dnum) or {}
            iv = latest_int.get(dnum) or {}
            st = latest_stint.get(dnum) or {}
            lp = latest_lap.get(dnum) or {}
            rows.append({
                "Pos": pos,
                "Pilota": drv.get("name_acronym") or drv.get("full_name") or f"#{dnum}",
                "Team": drv.get("team_name") or "",
                "Gap": iv.get("gap_to_leader") if iv.get("gap_to_leader") is not None else "0.0",
                "Gomma": st.get("compound") or "",
                "Giro": lp.get("lap_number") or "",
                "Ultimo Giro": lp.get("lap_duration") or "",
            })

        f1_telemetry: Dict[str, Any] = {}
        if leader_num is not None:
            try:
                cdata = self._get("/car_data", {"session_key": sk, "driver_number": leader_num})
                if cdata:
                    last_c = cdata[-1]
                    drs_val = int(last_c.get("drs") or 0)
                    f1_telemetry = {
                        "driver": (drv_map.get(leader_num) or {}).get("name_acronym") or f"#{leader_num}",
                        "speed_kmh": last_c.get("speed"),
                        "n_gear": last_c.get("n_gear"),
                        "drs_active": drs_val in (10, 12, 14),
                    }
            except Exception:
                pass

        tables = (
            [{"title": "Classifica & Gomme F1", "columns": ["Pos", "Pilota", "Team", "Gap", "Gomma", "Giro", "Ultimo Giro"], "rows": rows}]
            if rows
            else []
        )
        return {"home": [], "away": [], "tables": tables, "f1_telemetry": f1_telemetry}
