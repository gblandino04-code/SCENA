"""Primary Match Center provider backed by FCTV33's existing endpoints."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from ..models import (
    MatchClock,
    MatchEvent,
    MatchStats,
    MatchStatsGroup,
    MatchStatsRow,
    SportDataProvider,
)


def _pb_int(fields: Dict[int, Any], num: int, default: int = 0, signed: bool = False) -> int:
    items = fields.get(num)
    if not items:
        return default
    wt, val = items[-1]
    if wt != 0:
        return default
    if signed and val >= (1 << 63):
        return val - (1 << 64)
    return val


def _pb_str(fields: Dict[int, Any], num: int, default: str = "") -> str:
    items = fields.get(num)
    if not items:
        return default
    wt, val = items[-1]
    if wt == 2 and isinstance(val, (bytes, bytearray)):
        return bytes(val).decode("utf-8", errors="ignore")
    return default


def _pb_decode(buf: bytes) -> Dict[int, List[Tuple[int, Any]]]:
    fields: Dict[int, List[Tuple[int, Any]]] = {}
    pos = 0
    n = len(buf)
    while pos < n:
        tag = 0
        shift = 0
        while pos < n:
            b = buf[pos]
            pos += 1
            tag |= (b & 0x7F) << shift
            if not (b & 0x80):
                break
            shift += 7
        fnum = tag >> 3
        wt = tag & 0x07
        if fnum == 0:
            break
        if wt == 0:
            val = 0
            shift = 0
            while pos < n:
                b = buf[pos]
                pos += 1
                val |= (b & 0x7F) << shift
                if not (b & 0x80):
                    break
                shift += 7
        elif wt == 1:
            val = buf[pos:pos + 8]
            pos += 8
        elif wt == 2:
            length = 0
            shift = 0
            while pos < n:
                b = buf[pos]
                pos += 1
                length |= (b & 0x7F) << shift
                if not (b & 0x80):
                    break
                shift += 7
            val = buf[pos:pos + length]
            pos += length
        elif wt == 5:
            val = buf[pos:pos + 4]
            pos += 4
        else:
            break
        fields.setdefault(fnum, []).append((wt, val))
    return fields


def _pb_msg(fields: Dict[int, Any], num: int) -> Dict[int, Any]:
    items = fields.get(num)
    if not items:
        return {}
    wt, val = items[-1]
    if wt == 2 and val:
        return _pb_decode(bytes(val))
    return {}


def _pb_repeated_msg(fields: Dict[int, Any], num: int) -> List[Dict[int, Any]]:
    out = []
    for wt, val in fields.get(num, []):
        if wt == 2 and val:
            out.append(_pb_decode(bytes(val)))
    return out


def _pb_map_int_str(fields: Dict[int, Any], num: int) -> Dict[int, str]:
    out: Dict[int, str] = {}
    for entry in _pb_repeated_msg(fields, num):
        k = _pb_int(entry, 1, 0, signed=True)
        v = _pb_str(entry, 2, "")
        out[k] = v
    return out


def _pick_localized_name(name_map: Dict[int, str], lang_id: int = 8) -> str:
    if not name_map:
        return ""
    for k in (lang_id, 0, 1, 2):
        if k in name_map and name_map[k]:
            return name_map[k]
    for v in name_map.values():
        if v:
            return v
    return ""


# Real observed FCTV33 event codes (101..109, 10001..10005) + legacy 1..9 codes
_FCTV_EVENT_MAP: Dict[int, Tuple[str, Optional[str], int, str]] = {
    101: ("goal", None, 3, "Gol"),
    1: ("goal", None, 3, "Gol"),
    102: ("penalty_goal", "penalty", 3, "Gol su Rigore"),
    6: ("penalty_goal", "penalty", 3, "Gol su Rigore"),
    103: ("penalty_missed", "penalty", 2, "Rigore Sbagliato"),
    5: ("penalty_missed", "penalty", 2, "Rigore Sbagliato"),
    104: ("own_goal", "own_goal", 3, "Autogol"),
    7: ("own_goal", "own_goal", 3, "Autogol"),
    105: ("substitution", None, 1, "Sostituzione"),
    4: ("substitution", None, 1, "Sostituzione"),
    106: ("yellow_card", None, 2, "Cartellino Giallo"),
    2: ("yellow_card", None, 2, "Cartellino Giallo"),
    107: ("red_card", None, 3, "Cartellino Rosso"),
    3: ("red_card", None, 3, "Cartellino Rosso"),
    108: ("second_yellow", "red_card", 3, "Secondo Giallo"),
    8: ("second_yellow", "red_card", 3, "Secondo Giallo"),
    109: ("var", None, 3, "VAR"),
    9: ("var", None, 3, "VAR"),
    10001: ("period_start", "kickoff", 2, "Calcio d'inizio"),
    10002: ("period_end", "whistle", 2, "Fine tempi regolamentari"),
    10003: ("halftime", "1H_end", 2, "Intervallo"),
    10004: ("period_start", "2H_start", 2, "Inizio 2° Tempo"),
    10005: ("period_end", "fulltime", 2, "Fine Partita"),
}


# Stat type ID -> (group_title, label, unit)
_FCTV_STAT_MAP: Dict[int, Tuple[str, str, Optional[str]]] = {
    100: ("Possesso & Ritmo", "Possesso Palla", "%"),
    101: ("Attacco & Tiri", "Attacchi", None),
    102: ("Attacco & Tiri", "Attacchi Pericolosi", None),
    103: ("Attacco & Tiri", "Calci d'Angolo", None),
    104: ("Attacco & Tiri", "Tiri Totali", None),
    105: ("Attacco & Tiri", "Tiri in Porta", None),
    106: ("Attacco & Tiri", "Tiri Fuori", None),
    107: ("Attacco & Tiri", "Tiri Fuori / Respinti", None),
    108: ("Disciplina & Difesa", "Cartellini Rossi", None),
    109: ("Disciplina & Difesa", "Cartellini Gialli", None),
    110: ("Disciplina & Difesa", "Parate", None),
    111: ("Disciplina & Difesa", "Falli", None),
    112: ("Disciplina & Difesa", "Fuorigioco", None),
    154: ("Attacco & Tiri", "Calci d'Angolo / Occasioni", None),
    155: ("Attacco & Tiri", "Tiri / Azioni d'Attacco", None),
}


def parse_fctv_clock(minute_raw: str, etype: int = 0) -> MatchClock:
    """Convert FCTV minute strings like '45+2' or '' into structured MatchClock."""
    txt = str(minute_raw or "").strip().rstrip("'")
    if etype == 10001 and not txt:
        return MatchClock(period="1H", minute=0, second=None, added=None)
    if etype == 10003:
        m = re.match(r"^(\d+)(?:\+(\d+))?$", txt)
        minute_val = int(m.group(1)) if m else 45
        added_val = int(m.group(2)) if (m and m.group(2)) else None
        return MatchClock(period="HT", minute=minute_val, second=None, added=added_val)
    if etype == 10004 and not txt:
        return MatchClock(period="2H", minute=46, second=None, added=None)
    if etype in (10002, 10005):
        m = re.match(r"^(\d+)(?:\+(\d+))?$", txt)
        minute_val = int(m.group(1)) if m else 90
        added_val = int(m.group(2)) if (m and m.group(2)) else None
        return MatchClock(period="FT", minute=minute_val, second=None, added=added_val)

    m = re.match(r"^(\d+)(?:\+(\d+))?$", txt)
    if not m:
        return MatchClock(period="LIVE", minute=None, second=None, added=None)

    base = int(m.group(1))
    added = int(m.group(2)) if m.group(2) else None
    if base <= 45:
        period = "1H"
    elif base <= 90:
        period = "2H"
    else:
        period = "ET"
    return MatchClock(period=period, minute=base, second=None, added=added)


class FctvProvider(SportDataProvider):
    """Primary provider using the app's native FCTV33 Match Center API (match_id already known)."""

    name = "fctv33"
    official = True
    # Audit Phase 0 confirmed Match Center endpoints only support sport_type == 1 (Football)
    supported_sports = {1}

    def __init__(self, engine: Any = None, lang_id: int = 8, enabled: bool = True) -> None:
        super().__init__(enabled=enabled)
        self._engine = engine
        self.lang_id = int(lang_id)

    def _get_engine(self) -> Any:
        if self._engine is None:
            from vazn_gui import FctvEngine
            self._engine = FctvEngine()
        return self._engine

    def getLiveMatch(self, matchRef: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        if not self.enabled or not matchRef:
            return None
        match_id = matchRef.get("match_id")
        if not match_id:
            return None
        sport_type = int(matchRef.get("sport_type", 1) or 1)
        lang_id = int(matchRef.get("lang_id", self.lang_id) or self.lang_id)
        try:
            detail_m, _streams = self._get_engine().fetch_match_detail(match_id, sport_type, lang_id)
            return detail_m or dict(matchRef)
        except Exception:
            return dict(matchRef)

    def getEvents(self, matchId: Any, **ctx: Any) -> List[MatchEvent]:
        if not self.enabled or not matchId:
            return []
        sport_type = int(ctx.get("sport_type", 1) or 1)
        if sport_type not in self.supported_sports:
            return []
        has_data = ctx.get("has_data") or {}
        if has_data and has_data.get("event") is False and not ctx.get("force"):
            return []

        lang_id = int(ctx.get("lang_id", self.lang_id) or self.lang_id)
        try:
            pb = self._get_engine()._signed_get(
                103,
                "/api/match/event",
                {"matchId": int(matchId), "sportType": sport_type, "language": lang_id},
            )
        except Exception:
            return []

        events: List[MatchEvent] = []
        for idx, ev in enumerate(_pb_repeated_msg(pb, 1)):
            etype = _pb_int(ev, 3, 0)
            min_raw = _pb_str(ev, 4, "")
            score = _pb_str(ev, 5, "")
            desc_raw = _pb_str(ev, 6, "")
            side_int = _pb_int(ev, 7, 0)
            team_side = "home" if side_int == 1 else ("away" if side_int == 2 else None)

            player_name = self._extract_player_name(ev, 10, lang_id) or self._extract_player_name(ev, 20, lang_id)
            assist_name = self._extract_player_name(ev, 11, lang_id)
            sub_out = self._extract_player_name(ev, 30, lang_id)
            sub_in = self._extract_player_name(ev, 31, lang_id)

            mapped = _FCTV_EVENT_MAP.get(etype)
            if mapped:
                ev_type, subtype, importance, default_label = mapped
            else:
                ev_type, subtype, importance, default_label = (
                    "other",
                    f"fctv_{etype}",
                    1,
                    desc_raw or "Azione di gioco",
                )

            if ev_type == "substitution" and (sub_out or sub_in):
                player_label = f"{sub_in or '?'} ← {sub_out or '?'}"
                desc = f"Sostituzione: entra {sub_in or '?'}, esce {sub_out or '?'}"
            elif ev_type in ("goal", "penalty_goal", "own_goal"):
                p_main = player_name or desc_raw or ""
                player_label = p_main or None
                parts = [default_label]
                if p_main:
                    parts.append(p_main)
                if assist_name:
                    parts.append(f"(assist {assist_name})")
                if score:
                    parts.append(f"[{score}]")
                desc = " ".join(parts)
            else:
                player_label = player_name or None
                parts = [default_label]
                if player_name:
                    parts.append(player_name)
                elif desc_raw and desc_raw != default_label:
                    parts.append(desc_raw)
                if score:
                    parts.append(f"[{score}]")
                desc = " - ".join([parts[0], " ".join(parts[1:])]) if len(parts) > 1 else parts[0]

            clock = parse_fctv_clock(min_raw, etype=etype)
            ev_id = f"fctv:{int(matchId)}:{idx}:{etype}:{min_raw or 'x'}:{side_int}"
            events.append(
                MatchEvent(
                    id=ev_id,
                    sport=sport_type,
                    type=ev_type,
                    subtype=subtype,
                    matchClock=clock,
                    wallClockUtc=None,
                    team=team_side,
                    player=player_label,
                    description=desc,
                    importance=importance,
                    providerSource=self.name,
                    raw={
                        "etype": etype,
                        "minute": min_raw,
                        "score": score,
                        "side": side_int,
                        "player": player_name,
                        "assist": assist_name,
                        "sub_out": sub_out,
                        "sub_in": sub_in,
                        "desc": desc_raw,
                    },
                )
            )
        return events

    def getStats(self, matchId: Any, **ctx: Any) -> List[MatchStats]:
        if not self.enabled or not matchId:
            return []
        sport_type = int(ctx.get("sport_type", 1) or 1)
        if sport_type not in self.supported_sports:
            return []
        has_data = ctx.get("has_data") or {}
        if (
            has_data
            and has_data.get("teamStats") is False
            and has_data.get("overviewStats") is False
            and not ctx.get("force")
        ):
            return []

        lang_id = int(ctx.get("lang_id", self.lang_id) or self.lang_id)
        try:
            pb = self._get_engine()._signed_get(
                104,
                "/api/match/statistic",
                {"matchId": int(matchId), "sportType": sport_type, "language": lang_id},
            )
        except Exception:
            return []

        grouped: Dict[str, List[MatchStatsRow]] = {}
        for st in _pb_repeated_msg(pb, 1):
            stype = _pb_int(st, 3, 0)
            # Only render fields actually present in payload
            if 10 not in st and 11 not in st:
                continue
            hv = _pb_int(st, 10, 0, signed=True)
            av = _pb_int(st, 11, 0, signed=True)
            gtitle, label, unit = _FCTV_STAT_MAP.get(stype, ("Altre Statistiche", f"Stat #{stype}", None))
            grouped.setdefault(gtitle, []).append(
                MatchStatsRow(label=label, home=hv, away=av, unit=unit)
            )

        if not grouped:
            return []

        ordered_titles = ["Possesso & Ritmo", "Attacco & Tiri", "Disciplina & Difesa", "Altre Statistiche"]
        groups: List[MatchStatsGroup] = []
        for title in ordered_titles:
            rows = grouped.get(title)
            if rows:
                groups.append(MatchStatsGroup(title=title, rows=rows))
        for title, rows in grouped.items():
            if title not in ordered_titles and rows:
                groups.append(MatchStatsGroup(title=title, rows=rows))

        return [
            MatchStats(
                period="full",
                groups=groups,
                providerSource=self.name,
                updatedAtUtc=datetime.now(timezone.utc).isoformat(),
            )
        ]

    def getLineups(self, matchId: Any, **ctx: Any) -> Dict[str, Any]:
        if not self.enabled or not matchId:
            return {"home": [], "away": [], "providerSource": self.name}
        sport_type = int(ctx.get("sport_type", 1) or 1)
        if sport_type not in self.supported_sports:
            return {"home": [], "away": [], "providerSource": self.name}
        has_data = ctx.get("has_data") or {}
        if has_data and has_data.get("lineup") is False and not ctx.get("force"):
            return {"home": [], "away": [], "providerSource": self.name}

        lang_id = int(ctx.get("lang_id", self.lang_id) or self.lang_id)
        try:
            pb = self._get_engine()._signed_get(
                106,
                "/api/match/lineup",
                {"matchId": int(matchId), "sportType": sport_type, "language": lang_id},
            )
        except Exception:
            return {"home": [], "away": [], "providerSource": self.name}

        def _parse_side(items: List[Dict[int, Any]]) -> List[Dict[str, Any]]:
            players = []
            for ln in items:
                p_pb = _pb_msg(ln, 1)
                pname = _pick_localized_name(_pb_map_int_str(p_pb, 3), lang_id) if p_pb else "Giocatore"
                pos_code = _pb_int(ln, 2, 0)
                app = _pb_int(ln, 4, 1)
                num = _pb_str(ln, 5, "")
                extra_pb = _pb_msg(p_pb, 80) if p_pb else {}
                players.append({
                    "name": pname,
                    "number": num,
                    "starter": app != 2,
                    "positionCode": pos_code,
                    "metaId": _pb_int(extra_pb, 1, 0) if extra_pb else None,
                })
            return players

        return {
            "home": _parse_side(_pb_repeated_msg(pb, 1)),
            "away": _parse_side(_pb_repeated_msg(pb, 2)),
            "providerSource": self.name,
        }

    @staticmethod
    def _extract_player_name(ev_pb: Dict[int, Any], field_num: int, lang_id: int) -> str:
        sub = _pb_msg(ev_pb, field_num)
        if not sub:
            return ""
        return _pick_localized_name(_pb_map_int_str(sub, 3), lang_id)
