"""Disk-backed HLS DVR sliding-window segment store with PDT injection."""

from __future__ import annotations

import os
import re
import shutil
import tempfile
import threading
import time
import urllib.parse
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple


def parse_iso_utc_ms(iso_str: str) -> Optional[int]:
    if not iso_str:
        return None
    s = str(iso_str).strip()
    try:
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return int(dt.timestamp() * 1000)
    except Exception:
        return None


def format_iso_utc_ms(utc_ms: int) -> str:
    dt = datetime.fromtimestamp(utc_ms / 1000.0, tz=timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%S.") + f"{utc_ms % 1000:03d}Z"


class DvrSegmentStore:
    """Maintains a rolling on-disk DVR window for live HLS playlists and injects PDT tags."""

    def __init__(
        self,
        window_minutes: float = 30.0,
        max_gb: float = 2.0,
        root_dir: Optional[str] = None,
    ) -> None:
        self.window_sec = max(60.0, float(window_minutes) * 60.0)
        self.max_bytes = max(50 * 1024 * 1024, int(float(max_gb) * (1024 ** 3)))
        base_root = root_dir or os.path.join(tempfile.gettempdir(), "vazn_dvr")
        self.root_dir = base_root
        os.makedirs(self.root_dir, exist_ok=True)
        self._purge_stale_dirs()

        self._lock = threading.Lock()
        self.session_id = 0
        self.session_dir = ""
        self.has_upstream_pdt = False
        self._segments: List[Dict[str, Any]] = []
        self._url_to_seq: Dict[str, int] = {}
        self._seq_to_seg: Dict[int, Dict[str, Any]] = {}
        self._next_seq = 1
        self._total_duration_accum = 0.0
        self._target_duration = 6
        self._header_lines: List[str] = []
        self._total_disk_bytes = 0

    def _purge_stale_dirs(self) -> None:
        pid_prefix = f"p{os.getpid()}_"
        try:
            for name in os.listdir(self.root_dir):
                full = os.path.join(self.root_dir, name)
                if os.path.isdir(full) and not name.startswith(pid_prefix):
                    try:
                        # Clean stale sessions older than 6 hours
                        if (time.time() - os.path.getmtime(full)) > 6 * 3600:
                            shutil.rmtree(full, ignore_errors=True)
                    except Exception:
                        pass
        except Exception:
            pass

    def configure(self, window_minutes: Optional[float] = None, max_gb: Optional[float] = None) -> None:
        with self._lock:
            if window_minutes is not None:
                self.window_sec = max(60.0, float(window_minutes) * 60.0)
            if max_gb is not None:
                self.max_bytes = max(50 * 1024 * 1024, int(float(max_gb) * (1024 ** 3)))
            self._evict_locked()

    def reset_session(self) -> int:
        with self._lock:
            old_dir = self.session_dir
            self.session_id += 1
            self.session_dir = os.path.join(self.root_dir, f"p{os.getpid()}_s{self.session_id}")
            os.makedirs(self.session_dir, exist_ok=True)
            self.has_upstream_pdt = False
            self._segments.clear()
            self._url_to_seq.clear()
            self._seq_to_seg.clear()
            self._next_seq = 1
            self._total_duration_accum = 0.0
            self._target_duration = 6
            self._header_lines = []
            self._total_disk_bytes = 0
        if old_dir and os.path.isdir(old_dir):
            shutil.rmtree(old_dir, ignore_errors=True)
        return self.session_id

    def ingest_media_playlist(
        self,
        text: str,
        base_url: str,
        host_base: str,
        now_utc_ms: Optional[int] = None,
    ) -> str:
        """Merge incoming upstream media playlist into DVR rolling window and return seekable local M3U8."""
        now_ms = int(now_utc_ms if now_utc_ms is not None else time.time() * 1000)
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]

        header_tags: List[str] = []
        parsed_entries: List[Dict[str, Any]] = []
        cur_extinf: Optional[str] = None
        cur_dur = 4.0
        cur_pdt_ms: Optional[int] = None
        cur_key: Optional[str] = None
        cur_map: Optional[str] = None
        cur_discont = False
        target_dur = 6

        for s in lines:
            if s.startswith("#EXT-X-TARGETDURATION:"):
                try:
                    target_dur = max(2, int(float(s.split(":", 1)[1].strip())))
                except Exception:
                    pass
            elif s.startswith("#EXT-X-VERSION:") or s.startswith("#EXT-X-INDEPENDENT-SEGMENTS"):
                header_tags.append(s)
            elif s.startswith("#EXT-X-KEY:"):
                cur_key = self._rewrite_uri_attr(s, base_url, host_base)
            elif s.startswith("#EXT-X-MAP:"):
                cur_map = self._rewrite_uri_attr(s, base_url, host_base)
            elif s.startswith("#EXT-X-PROGRAM-DATE-TIME:"):
                cur_pdt_ms = parse_iso_utc_ms(s.split(":", 1)[1].strip())
            elif s.startswith("#EXT-X-DISCONTINUITY"):
                cur_discont = True
            elif s.startswith("#EXTINF:"):
                cur_extinf = s
                try:
                    cur_dur = max(0.2, float(s.split(":", 1)[1].split(",", 1)[0].strip()))
                except Exception:
                    cur_dur = 4.0
            elif s.startswith("#"):
                continue
            else:
                abs_u = urllib.parse.urljoin(base_url, s)
                parsed_entries.append({
                    "url": abs_u,
                    "extinf": cur_extinf or f"#EXTINF:{cur_dur:.3f},",
                    "duration": cur_dur,
                    "pdt_ms": cur_pdt_ms,
                    "key": cur_key,
                    "map": cur_map,
                    "discontinuity": cur_discont,
                })
                cur_extinf = None
                cur_pdt_ms = None
                cur_discont = False

        with self._lock:
            if not self.session_dir:
                self.session_id += 1
                self.session_dir = os.path.join(self.root_dir, f"p{os.getpid()}_s{self.session_id}")
                os.makedirs(self.session_dir, exist_ok=True)
            self._target_duration = max(self._target_duration, target_dur)
            if header_tags:
                self._header_lines = header_tags

            # Estimate arrival UTC timestamps smoothly if upstream lacks EXT-X-PROGRAM-DATE-TIME
            new_entries = [e for e in parsed_entries if e["url"] not in self._url_to_seq]
            if new_entries:
                any_pdt = any(e["pdt_ms"] is not None for e in new_entries)
                if any_pdt:
                    self.has_upstream_pdt = True
                if not any_pdt:
                    # Anchor arrival back from now_ms across the newly arrived tail
                    tail_dur_ms = int(sum(e["duration"] for e in new_entries) * 1000)
                    if self._segments:
                        prev_end = self._segments[-1]["utc_ms"] + int(self._segments[-1]["duration"] * 1000)
                        cursor_ms = prev_end if abs((now_ms - tail_dur_ms) - prev_end) < 15000 else (now_ms - tail_dur_ms)
                    else:
                        cursor_ms = now_ms - tail_dur_ms
                    for e in new_entries:
                        e["pdt_ms"] = cursor_ms
                        cursor_ms += int(round(e["duration"] * 1000))

            for e in new_entries:
                seq = self._next_seq
                self._next_seq += 1
                start_sec = self._total_duration_accum
                self._total_duration_accum += e["duration"]
                utc_ms = int(e["pdt_ms"] if e["pdt_ms"] is not None else now_ms)
                seg_rec = {
                    "seq": seq,
                    "url": e["url"],
                    "extinf": e["extinf"],
                    "duration": e["duration"],
                    "start_sec": start_sec,
                    "utc_ms": utc_ms,
                    "key": e["key"],
                    "map": e["map"],
                    "discontinuity": e["discontinuity"],
                    "file_path": os.path.join(self.session_dir, f"{seq}.ts"),
                    "bytes": 0,
                }
                self._segments.append(seg_rec)
                self._url_to_seq[e["url"]] = seq
                self._seq_to_seg[seq] = seg_rec

            self._evict_locked()

            if not self._segments:
                return text

            out = ["#EXTM3U"]
            for h in self._header_lines or ["#EXT-X-VERSION:3"]:
                if not h.startswith("#EXT-X-MEDIA-SEQUENCE"):
                    out.append(h)
            out.append(f"#EXT-X-TARGETDURATION:{self._target_duration}")
            out.append(f"#EXT-X-MEDIA-SEQUENCE:{self._segments[0]['seq']}")

            last_key = None
            last_map = None
            for idx, seg in enumerate(self._segments):
                if idx > 0 and seg.get("discontinuity"):
                    out.append("#EXT-X-DISCONTINUITY")
                if seg.get("key") and seg["key"] != last_key:
                    out.append(seg["key"])
                    last_key = seg["key"]
                if seg.get("map") and seg["map"] != last_map:
                    out.append(seg["map"])
                    last_map = seg["map"]
                out.append(f"#EXT-X-PROGRAM-DATE-TIME:{format_iso_utc_ms(seg['utc_ms'])}")
                out.append(seg["extinf"])
                q_u = urllib.parse.quote(seg["url"], safe="")
                out.append(f"{host_base}/dvr?s={self.session_id}&seq={seg['seq']}&u={q_u}")
            return "\n".join(out) + "\n"

    @staticmethod
    def _rewrite_uri_attr(tag_line: str, base_url: str, host_base: str) -> str:
        def _rep(m: re.Match) -> str:
            abs_u = urllib.parse.urljoin(base_url, m.group(1))
            return f'URI="{host_base}/seg?u={urllib.parse.quote(abs_u, safe="")}"'
        return re.sub(r'URI="([^"]+)"', _rep, tag_line)

    def get_segment_record(self, session_id: int, seq: int) -> Optional[Dict[str, Any]]:
        with self._lock:
            if session_id != self.session_id:
                return None
            seg = self._seq_to_seg.get(int(seq))
            return dict(seg) if seg else None

    def read_cached_segment(self, session_id: int, seq: int) -> Optional[bytes]:
        with self._lock:
            if session_id != self.session_id:
                return None
            seg = self._seq_to_seg.get(int(seq))
            if not seg:
                return None
            fp = seg["file_path"]
        if fp and os.path.isfile(fp):
            try:
                with open(fp, "rb") as f:
                    return f.read()
            except Exception:
                return None
        return None

    def store_segment_bytes(self, session_id: int, seq: int, data: bytes) -> None:
        if not data:
            return
        with self._lock:
            if session_id != self.session_id:
                return
            seg = self._seq_to_seg.get(int(seq))
            if not seg:
                return
            fp = seg["file_path"]
        try:
            tmp = f"{fp}.tmp"
            with open(tmp, "wb") as f:
                f.write(data)
            os.replace(tmp, fp)
            with self._lock:
                if session_id == self.session_id and seq in self._seq_to_seg:
                    old_b = self._seq_to_seg[seq].get("bytes", 0)
                    new_b = len(data)
                    self._seq_to_seg[seq]["bytes"] = new_b
                    self._total_disk_bytes = max(0, self._total_disk_bytes - old_b + new_b)
                    self._evict_locked()
        except Exception:
            pass

    def _evict_locked(self) -> None:
        while len(self._segments) > 3:
            total_dur = self._segments[-1]["start_sec"] + self._segments[-1]["duration"] - self._segments[0]["start_sec"]
            over_time = total_dur > self.window_sec
            over_size = self._total_disk_bytes > self.max_bytes
            if not over_time and not over_size:
                break
            oldest = self._segments.pop(0)
            self._url_to_seq.pop(oldest["url"], None)
            self._seq_to_seg.pop(oldest["seq"], None)
            fp = oldest.get("file_path")
            b = int(oldest.get("bytes") or 0)
            self._total_disk_bytes = max(0, self._total_disk_bytes - b)
            if fp and os.path.isfile(fp):
                try:
                    os.remove(fp)
                except Exception:
                    pass

    def get_status(self) -> Dict[str, Any]:
        with self._lock:
            if not self._segments:
                return {
                    "sessionId": self.session_id,
                    "hasUpstreamPdt": self.has_upstream_pdt,
                    "dvrStartSec": 0.0,
                    "dvrEndSec": 0.0,
                    "dvrDurationSec": 0.0,
                    "earliestUtcMs": 0,
                    "latestUtcMs": 0,
                    "diskBytes": self._total_disk_bytes,
                    "segmentCount": 0,
                    "segments": [],
                }
            start_s = self._segments[0]["start_sec"]
            end_s = self._segments[-1]["start_sec"] + self._segments[-1]["duration"]
            return {
                "sessionId": self.session_id,
                "hasUpstreamPdt": self.has_upstream_pdt,
                "dvrStartSec": start_s,
                "dvrEndSec": end_s,
                "dvrDurationSec": max(0.0, end_s - start_s),
                "earliestUtcMs": self._segments[0]["utc_ms"],
                "latestUtcMs": self._segments[-1]["utc_ms"] + int(self._segments[-1]["duration"] * 1000),
                "diskBytes": self._total_disk_bytes,
                "segmentCount": len(self._segments),
                "segments": [
                    {
                        "seq": s["seq"],
                        "relStartSec": s["start_sec"] - start_s,
                        "absStartSec": s["start_sec"],
                        "dur": s["duration"],
                        "utcMs": s["utc_ms"],
                    }
                    for s in self._segments
                ],
            }

    def shutdown(self) -> None:
        with self._lock:
            sdir = self.session_dir
            self._segments.clear()
            self._url_to_seq.clear()
            self._seq_to_seg.clear()
            self.session_dir = ""
        if sdir and os.path.isdir(sdir):
            shutil.rmtree(sdir, ignore_errors=True)
