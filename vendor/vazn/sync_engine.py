"""Video-to-Event SyncEngine supporting PDT UTC mapping, period anchors, manual offset & anti-spoiler."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from dvr_store import parse_iso_utc_ms


def parse_match_minute(val: Any) -> Optional[float]:
    """Extract numeric match minute from strings like \"70'\", \"45+2\", \"HT\", etc."""
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        return float(val) if val >= 0 else None
    s = str(val).strip().upper()
    if not s:
        return None
    if s in ("HT", "INT", "HALF TIME", "INTERVALLO"):
        return 45.0
    m = re.match(r"^(\d+)(?:\+(\d+))?", s)
    if not m:
        return None
    base = int(m.group(1))
    added = int(m.group(2) or 0)
    return float(base + added)


_PERIOD_DEFAULT_START_MIN = {
    "1H": 0,
    "HT": 45,
    "2H": 45,
    "ET": 90,
    "ET1": 90,
    "ET2": 105,
    "FT": 90,
    "Q1": 0,
    "Q2": 0,
    "Q3": 0,
    "Q4": 0,
    "P1": 0,
    "P2": 0,
    "P3": 0,
}


@dataclass
class SyncedMoment:
    event: Dict[str, Any]
    video_time_sec: Optional[float]
    in_dvr_buffer: bool
    strategy_used: str
    voided: bool = False
    label_hint: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "event": self.event,
            "videoTimeSec": self.video_time_sec,
            "inDvrBuffer": self.in_dvr_buffer,
            "strategyUsed": self.strategy_used,
            "voided": self.voided,
            "labelHint": self.label_hint,
        }


class SyncEngine:
    """Synchronizes sports provider events & stats onto the player's local DVR timeline."""

    def __init__(self, preroll_sec: float = 12.0) -> None:
        self.preroll_sec = max(0.0, float(preroll_sec))
        self.manual_offset_sec: float = 0.0
        self.period_anchors: Dict[str, Tuple[float, int]] = {}  # period -> (abs_video_sec, start_min)
        self._explicit_anchor_periods: set[str] = set()
        self._placed_times: Dict[str, float] = {}  # event_id -> stable abs_video_sec once rendered
        self._seen_goals: Dict[str, Dict[str, Any]] = {}  # event_id -> event dict
        self._voided_ids: set[str] = set()
        self._opened_match_minute: Optional[float] = None
        self._current_match_minute: Optional[float] = None
        self._pre_open_event_ids: Optional[set[str]] = None
        self._dvr_status: Dict[str, Any] = {
            "dvrStartSec": 0.0,
            "dvrEndSec": 0.0,
            "dvrDurationSec": 0.0,
            "earliestUtcMs": 0,
            "latestUtcMs": 0,
            "hasUpstreamPdt": False,
            "segments": [],
        }

    def reset(
        self,
        manual_offset_sec: float = 0.0,
        preroll_sec: Optional[float] = None,
        opened_match_minute: Optional[float] = None,
    ) -> None:
        self.manual_offset_sec = float(manual_offset_sec)
        if preroll_sec is not None:
            self.preroll_sec = max(0.0, float(preroll_sec))
        self.period_anchors.clear()
        self._explicit_anchor_periods.clear()
        self._placed_times.clear()
        self._seen_goals.clear()
        self._voided_ids.clear()
        self._opened_match_minute = parse_match_minute(opened_match_minute)
        self._current_match_minute = self._opened_match_minute
        self._pre_open_event_ids = None

    def set_current_match_minute(self, minute_val: Any) -> None:
        parsed = parse_match_minute(minute_val)
        if parsed is not None:
            if self._opened_match_minute is None:
                dvr_end = float(self._dvr_status.get("dvrEndSec", 0.0))
                self._opened_match_minute = max(0.0, parsed - (dvr_end / 60.0))
            self._current_match_minute = parsed

    def update_dvr_status(self, dvr_status: Dict[str, Any]) -> None:
        if dvr_status:
            self._dvr_status = dict(dvr_status)

    def set_manual_offset(self, offset_sec: float) -> None:
        new_off = float(offset_sec)
        delta = new_off - self.manual_offset_sec
        self.manual_offset_sec = new_off
        if abs(delta) > 1e-6:
            # User explicitly calibrated offset slider: shift anchored/placed positions consistently
            for eid in list(self._placed_times.keys()):
                self._placed_times[eid] += delta

    def set_period_anchor(self, period: str, player_rel_sec: float, period_start_min: Optional[int] = None) -> None:
        dvr_start = float(self._dvr_status.get("dvrStartSec", 0.0))
        abs_video_sec = dvr_start + float(player_rel_sec)
        p_min = int(period_start_min) if period_start_min is not None else _PERIOD_DEFAULT_START_MIN.get(period, 0)
        self.period_anchors[period] = (abs_video_sec, p_min)
        self._explicit_anchor_periods.add(period)

    def auto_detect_anchors(self, events: List[Dict[str, Any]], current_player_rel_sec: float) -> None:
        """Infer period anchors without falsely placing pre-open historical actions inside the VOD."""
        dvr_start = float(self._dvr_status.get("dvrStartSec", 0.0))
        dvr_dur = float(self._dvr_status.get("dvrDurationSec", 0.0))
        live_abs_sec = dvr_start + max(current_player_rel_sec, dvr_dur)

        # Capture events already present when stream opened (if live DVR is brand-new and no manual anchor yet)
        if self._pre_open_event_ids is None and not self._explicit_anchor_periods:
            if dvr_dur <= 15.0:
                self._pre_open_event_ids = {str(ev.get("id")) for ev in events if ev.get("id") is not None}
            else:
                self._pre_open_event_ids = set()

        for ev in events:
            ev_type = ev.get("type")
            clk = ev.get("matchClock") or {}
            period = str(clk.get("period") or "1H")
            if ev_type == "period_start" and period not in self.period_anchors:
                p_min = _PERIOD_DEFAULT_START_MIN.get(period, int(clk.get("minute") or 0))
                utc_ms = parse_iso_utc_ms(ev.get("wallClockUtc") or "")
                mapped = self.utc_ms_to_abs_video_sec(utc_ms) if utc_ms else None
                if mapped is not None:
                    self.period_anchors[period] = (mapped, p_min)
                elif str(ev.get("id")) not in (self._pre_open_event_ids or set()):
                    self.period_anchors[period] = (max(0.0, live_abs_sec - 30.0), p_min)

        # If we know the live match minute when stream opened (e.g. opened at 70' at DVR t=0.0s),
        # derive period anchors relative to t=0.0 so pre-open goals (e.g. 61') fall strictly BEFORE dvrStartSec!
        open_min = self._opened_match_minute
        if open_min is not None and not self._explicit_anchor_periods:
            if open_min > 45.0:
                if "2H" not in self.period_anchors:
                    self.period_anchors["2H"] = (-(open_min - 45.0) * 60.0, 45)
                if "1H" not in self.period_anchors:
                    self.period_anchors["1H"] = (-(open_min + 15.0) * 60.0, 0)
            else:
                if "1H" not in self.period_anchors:
                    self.period_anchors["1H"] = (-open_min * 60.0, 0)
            return

        # Fallback when neither live match minute nor period_start exists: place NEW post-open events near live edge,
        # never retroactively snapping already-completed pre-open events into the fresh DVR window.
        if not self.period_anchors and events:
            newest_new = None
            pre_ids = self._pre_open_event_ids or set()
            for ev in events:
                clk = ev.get("matchClock") or {}
                if clk.get("minute") is not None and str(ev.get("id")) not in pre_ids:
                    newest_new = ev
            if newest_new:
                clk = newest_new["matchClock"]
                period = str(clk.get("period") or "1H")
                p_min = _PERIOD_DEFAULT_START_MIN.get(period, 0)
                ev_elapsed_sec = max(0, (int(clk["minute"]) - p_min) * 60 + int(clk.get("second") or 0))
                self.period_anchors[period] = (live_abs_sec - ev_elapsed_sec, p_min)

    def utc_ms_to_abs_video_sec(self, utc_ms: Optional[int]) -> Optional[float]:
        if not utc_ms:
            return None
        segs = self._dvr_status.get("segments") or []
        if not segs:
            return None
        first_utc = segs[0]["utcMs"]
        last_utc = segs[-1]["utcMs"] + int(segs[-1]["dur"] * 1000)
        if utc_ms < first_utc:
            # Extrapolate backwards from earliest segment (clearly marked outside DVR window later)
            return segs[0]["absStartSec"] - ((first_utc - utc_ms) / 1000.0)
        if utc_ms > last_utc:
            return (segs[-1]["absStartSec"] + segs[-1]["dur"]) + ((utc_ms - last_utc) / 1000.0)
        for seg in segs:
            seg_end_utc = seg["utcMs"] + int(seg["dur"] * 1000)
            if seg["utcMs"] <= utc_ms <= seg_end_utc:
                frac = (utc_ms - seg["utcMs"]) / max(1.0, seg["dur"] * 1000.0)
                return seg["absStartSec"] + frac * seg["dur"]
        return None

    def abs_video_sec_to_utc_ms(self, abs_video_sec: float) -> Optional[int]:
        segs = self._dvr_status.get("segments") or []
        if not segs:
            return None
        for seg in segs:
            s_end = seg["absStartSec"] + seg["dur"]
            if seg["absStartSec"] <= abs_video_sec <= s_end:
                frac = (abs_video_sec - seg["absStartSec"]) / max(0.001, seg["dur"])
                return int(seg["utcMs"] + frac * seg["dur"] * 1000.0)
        if abs_video_sec < segs[0]["absStartSec"]:
            return int(segs[0]["utcMs"] - (segs[0]["absStartSec"] - abs_video_sec) * 1000.0)
        last = segs[-1]
        return int(last["utcMs"] + last["dur"] * 1000.0 + (abs_video_sec - (last["absStartSec"] + last["dur"])) * 1000.0)

    def player_rel_to_playing_utc_ms(self, player_rel_sec: float) -> Optional[int]:
        dvr_start = float(self._dvr_status.get("dvrStartSec", 0.0))
        return self.abs_video_sec_to_utc_ms(dvr_start + float(player_rel_sec) - self.manual_offset_sec)

    def _compute_event_abs_video_sec(self, ev: Dict[str, Any]) -> Tuple[Optional[float], str]:
        # Strategy 1 (preferred): EXT-X-PROGRAM-DATE-TIME + event wallClockUtc
        utc_ms = parse_iso_utc_ms(ev.get("wallClockUtc") or "")
        if utc_ms is not None:
            abs_s = self.utc_ms_to_abs_video_sec(utc_ms)
            if abs_s is not None:
                return abs_s + self.manual_offset_sec, "pdt_utc"

        # Strategy 2 (fallback): Period anchors
        clk = ev.get("matchClock") or {}
        period = str(clk.get("period") or "1H")
        minute = clk.get("minute")
        if minute is None:
            return None, "unplaced"
        added = int(clk.get("added") or 0)
        second = int(clk.get("second") or 0)

        anchor = self.period_anchors.get(period)
        if not anchor and period == "2H" and "1H" in self.period_anchors:
            # Approximate 2H anchor if halftime elapsed (~15 min break after 45')
            a1_sec, a1_min = self.period_anchors["1H"]
            anchor = (a1_sec + (45 - a1_min + 15) * 60.0, 45)
        if not anchor and self.period_anchors:
            # Fallback to any known anchor
            any_p, anchor = next(iter(self.period_anchors.items()))
            _ = any_p

        if anchor:
            anchor_abs_sec, start_min = anchor
            rel_min = (int(minute) - int(start_min)) + added
            abs_s = anchor_abs_sec + (rel_min * 60.0) + second + self.manual_offset_sec
            return abs_s, "period_anchor"

        return None, "unplaced"

    def reconcile_events(
        self,
        incoming_events: List[Dict[str, Any]],
        current_player_rel_sec: float = 0.0,
    ) -> List[SyncedMoment]:
        """Reconcile delayed provider events, handle VAR cancellations, and preserve stable positions."""
        dvr_start = float(self._dvr_status.get("dvrStartSec", 0.0))
        dvr_end = float(self._dvr_status.get("dvrEndSec", 0.0))

        self.auto_detect_anchors(incoming_events, current_player_rel_sec)

        incoming_ids = {str(ev.get("id")) for ev in incoming_events}

        # Detect goals removed by VAR/provider correction
        for gid, prev_goal in list(self._seen_goals.items()):
            if gid not in incoming_ids:
                self._voided_ids.add(gid)

        # Explicitly mark goals voided if a VAR 'goal_cancelled' matches the same team/minute window
        var_cancel_clues = []
        for ev in incoming_events:
            if ev.get("type") == "var" and ev.get("subtype") == "goal_cancelled":
                clk = ev.get("matchClock") or {}
                var_cancel_clues.append((ev.get("team"), int(clk.get("minute") or 0)))

        moments: List[SyncedMoment] = []
        for ev in incoming_events:
            eid = str(ev.get("id"))
            ev_type = ev.get("type")
            if ev_type in ("goal", "penalty_goal", "own_goal"):
                self._seen_goals[eid] = ev
                clk = ev.get("matchClock") or {}
                em = int(clk.get("minute") or 0)
                for c_team, c_min in var_cancel_clues:
                    if (not c_team or c_team == ev.get("team")) and abs(em - c_min) <= 3:
                        self._voided_ids.add(eid)

            is_voided = (eid in self._voided_ids) or bool(ev.get("voided"))

            if eid in self._placed_times:
                # Keep already-seen marker stable retroactively!
                abs_sec: Optional[float] = self._placed_times[eid]
                strat = "locked_retroactive"
            else:
                abs_sec, strat = self._compute_event_abs_video_sec(ev)
                if abs_sec is not None:
                    self._placed_times[eid] = abs_sec

            if abs_sec is None:
                moments.append(
                    SyncedMoment(
                        event=ev,
                        video_time_sec=None,
                        in_dvr_buffer=False,
                        strategy_used=strat,
                        voided=is_voided,
                        label_hint="Non sincronizzabile",
                    )
                )
                continue

            rel_sec = abs_sec - dvr_start
            # Also exclude any event whose minute precedes stream open time unless user explicitly calibrated or PDT places it in DVR
            opened_min = self._opened_match_minute
            ev_clk = ev.get("matchClock") or {}
            ev_min_val = ev_clk.get("minute")
            ev_min_total = (float(ev_min_val) + float(ev_clk.get("added") or 0)) if ev_min_val is not None else None
            before_open_by_min = (
                opened_min is not None
                and ev_min_total is not None
                and ev_min_total < (opened_min - 0.5)
                and strat != "pdt_utc"
            )
            in_buf = (
                (not before_open_by_min)
                and (rel_sec >= -2.0)
                and ((dvr_start - 2.0) <= abs_sec <= (dvr_end + 5.0) if dvr_end > dvr_start else (rel_sec >= 0.0))
            )
            hint = "" if in_buf else "non disponibile nel buffer"
            moments.append(
                SyncedMoment(
                    event=ev,
                    video_time_sec=max(0.0, rel_sec) if in_buf else rel_sec,
                    in_dvr_buffer=in_buf,
                    strategy_used=strat,
                    voided=is_voided,
                    label_hint=hint,
                )
            )

        # Include cancelled prior goals marked as voided if provider removed them silently
        for gid, prev_goal in self._seen_goals.items():
            if gid not in incoming_ids and gid in self._placed_times:
                abs_sec = self._placed_times[gid]
                rel_sec = abs_sec - dvr_start
                moments.append(
                    SyncedMoment(
                        event={**prev_goal, "description": f"[ANNULLATO VAR] {prev_goal.get('description', '')}"},
                        video_time_sec=rel_sec,
                        in_dvr_buffer=(dvr_start - 1.0) <= abs_sec <= (dvr_end + 5.0),
                        strategy_used="var_removed",
                        voided=True,
                        label_hint="Annullato dal VAR",
                    )
                )

        return moments

    def seek_target_for_moment(self, moment: SyncedMoment) -> Optional[float]:
        if not moment.in_dvr_buffer or moment.video_time_sec is None:
            return None
        return max(0.0, float(moment.video_time_sec) - self.preroll_sec)

    def visible_moments_at(
        self,
        moments: List[SyncedMoment],
        current_player_rel_sec: float,
        anti_spoiler: bool = True,
    ) -> List[SyncedMoment]:
        if not anti_spoiler:
            return [m for m in moments if not m.voided]
        out = []
        for m in moments:
            if m.voided:
                continue
            if m.video_time_sec is None:
                continue
            if m.video_time_sec <= (current_player_rel_sec + 1.5):
                out.append(m)
        return out
