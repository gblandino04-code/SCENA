"""Faithful port of DevilXD/TwitchDropsMiner (MIT License) integrated into Twixy Desktop.

Original TwitchDropsMiner copyright notice:
  MIT License — Copyright (c) 2021-2025 DevilXD (https://github.com/DevilXD/TwitchDropsMiner)

Implements:
- Token / Client-Id alignment (_AuthState + RateLimiter + TDM_GQL_QUERIES)
- TDM inventory, campaign eligibility, preconditions, and DropCurrentSessionContext sync
- 20-second HLS watch loop (PlaybackAccessToken -> Usher lowest quality -> GET playlist -> HEAD chunks)
- Real-time PubSub WebSocket (wss://pubsub-edge.twitch.tv/v1) for user-drop-events, notifications, points, stream state
- Complete 4-tab TDM interface inside Twixy's Drops drawer (`Miner & Canali`, `Inventario`, `Impostazioni & Priorità`, `Guida & Link`)
"""

from __future__ import annotations

import base64
import collections
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from enum import Enum, auto
import gzip
from functools import cached_property
import json
import os
import random
import re
import socket
import ssl
import struct
import threading
import time
import tkinter as tk
from tkinter import ttk
import urllib.parse
import uuid
import webbrowser

import customtkinter as ctk
import requests

from . import _state
from .theme import THEME

# ---------------------------------------------------------------------------
# TDM Constants & Persisted GQL Queries
# ---------------------------------------------------------------------------

WATCH_INTERVAL_SEC = 20.0
ONLINE_DELAY_SEC = 120.0
PING_INTERVAL_SEC = 180.0
PING_TIMEOUT_SEC = 10.0
MAX_EXTRA_MINUTES = 15
WS_TOPICS_LIMIT = 50
MAX_WEBSOCKETS = 4
MAX_CHANNELS = 45
SPECIAL_GAME_IDS = {509663, 509672}
DROPS_INVENTORY_URL = "https://www.twitch.tv/drops/inventory"
DROPS_CAMPAIGNS_URL = "https://www.twitch.tv/drops/campaigns"
PUBSUB_HOST = "pubsub-edge.twitch.tv"
GQL_URL = "https://gql.twitch.tv/gql"
CHARS_ASCII = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
CHARS_HEX_LOWER = "0123456789abcdef"

_CLIENT_INFO_MAP = {
    "kimne78kx3ncx6brgo4mv6wki5h1ko": {
        "url": "https://www.twitch.tv",
        "ua": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    },
    "r8s4dac0uhzifbpu9sjdiwzctle17ff": {
        "url": "https://m.twitch.tv",
        "ua": "Mozilla/5.0 (Linux; Android 16) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36",
    },
    "kd1unb4b3q4t58fwlpcbzcbnm76a8fp": {
        "url": "https://www.twitch.tv",
        "ua": "Dalvik/2.1.0 (Linux; U; Android 16; SM-S911B Build/TP1A.220624.014) tv.twitch.android.app/31.8.0/3108006",
    },
    "ue6666qo983tsx6so1t0vnawi233wa": {
        "url": "https://android.tv.twitch.tv",
        "ua": "Mozilla/5.0 (Linux; Android 7.1; Smart Box C1) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    },
}


class PriorityMode(Enum):
    PRIORITY_ONLY = 0
    ENDING_SOONEST = 1
    LOW_AVBL_FIRST = 2


PRIORITY_MODE_LABELS = {
    PriorityMode.PRIORITY_ONLY: "Solo priorità",
    PriorityMode.ENDING_SOONEST: "Scadenza più vicina",
    PriorityMode.LOW_AVBL_FIRST: "Disponibilità più bassa",
}
LABEL_TO_PRIORITY_MODE = {v: k for k, v in PRIORITY_MODE_LABELS.items()}


class MinerState(Enum):
    IDLE = auto()
    INVENTORY_FETCH = auto()
    GAMES_UPDATE = auto()
    CHANNELS_CLEANUP = auto()
    CHANNELS_FETCH = auto()
    CHANNEL_SWITCH = auto()
    EXIT = auto()


class BenefitType(Enum):
    UNKNOWN = "UNKNOWN"
    BADGE = "BADGE"
    EMOTE = "EMOTE"
    DIRECT_ENTITLEMENT = "DIRECT_ENTITLEMENT"

    def is_badge_or_emote(self) -> bool:
        return self in (BenefitType.BADGE, BenefitType.EMOTE)


class TDMGQLException(RuntimeError):
    pass


def _tdm_persisted_op(name: str, sha256: str, variables: dict | None = None) -> dict:
    op = {
        "operationName": name,
        "extensions": {
            "persistedQuery": {
                "version": 1,
                "sha256Hash": sha256,
            }
        },
    }
    if variables is not None:
        op["variables"] = variables
    return op


def _deep_merge_dict(base: dict, extra: dict) -> dict:
    out = deepcopy(base)
    for k, v in extra.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge_dict(out[k], v)
        else:
            out[k] = deepcopy(v)
    return out


def _merge_campaign_data(primary: dict, secondary: dict) -> dict:
    """Merge TDM campaign dicts keeping `primary` (Inventory progress/self/claim_id) authoritative,
    while enriching missing metadata & merging `timeBasedDrops` by drop `id` (faithful to DevilXD/TDM)."""
    if not isinstance(primary, dict) or not primary:
        return deepcopy(secondary) if isinstance(secondary, dict) else {}
    if not isinstance(secondary, dict) or not secondary:
        return deepcopy(primary)
    out = deepcopy(primary)
    for k, vs in secondary.items():
        if k not in out or out[k] is None:
            out[k] = deepcopy(vs)
            continue
        vp = out[k]
        if k == "timeBasedDrops" and isinstance(vp, list) and isinstance(vs, list):
            sec_by_id = {
                str(d.get("id")): d for d in vs if isinstance(d, dict) and d.get("id")
            }
            merged_drops = []
            seen_ids = set()
            for dp in vp:
                if not isinstance(dp, dict):
                    continue
                did = str(dp.get("id") or "")
                if did and did in sec_by_id:
                    merged_drops.append(_merge_campaign_data(dp, sec_by_id[did]))
                    seen_ids.add(did)
                else:
                    merged_drops.append(deepcopy(dp))
                    if did:
                        seen_ids.add(did)
            for ds in vs:
                if isinstance(ds, dict):
                    did = str(ds.get("id") or "")
                    if not did or did not in seen_ids:
                        merged_drops.append(deepcopy(ds))
                        if did:
                            seen_ids.add(did)
            out[k] = merged_drops
        elif isinstance(vp, dict) and isinstance(vs, dict):
            out[k] = _merge_campaign_data(vp, vs)
        # else: primary value wins (preserves Inventory currentMinutesWatched, isClaimed, dropInstanceID, isAccountConnected)
    return out


def _with_vars(template: dict, variables: dict) -> dict:
    out = deepcopy(template)
    base_v = out.get("variables")
    if isinstance(base_v, dict):
        out["variables"] = _deep_merge_dict(base_v, variables)
    else:
        out["variables"] = deepcopy(variables)
    return out


TDM_GQL_QUERIES: dict[str, dict] = {
    "GetStreamInfo": _tdm_persisted_op(
        "VideoPlayerStreamInfoOverlayChannel",
        "198492e0857f6aedead9665c81c5a06d67b25b58034649687124083ff288597d",
        {"channel": ""},
    ),
    "ClaimCommunityPoints": _tdm_persisted_op(
        "ClaimCommunityPoints",
        "46aaeebe02c99afdf4fc97c7c0cba964124bf6b0af229395f1f6d1feed05b3d0",
        {"input": {"claimID": "", "channelID": ""}},
    ),
    "ClaimDrop": _tdm_persisted_op(
        "DropsPage_ClaimDropRewards",
        "a455deea71bdc9015b78eb49f4acfbce8baa7ccbedd28e549bb025bd0f751930",
        {"input": {"dropInstanceID": ""}},
    ),
    "ChannelPointsContext": _tdm_persisted_op(
        "ChannelPointsContext",
        "374314de591e69925fce3ddc2bcf085796f56ebb8cad67a0daa3165c03adc345",
        {"channelLogin": ""},
    ),
    "Inventory": _tdm_persisted_op(
        "Inventory",
        "8337eb8541b314040b0edde0c09c5c7a2783ba1960aa9edfbf3bac16d0fec404",
        {"fetchRewardCampaigns": False},
    ),
    "CurrentDrop": _tdm_persisted_op(
        "DropCurrentSessionContext",
        "4d06b702d25d652afb9ef835d2a550031f1cf762b193523a92166f40ea3d142b",
        {"channelID": "", "channelLogin": ""},
    ),
    "Campaigns": _tdm_persisted_op(
        "ViewerDropsDashboard",
        "c16bb890cc8ce7647a96ee69cd313d423a378a3dedadf630a1017cde18975feb",
        {"fetchRewardCampaigns": False},
    ),
    "CampaignDetails": _tdm_persisted_op(
        "DropCampaignDetails",
        "039277bf98f3130929262cc7c6efd9c141ca3749cb6dca442fc8ead9a53f77c1",
        {"channelLogin": "", "dropID": ""},
    ),
    "AvailableDrops": _tdm_persisted_op(
        "DropsHighlightService_AvailableDrops",
        "782dad0f032942260171d2d80a654f88bdd0c5a9dddc392e9bc92218a0f42d20",
        {"channelID": ""},
    ),
    "PlaybackAccessToken": _tdm_persisted_op(
        "PlaybackAccessToken",
        "ed230aa1e33e07eebb8928504583da78a5173989fadfb1ac94be06a04f3cdbe9",
        {
            "isLive": True,
            "isVod": False,
            "login": "",
            "platform": "web",
            "playerType": "site",
            "vodID": "",
        },
    ),
    "GameDirectory": _tdm_persisted_op(
        "DirectoryPage_Game",
        "86bcceb4e8b1a51256ff8eed8bd8aae4acacf80d737efe904f84f3aeadf8cafd",
        {
            "limit": 30,
            "slug": "",
            "imageWidth": 50,
            "includeCostreaming": False,
            "options": {
                "broadcasterLanguages": [],
                "freeformTags": None,
                "includeRestricted": ["SUB_ONLY_LIVE"],
                "recommendationsContext": {"platform": "web"},
                "sort": "RELEVANCE",
                "systemFilters": [],
                "tags": [],
                "requestID": "JIRA-VXP-2397",
            },
            "sortTypeIsRecency": False,
        },
    ),
    "SlugRedirect": _tdm_persisted_op(
        "DirectoryGameRedirect",
        "1f0300090caceec51f33c5e20647aceff9017f740f223c3c532ba6fa59f6b6cc",
        {"name": ""},
    ),
}

_DIMS_RE = re.compile(r"-\d+x\d+(?=\.(?:jpg|png|gif)$)", re.I)


def _remove_dims(url: str) -> str:
    return _DIMS_RE.sub("", str(url or ""))


def _parse_ts(raw: str | None) -> datetime:
    s = str(raw or "").strip()
    if not s:
        return datetime.fromtimestamp(0, tz=timezone.utc)
    try:
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        return datetime.fromtimestamp(0, tz=timezone.utc)


def _isonow() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _nonce(chars: str, length: int) -> str:
    return "".join(random.choices(chars, k=length))


def _chunks(seq, n):
    buf = []
    for item in seq:
        buf.append(item)
        if len(buf) >= n:
            yield buf
            buf = []
    if buf:
        yield buf


def _fmt_td(td: timedelta) -> str:
    secs = max(0, int(td.total_seconds()))
    days, rem = divmod(secs, 86400)
    hours, rem = divmod(rem, 3600)
    mins, s = divmod(rem, 60)
    if days > 0:
        return f"{days}g {hours}h"
    if hours > 0:
        return f"{hours}h {mins:02d}m"
    return f"{mins:02d}m {s:02d}s"


class _RateLimiter:
    """Thread-safe sliding-window rate limiter matching TDM (5 calls / 1s)."""

    def __init__(self, capacity: int = 5, window: float = 1.0):
        self._cap = max(1, int(capacity))
        self._win = max(0.1, float(window))
        self._lock = threading.Lock()
        self._times = collections.deque()

    def acquire(self):
        while True:
            wait = 0.0
            with self._lock:
                now = time.monotonic()
                while self._times and (now - self._times[0]) >= self._win:
                    self._times.popleft()
                if len(self._times) < self._cap:
                    self._times.append(now)
                    return
                wait = (self._times[0] + self._win) - now
            if wait > 0:
                time.sleep(min(wait, 0.25))


# ---------------------------------------------------------------------------
# TDM Data Models: Game, Benefit, TimedDrop, DropsCampaign, Stream, Channel
# ---------------------------------------------------------------------------


class Game:
    SPECIAL_GAME_IDS = SPECIAL_GAME_IDS

    def __init__(self, data: dict):
        self.id: int = int(data.get("id") or 0)
        self.name: str = str(data.get("displayName") or data.get("name") or "Gioco").strip()
        if data.get("slug"):
            self.slug = str(data["slug"]).strip()

    def __str__(self) -> str:
        return self.name

    def __repr__(self) -> str:
        return f"Game({self.id}, {self.name})"

    def __eq__(self, other: object) -> bool:
        if isinstance(other, Game):
            if self.id and other.id:
                return self.id == other.id
            return self.name.lower() == other.name.lower()
        return NotImplemented

    def __hash__(self) -> int:
        return self.id if self.id else hash(self.name.lower())

    @cached_property
    def slug(self) -> str:
        s = re.sub(r"'", "", self.name.lower())
        s = re.sub(r"\W+", "-", s)
        return re.sub(r"-{2,}", "-", s.strip("-"))

    def is_special(self) -> bool:
        return self.id in self.SPECIAL_GAME_IDS or self.name.strip().lower() in ("special events", "twitch / evento")


class Benefit:
    __slots__ = ("id", "name", "type", "image_url")

    def __init__(self, data: dict):
        b = (data or {}).get("benefit") or {}
        self.id: str = str(b.get("id") or "")
        self.name: str = str(b.get("name") or "Drop").strip()
        dt = str(b.get("distributionType") or "UNKNOWN").upper()
        self.type: BenefitType = BenefitType(dt) if dt in BenefitType.__members__ else BenefitType.UNKNOWN
        self.image_url: str = str(b.get("imageAssetURL") or "")


class TimedDrop:
    def __init__(self, campaign: "DropsCampaign", data: dict, claimed_benefits: dict[str, datetime]):
        self._miner = campaign._miner
        self.id: str = str(data.get("id") or "")
        self.name: str = str(data.get("name") or "Drop").strip()
        self.campaign: DropsCampaign = campaign
        self.benefits: list[Benefit] = [Benefit(b) for b in (data.get("benefitEdges") or []) if isinstance(b, dict)]
        self.starts_at: datetime = _parse_ts(data.get("startAt")) if data.get("startAt") else campaign.starts_at
        self.ends_at: datetime = _parse_ts(data.get("endAt")) if data.get("endAt") else campaign.ends_at
        self.claim_id: str | None = None
        self.is_claimed: bool = False
        self.real_current_minutes: int = 0

        self_obj = data.get("self")
        if isinstance(self_obj, dict):
            cid = self_obj.get("dropInstanceID")
            self.claim_id = str(cid) if cid else None
            self.is_claimed = bool(self_obj.get("isClaimed"))
            self.real_current_minutes = int(self_obj.get("currentMinutesWatched") or 0)
        elif self.benefits:
            dts = [claimed_benefits[b.id] for b in self.benefits if b.id in claimed_benefits]
            if dts and len(dts) == len(self.benefits) and all(self.starts_at <= dt < self.ends_at for dt in dts):
                self.is_claimed = True

        self.required_minutes: int = int(data.get("requiredMinutesWatched") or 0)
        self.extra_current_minutes: int = 0
        if self.is_claimed and self.required_minutes > 0:
            self.real_current_minutes = self.required_minutes
        self.precondition_drops: list[str] = [
            str(d.get("id")) for d in (data.get("preconditionDrops") or []) if isinstance(d, dict) and d.get("id")
        ]

    @property
    def current_minutes(self) -> int:
        return self.real_current_minutes + self.extra_current_minutes

    @property
    def remaining_minutes(self) -> int:
        return max(0, self.required_minutes - self.current_minutes)

    @property
    def total_required_minutes(self) -> int:
        return self.required_minutes + max(
            (self.campaign.timed_drops[pid].total_required_minutes for pid in self.precondition_drops if pid in self.campaign.timed_drops),
            default=0,
        )

    @property
    def total_remaining_minutes(self) -> int:
        return self.remaining_minutes + max(
            (self.campaign.timed_drops[pid].total_remaining_minutes for pid in self.precondition_drops if pid in self.campaign.timed_drops),
            default=0,
        )

    @property
    def progress(self) -> float:
        if self.current_minutes <= 0 or self.required_minutes <= 0:
            return 0.0
        if self.current_minutes >= self.required_minutes:
            return 1.0
        return self.current_minutes / float(self.required_minutes)

    @property
    def availability(self) -> float:
        now = datetime.now(timezone.utc)
        if self.required_minutes > 0 and self.total_remaining_minutes > 0 and now < self.ends_at:
            return ((self.ends_at - now).total_seconds() / 60.0) / float(self.total_remaining_minutes)
        return float("inf")

    @property
    def preconditions_met(self) -> bool:
        return all(
            self.campaign.timed_drops[pid].is_claimed
            for pid in self.precondition_drops
            if pid in self.campaign.timed_drops
        )

    def rewards_text(self, delim: str = ", ") -> str:
        txt = delim.join(b.name for b in self.benefits if b.name)
        return txt or self.name

    def _base_earn_conditions(self) -> bool:
        return (
            self.preconditions_met
            and not self.is_claimed
            and self.required_minutes > 0
            and (bool(self.benefits) or self.id in self.campaign.preconditions_chain())
            and self.extra_current_minutes < MAX_EXTRA_MINUTES
        )

    def _base_can_earn(self) -> bool:
        now = datetime.now(timezone.utc)
        return self._base_earn_conditions() and self.starts_at <= now < self.ends_at

    def _can_earn_within(self, stamp: datetime) -> bool:
        return (
            self._base_earn_conditions()
            and self.ends_at > datetime.now(timezone.utc)
            and self.starts_at < stamp
        )

    def can_earn(self, channel: "Channel | None" = None, ignore_channel_status: bool = False) -> bool:
        return self._base_can_earn() and self.campaign._base_can_earn(channel, ignore_channel_status)

    @property
    def can_claim(self) -> bool:
        now = datetime.now(timezone.utc)
        if self.is_claimed or now >= self.campaign.ends_at + timedelta(hours=24):
            return False
        if self.claim_id:
            return True
        return self.required_minutes > 0 and self.real_current_minutes >= self.required_minutes

    def update_claim(self, claim_id: str):
        self.claim_id = str(claim_id or "").strip() or None

    def generate_claim(self):
        uid = self._miner.user_id
        if uid and self.campaign.id and self.id:
            self.claim_id = f"{uid}#{self.campaign.id}#{self.id}"

    def _update_real_minutes(self, delta: int):
        new_val = self.real_current_minutes + delta
        if new_val < 0:
            new_val = 0
        if self.required_minutes > 0 and new_val >= self.required_minutes:
            self.real_current_minutes = self.required_minutes
        else:
            self.real_current_minutes = new_val
        self.extra_current_minutes = 0

    def update_minutes(self, new_minutes: int):
        new_m = max(0, int(new_minutes or 0))
        if new_m != self.real_current_minutes or self.extra_current_minutes != 0:
            self.real_current_minutes = new_m
            self.extra_current_minutes = 0
            if self.required_minutes > 0 and self.real_current_minutes >= self.required_minutes and not self.claim_id:
                self.generate_claim()
            self._miner._notify_ui()

    def _bump_minutes(self, channel: "Channel | None") -> bool:
        if self.can_earn(channel):
            self.extra_current_minutes += 1
            self._miner._notify_ui()
            if self.extra_current_minutes >= MAX_EXTRA_MINUTES:
                return True
        return False

    def claim(self, open_browser_on_fail: bool = False) -> bool:
        if self.is_claimed:
            return True
        if not self.claim_id and self.can_claim:
            self.generate_claim()
        if not self.claim_id:
            if open_browser_on_fail:
                _open_url_with_confirm(getattr(self._miner, "app", None), DROPS_INVENTORY_URL)
            return False
        try:
            resp = self._miner.gql_request(
                _with_vars(TDM_GQL_QUERIES["ClaimDrop"], {"input": {"dropInstanceID": self.claim_id}}),
                use_integrity=True,
            )
            data = (resp or {}).get("data") or {}
            cd = data.get("claimDropRewards")
            if isinstance(cd, dict) and cd.get("status") in ("ELIGIBLE_FOR_ALL", "DROP_INSTANCE_ALREADY_CLAIMED"):
                self.is_claimed = True
                if self.required_minutes > 0:
                    self.real_current_minutes = max(self.real_current_minutes, self.required_minutes)
                self.extra_current_minutes = 0
                txt = f"{self.campaign.game.name} — {self.rewards_text()} ({self.campaign.claimed_drops}/{self.campaign.total_drops})"
                self._miner.log_console(f"🎁 Drop riscattato: {txt}")
                self._miner.push_app_notification("DROP RISCATTATO", txt, kind="drop_claimed")
                self._miner._notify_ui()
                return True
        except Exception as exc:
            err_s = str(exc)
            self._miner.log_console(f"Errore riscatto Drop ({self.rewards_text()}): {err_s}")
            if open_browser_on_fail or "IntegrityCheckFailed" in err_s:
                if open_browser_on_fail:
                    self._miner.log_console("🌐 Richiesta conferma apertura Inventario Twitch nel browser per completare il riscatto...")
                    _open_url_with_confirm(getattr(self._miner, "app", None), DROPS_INVENTORY_URL)
        return False


def _open_url_with_confirm(app, url):
    """Mostra sempre la finestra di avviso Twixy prima di aprire un link nel browser esterno."""
    def _go():
        try:
            webbrowser.open(url)
        except Exception:
            pass
    try:
        from .theme import _confirm_external_link
        if app is not None and hasattr(app, "_safe_ui"):
            app._safe_ui(lambda: _confirm_external_link(app, url, _go))
            return
        if app is not None:
            _confirm_external_link(app, url, _go)
            return
    except Exception:
        pass
    _go()


class DropsCampaign:
    def __init__(self, miner: "TwitchDropsMinerCore", data: dict, claimed_benefits: dict[str, datetime]):
        self._miner = miner
        self.id: str = str(data.get("id") or "")
        self.name: str = str(data.get("name") or "Campagna Drop").strip()
        self.game: Game = Game(data.get("game") or {"id": 0, "name": "Twitch Drops"})
        self_info = data.get("self") or {}
        self.linked: bool = bool(self_info.get("isAccountConnected"))
        self.link_url: str = str(data.get("accountLinkURL") or DROPS_CAMPAIGNS_URL)
        box_art = str(((data.get("game") or {}).get("boxArtURL")) or "")
        self.image_url: str = _remove_dims(box_art)
        self.starts_at: datetime = _parse_ts(data.get("startAt"))
        self.ends_at: datetime = _parse_ts(data.get("endAt"))
        status = str(data.get("status") or "ACTIVE").upper()
        self._valid: bool = (status != "EXPIRED")
        allowed = data.get("allow") or {}
        raw_chs = allowed.get("channels") or []
        if raw_chs and allowed.get("isEnabled", True):
            self.allowed_channels = [Channel.from_acl(miner, ch) for ch in raw_chs if isinstance(ch, dict) and ch.get("id")]
        else:
            self.allowed_channels = []
        self.timed_drops: dict[str, TimedDrop] = {}
        for d in (data.get("timeBasedDrops") or []):
            if isinstance(d, dict) and d.get("id"):
                td = TimedDrop(self, d, claimed_benefits)
                self.timed_drops[td.id] = td

    @property
    def drops(self):
        return self.timed_drops.values()

    @property
    def active(self) -> bool:
        now = datetime.now(timezone.utc)
        return self._valid and self.starts_at <= now < self.ends_at

    @property
    def upcoming(self) -> bool:
        return self._valid and datetime.now(timezone.utc) < self.starts_at

    @property
    def expired(self) -> bool:
        return (not self._valid) or (self.ends_at <= datetime.now(timezone.utc))

    @property
    def total_drops(self) -> int:
        return len(self.timed_drops)

    @cached_property
    def has_badge_or_emote(self) -> bool:
        return any(b.type.is_badge_or_emote() for d in self.drops for b in d.benefits)

    @property
    def eligible(self) -> bool:
        st = self._miner.settings
        if self.has_badge_or_emote:
            return bool(st.get("enable_badges_emotes", True))
        return bool(self.linked or st.get("mine_unlinked", True) or self.game.is_special())

    @property
    def finished(self) -> bool:
        if not self.timed_drops:
            return True
        return all(d.is_claimed or d.required_minutes <= 0 for d in self.drops)

    @property
    def claimed_drops(self) -> int:
        return sum(1 for d in self.drops if d.is_claimed)

    @property
    def remaining_drops(self) -> int:
        return sum(1 for d in self.drops if not d.is_claimed)

    @property
    def required_minutes(self) -> int:
        return max((d.total_required_minutes for d in self.drops), default=0)

    @property
    def remaining_minutes(self) -> int:
        return max((d.total_remaining_minutes for d in self.drops), default=0)

    @property
    def progress(self) -> float:
        if self.total_drops <= 0:
            return 0.0
        return sum(d.progress for d in self.drops) / float(self.total_drops)

    @property
    def availability(self) -> float:
        return min((d.availability for d in self.drops), default=float("inf"))

    @property
    def first_drop(self) -> TimedDrop | None:
        earn = sorted((d for d in self.drops if d.can_earn()), key=lambda d: d.remaining_minutes)
        if earn:
            return earn[0]
        watch = sorted((d for d in self.drops if not d.is_claimed and d.required_minutes > 0), key=lambda d: d.remaining_minutes)
        return watch[0] if watch else None

    def preconditions_chain(self) -> set[str]:
        out = set()
        for d in self.drops:
            if not d.is_claimed:
                out.update(d.precondition_drops)
        return out

    def _base_can_earn(self, channel: "Channel | None" = None, ignore_channel_status: bool = False) -> bool:
        if not self.eligible or not self.active:
            return False
        if channel is None:
            return True
        acl_ok = (not self.allowed_channels) or (channel in self.allowed_channels)
        if not acl_ok:
            return False
        return bool(
            ignore_channel_status
            or (channel.game is not None and channel.game == self.game)
            or self.game.is_special()
        )

    def can_earn(self, channel: "Channel | None" = None, ignore_channel_status: bool = False) -> bool:
        return self._base_can_earn(channel, ignore_channel_status) and any(d._base_can_earn() for d in self.drops)

    def can_earn_within(self, stamp: datetime) -> bool:
        return (
            self.eligible
            and self._valid
            and self.ends_at > datetime.now(timezone.utc)
            and self.starts_at < stamp
            and any(d._can_earn_within(stamp) for d in self.drops)
        )

    def bump_minutes(self, channel: "Channel"):
        hit_limit = False
        for d in list(self.drops):
            if d._bump_minutes(channel):
                hit_limit = True
        if hit_limit:
            self._miner.log_console(
                f"Limite minuti stimati (+{MAX_EXTRA_MINUTES}m) raggiunto su {self.name}; valuto cambio canale."
            )
            self._miner.change_state(MinerState.CHANNEL_SWITCH)


class Stream:
    def __init__(self, channel: "Channel", *, id: int | str, game: dict | None, viewers: int, title: str):
        self.channel: Channel = channel
        self.broadcast_id: int = int(id or 0)
        self.viewers: int = int(viewers or 0)
        self.drops_enabled: bool = not bool(channel._miner.settings.get("available_drops_check", False))
        self.game: Game | None = Game(game) if game else None
        self.title: str = str(title or "")
        self._stream_url: str | None = None

    @property
    def watch_payload(self) -> list[dict]:
        return [
            {
                "event": "minute-watched",
                "properties": {
                    "broadcast_id": str(self.broadcast_id),
                    "channel_id": str(self.channel.id),
                    "channel": self.channel.login,
                    "client_time": _isonow(),
                    "game": self.game.name if self.game is not None else "",
                    "game_id": str(self.game.id) if self.game is not None else "",
                    "hidden": False,
                    "is_live": True,
                    "live": True,
                    "logged_in": True,
                    "minutes_logged": 1,
                    "muted": False,
                    "user_id": self.channel._miner.user_id,
                },
            }
        ]

    @property
    def gql_payload(self) -> dict:
        raw = json.dumps(self.watch_payload, separators=(",", ":")).encode("utf-8")
        g64 = base64.b64encode(gzip.compress(raw)).decode("utf-8")
        return {
            "query": "\n mutation SendEvents($input: SendSpadeEventsInput!) {\n sendSpadeEvents(input: $input) {\n statusCode\n}\n}\n",
            "variables": {"input": {"data": g64, "repository": "twilight", "encoding": "GZIP_B64"}},
        }

    @classmethod
    def from_get_stream(cls, channel: "Channel", channel_data: dict) -> "Stream":
        st = channel_data["stream"]
        bs = channel_data.get("broadcastSettings") or {}
        return cls(
            channel,
            id=st["id"],
            game=bs.get("game"),
            viewers=st.get("viewersCount") or 0,
            title=bs.get("title") or "",
        )

    @classmethod
    def from_directory(cls, channel: "Channel", data: dict, *, drops_enabled: bool = False) -> "Stream":
        st = cls(
            channel,
            id=data.get("id") or 0,
            game=data.get("game"),
            viewers=data.get("viewersCount") or 0,
            title=data.get("title") or "",
        )
        st.drops_enabled = drops_enabled
        return st

    def get_stream_url(self) -> str | None:
        if self._stream_url is not None:
            return self._stream_url
        resp = self.channel._miner.gql_request(
            _with_vars(TDM_GQL_QUERIES["PlaybackAccessToken"], {"login": self.channel.login})
        )
        tok = ((resp or {}).get("data") or {}).get("streamPlaybackAccessToken") or {}
        sig = tok.get("signature")
        val = tok.get("value")
        if not sig or not val:
            return None
        qs = urllib.parse.urlencode({"sig": sig, "token": val})
        usher_url = f"https://usher.ttvnw.net/api/channel/hls/{self.channel.login}.m3u8?{qs}"
        r = self.channel._miner.http_request("GET", usher_url)
        if r is None or r.status_code >= 400:
            return None
        txt = r.text or ""
        try:
            js = json.loads(txt)
            if isinstance(js, list) and js:
                js = js[0]
            if isinstance(js, dict) and "error" in js:
                self.channel.set_offline()
                return None
        except json.JSONDecodeError:
            pass
        lines = [ln.strip() for ln in txt.splitlines() if ln.strip().startswith("http")]
        if not lines:
            return None
        # Lowest quality variant stream URL (last in Usher master playlist)
        self._stream_url = lines[-1]
        return self._stream_url


class Channel:
    def __init__(self, miner: "TwitchDropsMinerCore", *, id: int | str, login: str, display_name: str | None = None, acl_based: bool = False):
        self._miner = miner
        self.id: int = int(id)
        self.login: str = str(login).strip().lower()
        self.display_name: str | None = display_name
        self._stream: Stream | None = None
        self._pending_online_timer: threading.Timer | None = None
        self.acl_based: bool = acl_based

    @classmethod
    def from_acl(cls, miner: "TwitchDropsMinerCore", data: dict) -> "Channel":
        return cls(miner, id=data["id"], login=data["name"], display_name=data.get("displayName"), acl_based=True)

    @classmethod
    def from_directory(cls, miner: "TwitchDropsMinerCore", data: dict, *, drops_enabled: bool = False) -> "Channel":
        br = data["broadcaster"]
        ch = cls(miner, id=br["id"], login=br["login"], display_name=br.get("displayName"))
        ch._stream = Stream.from_directory(ch, data, drops_enabled=drops_enabled)
        return ch

    def __eq__(self, other: object) -> bool:
        if isinstance(other, Channel):
            return self.id == other.id
        return NotImplemented

    def __hash__(self) -> int:
        return self.id

    @property
    def name(self) -> str:
        return self.display_name or self.login

    @property
    def online(self) -> bool:
        return self._stream is not None

    @property
    def pending_online(self) -> bool:
        return self._stream is None and self._pending_online_timer is not None

    @property
    def game(self) -> Game | None:
        return self._stream.game if self._stream is not None else None

    @property
    def viewers(self) -> int | None:
        return self._stream.viewers if self._stream is not None else None

    @viewers.setter
    def viewers(self, value: int):
        if self._stream is not None:
            self._stream.viewers = int(value or 0)

    @property
    def drops_enabled(self) -> bool:
        return bool(self._stream and self._stream.drops_enabled)

    def _check_drops_enabled(self, avail: list[dict]) -> bool:
        for cd in avail or ():
            cid = str((cd or {}).get("id") or "")
            camp = self._miner._campaigns.get(cid)
            if camp is not None and camp.can_earn(self, ignore_channel_status=True):
                return True
        return False

    def external_update(self, channel_data: dict, available_drops: list[dict]):
        if not channel_data.get("stream"):
            self._stream = None
            return
        st = Stream.from_get_stream(self, channel_data)
        if not st.drops_enabled and available_drops:
            st.drops_enabled = self._check_drops_enabled(available_drops)
        self._stream = st

    def update_stream(self) -> bool:
        old_st = self._stream
        new_st = None
        try:
            resp = self._miner.gql_request(_with_vars(TDM_GQL_QUERIES["GetStreamInfo"], {"channel": self.login}))
            ud = ((resp or {}).get("data") or {}).get("user")
            if isinstance(ud, dict):
                if not self.display_name and ud.get("displayName"):
                    self.display_name = ud["displayName"]
                if ud.get("stream"):
                    new_st = Stream.from_get_stream(self, ud)
                    if not new_st.drops_enabled:
                        try:
                            av = self._miner.gql_request(
                                _with_vars(TDM_GQL_QUERIES["AvailableDrops"], {"channelID": str(self.id)})
                            )
                            av_camps = (((av or {}).get("data") or {}).get("channel") or {}).get("viewerDropCampaigns") or []
                            new_st.drops_enabled = self._check_drops_enabled(av_camps)
                        except Exception:
                            pass
        except Exception:
            pass
        self._stream = new_st
        self._miner.on_channel_update(self, old_st, new_st)
        return new_st is not None

    def check_online(self):
        if self._pending_online_timer is None:
            t = threading.Timer(ONLINE_DELAY_SEC, self._on_online_delay)
            t.daemon = True
            self._pending_online_timer = t
            t.start()

    def _on_online_delay(self):
        self._pending_online_timer = None
        if not self._miner.stop_requested:
            self.update_stream()

    def set_offline(self):
        if self._pending_online_timer is not None:
            self._pending_online_timer.cancel()
            self._pending_online_timer = None
        if self.online:
            old_st = self._stream
            self._stream = None
            self._miner.on_channel_update(self, old_st, None)

    def send_watch(self) -> bool:
        """TDM 20s watch mechanism: HLS PlaybackAccessToken -> Usher lowest quality -> GET chunks -> HEAD chunk(s)."""
        st = self._stream
        if st is None:
            return False
        stream_url = st.get_stream_url()
        if not stream_url:
            return False
        r = self._miner.http_request("GET", stream_url, headers={"Connection": "close"})
        if r is None or r.status_code >= 400:
            st._stream_url = None
            return False
        raw_txt = re.sub(r'"url": ?".+}",', "", r.text or "")
        try:
            js = json.loads(raw_txt)
            if isinstance(js, list) and js:
                js = js[0]
            if isinstance(js, dict) and "error" in js:
                st._stream_url = None
                return False
        except json.JSONDecodeError:
            pass
        chunks = [ln.strip() for ln in raw_txt.splitlines() if ln.strip().startswith("http")]
        if not chunks:
            st._stream_url = None
            return False
        # TDM sends HEAD requests on stream chunks (checking last 3 keeps 20s cadence crisp while advancing drops)
        for chunk_url in chunks[-3:]:
            hr = self._miner.http_request("HEAD", chunk_url)
            if hr is None or hr.status_code != 200:
                if hr is not None and hr.status_code in (401, 403, 404):
                    st._stream_url = None
                return False
        return True

    def send_watch_gql(self) -> bool:
        st = self._stream
        if st is None:
            return False
        try:
            resp = self._miner.gql_request(st.gql_payload)
            sc = (((resp or {}).get("data") or {}).get("sendSpadeEvents") or {}).get("statusCode")
            return sc == 204
        except Exception:
            return False


# ---------------------------------------------------------------------------
# PubSub WebSocket Client (wss://pubsub-edge.twitch.tv/v1)
# ---------------------------------------------------------------------------


def _ws_send_frame(sock, opcode: int, payload: bytes):
    mask = os.urandom(4)
    hdr = bytearray([0x80 | (opcode & 0x0F)])
    n = len(payload)
    if n < 126:
        hdr.append(0x80 | n)
    elif n < 65536:
        hdr.append(0x80 | 126)
        hdr.extend(struct.pack("!H", n))
    else:
        hdr.append(0x80 | 127)
        hdr.extend(struct.pack("!Q", n))
    hdr.extend(mask)
    masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
    sock.sendall(bytes(hdr) + masked)


def _ws_recv_frame(sock):
    def _recvn(k):
        out = bytearray()
        while len(out) < k:
            ch = sock.recv(k - len(out))
            if not ch:
                raise EOFError("PubSub EOF")
            out.extend(ch)
        return bytes(out)

    b1, b2 = _recvn(2)
    opcode = b1 & 0x0F
    ln = b2 & 0x7F
    if ln == 126:
        ln = struct.unpack("!H", _recvn(2))[0]
    elif ln == 127:
        ln = struct.unpack("!Q", _recvn(8))[0]
    if b2 & 0x80:
        _recvn(4)
    payload = _recvn(ln) if ln > 0 else b""
    return opcode, payload


class _PubSubClient:
    """Thread-based WebSocket listener for Twitch PubSub topics."""

    def __init__(self, miner: "TwitchDropsMinerCore"):
        self._miner = miner
        self._lock = threading.Lock()
        self._topics: dict[str, tuple[callable, str]] = {}
        self._submitted: set[str] = set()
        self._dirty = threading.Event()
        self._sock = None
        self._stop = False
        self._gen = 0
        self._thread: threading.Thread | None = None
        self.status_text = "Disconnesso"
        self.connected = False

    def start(self):
        with self._lock:
            if not self._stop and self._thread is not None and self._thread.is_alive():
                return
            self._stop = False
            self._gen += 1
            gen = self._gen
            self._thread = threading.Thread(target=self._run, args=(gen,), daemon=True, name="tdm_pubsub")
            self._thread.start()

    def stop(self):
        with self._lock:
            self._stop = True
            self._gen += 1
            s = self._sock
            self._sock = None
        self._dirty.set()
        if s is not None:
            try:
                s.close()
            except Exception:
                pass
        self.connected = False
        self.status_text = "Disconnesso"

    def set_topics(self, topic_map: dict[str, callable]):
        """Replace non-base channel topics or merge into active subscriptions."""
        with self._lock:
            self._topics = dict(topic_map)
        self._dirty.set()

    def add_topics(self, additions: dict[str, callable]):
        with self._lock:
            before = len(self._topics)
            # Single WebSocket connection enforces Twitch's hard 50-topic limit (WS_TOPICS_LIMIT)
            for k, cb in additions.items():
                if k in self._topics or len(self._topics) < WS_TOPICS_LIMIT:
                    self._topics[k] = cb
            if len(self._topics) != before or additions:
                self._dirty.set()

    def remove_topics(self, keys: list[str] | set[str]):
        with self._lock:
            removed = False
            for k in keys:
                if k in self._topics:
                    del self._topics[k]
                    removed = True
            if removed:
                self._dirty.set()

    @property
    def topic_count(self) -> int:
        with self._lock:
            return len(self._topics)

    def _connect_ws(self):
        ctx = ssl.create_default_context()
        raw = socket.create_connection((PUBSUB_HOST, 443), timeout=10)
        sock = ctx.wrap_socket(raw, server_hostname=PUBSUB_HOST)
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        req = (
            "GET /v1 HTTP/1.1\r\n"
            f"Host: {PUBSUB_HOST}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n"
            "Origin: https://www.twitch.tv\r\n"
            "User-Agent: Mozilla/5.0\r\n\r\n"
        )
        sock.sendall(req.encode("ascii"))
        buf = b""
        while b"\r\n\r\n" not in buf:
            ch = sock.recv(4096)
            if not ch:
                raise EOFError("PubSub handshake EOF")
            buf += ch
        if b"101" not in buf.split(b"\r\n", 1)[0]:
            raise RuntimeError("PubSub upgrade failed")
        sock.settimeout(0.8)
        return sock

    def _send_json(self, sock, obj: dict):
        msg = dict(obj)
        if msg.get("type") != "PING":
            msg["nonce"] = _nonce(CHARS_ASCII, 30)
        raw = json.dumps(msg, separators=(",", ":")).encode("utf-8")
        _ws_send_frame(sock, 0x1, raw)

    def _sync_topics(self, sock):
        if not self._dirty.is_set():
            return
        self._dirty.clear()
        tok = self._miner.access_token
        if not tok:
            return
        with self._lock:
            want = set(self._topics.keys())
        removed = list(self._submitted - want)
        added = list(want - self._submitted)
        if removed:
            for batch in _chunks(removed, 20):
                self._send_json(sock, {"type": "UNLISTEN", "data": {"topics": batch, "auth_token": tok}})
            self._submitted.difference_update(removed)
        if added:
            for batch in _chunks(added, 20):
                self._send_json(sock, {"type": "LISTEN", "data": {"topics": batch, "auth_token": tok}})
            self._submitted.update(added)
        self._miner._notify_ui()

    def _run(self, my_gen: int = 0):
        backoff = 1.5
        while self._gen == my_gen and not self._stop and not self._miner.stop_requested and not getattr(self._miner, "_suspended", False):
            if not self._miner.access_token:
                self.status_text = "In attesa login"
                time.sleep(2.0)
                continue
            sock = None
            try:
                self.status_text = "Connessione..."
                self._miner._notify_ui()
                sock = self._connect_ws()
                if self._gen != my_gen or self._stop or getattr(self._miner, "_suspended", False):
                    sock.close()
                    break
                self._sock = sock
                self._submitted.clear()
                self._dirty.set()
                self.connected = True
                self.status_text = "Connesso"
                backoff = 1.5
                next_ping = time.monotonic() + 5.0
                max_pong = next_ping + PING_TIMEOUT_SEC
                self._miner._notify_ui()

                while self._gen == my_gen and not self._stop and not self._miner.stop_requested and not getattr(self._miner, "_suspended", False):
                    now = time.monotonic()
                    if now >= next_ping:
                        next_ping = now + PING_INTERVAL_SEC
                        max_pong = now + PING_TIMEOUT_SEC
                        self._send_json(sock, {"type": "PING"})
                    elif now >= max_pong:
                        raise TimeoutError("PubSub PONG timeout")

                    self._sync_topics(sock)

                    try:
                        op, data = _ws_recv_frame(sock)
                    except socket.timeout:
                        continue

                    if op == 0x8:
                        break
                    if op == 0x9:
                        _ws_send_frame(sock, 0xA, data)
                        continue
                    if op == 0x1:
                        msg = json.loads(data.decode("utf-8", errors="ignore"))
                        mtype = msg.get("type")
                        if mtype == "PONG":
                            max_pong = next_ping
                        elif mtype == "RESPONSE":
                            err = str(msg.get("error") or "").strip()
                            if err:
                                self._miner.log_console(f"PubSub avviso: {err}")
                        elif mtype == "RECONNECT":
                            break
                        elif mtype == "MESSAGE":
                            d = msg.get("data") or {}
                            topic_str = str(d.get("topic") or "")
                            with self._lock:
                                cb = self._topics.get(topic_str)
                            if callable(cb):
                                try:
                                    payload = json.loads(d.get("message") or "{}")
                                    threading.Thread(target=cb, args=(topic_str, payload), daemon=True).start()
                                except Exception:
                                    pass
            except Exception:
                self.connected = False
                self.status_text = "Riconnessione..."
                self._miner._notify_ui()
            finally:
                self.connected = False
                if sock is not None:
                    try:
                        sock.close()
                    except Exception:
                        pass
                if self._sock is sock:
                    self._sock = None

            if not self._stop and not self._miner.stop_requested:
                time.sleep(min(30.0, backoff))
                backoff = min(30.0, backoff * 1.6)


# ---------------------------------------------------------------------------
# TwitchDropsMinerCore (Engine, Auth Alignment, Watch Loop & State Machine)
# ---------------------------------------------------------------------------


_TDM_DEFAULT_SETTINGS = {
    "auto_mine_enabled": True,
    "priority_mode": PriorityMode.ENDING_SOONEST.name,
    "priority": [],
    "exclude": [],
    "target_game": "",
    "enable_badges_emotes": True,
    "available_drops_check": False,
    "mine_unlinked": True,
    "prefer_watched_channel": True,
    "sync_player_on_snipe": False,
    "connection_quality": 1,
}


class TwitchDropsMinerCore:
    """Drop miner engine running in background threads alongside Twixy."""

    def __init__(self, app):
        self.app = app
        self.engine = app.engine
        self._lock = threading.RLock()
        self._state_event = threading.Event()
        self._watch_wake = threading.Event()
        self._state: MinerState = MinerState.IDLE
        self.stop_requested: bool = False
        self._suspended: bool = False
        self._started: bool = False
        self._limiter = _RateLimiter(capacity=5, window=1.0)
        self._http = requests.Session()

        # Auth state (coherent client_id matched with oauth_token)
        self.access_token: str = ""
        self.user_id: int = 0
        self.user_login: str = ""
        self.client_id: str = "kimne78kx3ncx6brgo4mv6wki5h1ko"
        self.device_id: str = ""
        self.session_id: str = _nonce(CHARS_HEX_LOWER, 16)
        self._validated_for_token: str = ""

        # Inventory & channels state
        self.inventory: list[DropsCampaign] = []
        self._drops: dict[str, TimedDrop] = {}
        self._campaigns: dict[str, DropsCampaign] = {}
        self.wanted_games: list[Game] = []
        self.channels: collections.OrderedDict[int, Channel] = collections.OrderedDict()
        self.watching_channel: Channel | None = None
        self.pinned_channel_id: int | None = None
        self.status_text: str = "Inizializzazione..."

        # Progress timer state (TDM's CampaignProgress equivalent)
        self._last_progress_mono: float = 0.0
        self._countdown_sec: int = 60
        self._active_drop: TimedDrop | None = None

        # Console log ring buffer & UI listeners
        self.console_lines: collections.deque[str] = collections.deque(maxlen=250)
        self._ui_listeners: list[callable] = []

        # PubSub WebSocket
        self.pubsub = _PubSubClient(self)
        self._last_reload_ts: float = 0.0
        self._last_spade_ts: float = 0.0

    @property
    def settings(self) -> dict:
        cfg = getattr(self.app, "config_data", None)
        if not isinstance(cfg, dict):
            return dict(_TDM_DEFAULT_SETTINGS)
        st = cfg.get("tdm_settings")
        if not isinstance(st, dict):
            st = deepcopy(_TDM_DEFAULT_SETTINGS)
            cfg["tdm_settings"] = st
        else:
            for k, v in _TDM_DEFAULT_SETTINGS.items():
                if k not in st:
                    st[k] = deepcopy(v)
        return st

    def save_settings(self):
        try:
            if hasattr(self.app, "save_config"):
                self.app.save_config()
        except Exception:
            pass

    def get_priority_mode(self) -> PriorityMode:
        raw = str(self.settings.get("priority_mode") or "ENDING_SOONEST").upper()
        return PriorityMode.__members__.get(raw, PriorityMode.ENDING_SOONEST)

    def start(self):
        with self._lock:
            if self._started:
                return
            self._started = True
            self.stop_requested = False
        threading.Thread(target=self._state_loop, daemon=True, name="tdm_state").start()
        threading.Thread(target=self._watch_loop, daemon=True, name="tdm_watch").start()
        threading.Thread(target=self._maintenance_loop, daemon=True, name="tdm_maint").start()

    def stop(self):
        self.stop_requested = True
        self._suspended = False
        self._state = MinerState.EXIT
        self._state_event.set()
        self._watch_wake.set()
        self.pubsub.stop()
        for ch in list(self.channels.values()):
            if ch._pending_online_timer is not None:
                ch._pending_online_timer.cancel()

    def suspend(self):
        """Sospende completamente il miner (chiude PubSub WS e ferma watch/GQL loop) senza alterare le impostazioni."""
        self._suspended = True
        self.pubsub.stop()
        for ch in list(self.channels.values()):
            if ch._pending_online_timer is not None:
                try:
                    ch._pending_online_timer.cancel()
                except Exception:
                    pass
                ch._pending_online_timer = None
        self.status_text = "Sospeso (Gaming Mode)"
        self._state_event.set()
        self._watch_wake.set()

    def resume(self):
        """Riattiva il miner dopo l'uscita dalla Gaming Mode."""
        if not self._suspended:
            return
        self._suspended = False
        if self._started and not self.stop_requested:
            if self.access_token:
                self.pubsub.start()
            if self._state is MinerState.IDLE or not self.inventory:
                self.change_state(MinerState.INVENTORY_FETCH)
            else:
                self.change_state(MinerState.CHANNEL_SWITCH)
            self._state_event.set()
            self._watch_wake.set()
            self._notify_ui(force=True)

    def log_console(self, msg: str):
        line = f"[{time.strftime('%H:%M:%S')}] {msg}"
        with self._lock:
            self.console_lines.append(line)
        self._notify_ui()

    def push_app_notification(self, title: str, body: str, kind: str = "drop"):
        try:
            if hasattr(self.app, "_push_local_notification"):
                self.app._push_local_notification(title, body, kind=kind)
        except Exception:
            pass

    def register_ui_listener(self, cb):
        with self._lock:
            self._ui_listeners = [cb] if cb is not None else []

    def _notify_ui(self, force: bool = False):
        if self._suspended:
            return
        self._sync_legacy_drops_list()
        now_m = time.monotonic()
        last_ui = float(getattr(self, "_last_ui_push_mono", 0.0) or 0.0)
        if not force and (now_m - last_ui) < 0.35:
            return
        self._last_ui_push_mono = now_m
        with self._lock:
            cbs = list(self._ui_listeners)
        for cb in cbs:
            try:
                if getattr(self.app, "app_running", False):
                    self.app._safe_ui(cb)
            except Exception:
                pass
        try:
            if getattr(self.app, "app_running", False) and hasattr(self.app, "_update_drops_badge_ui"):
                self.app._safe_ui(self.app._update_drops_badge_ui)
        except Exception:
            pass

    # --- Auth & HTTP / GQL Helpers ---

    def ensure_auth(self) -> bool:
        tok = str(getattr(self.engine, "oauth_token", "") or "").strip()
        if not tok:
            self.access_token = ""
            return False
        if tok == self._validated_for_token and self.user_id:
            return True

        cfg = getattr(self.app, "config_data", None)
        if not self.device_id:
            dev = str((cfg or {}).get("device_id") or getattr(self.engine, "device_id", "") or "").strip()
            if not dev:
                dev = uuid.uuid4().hex
                if isinstance(cfg, dict):
                    cfg["device_id"] = dev
                    self.save_settings()
            self.device_id = dev
            self.engine.device_id = dev

        # Validate token to recover exact Client-ID + user_id + login
        try:
            r = self._http.get(
                "https://id.twitch.tv/oauth2/validate",
                headers={"Authorization": f"OAuth {tok}"},
                timeout=8,
            )
            if r.status_code == 200:
                vd = r.json() or {}
                cid = str(vd.get("client_id") or "").strip()
                uid = int(vd.get("user_id") or 0)
                ulg = str(vd.get("login") or "").strip().lower()
                if uid:
                    self.user_id = uid
                    self.engine.user_id = str(uid)
                if ulg:
                    self.user_login = ulg
                    self.engine._user_login = ulg
                if cid:
                    self.client_id = cid
                    self.engine.auth_client_id = cid
                self.access_token = tok
                self._validated_for_token = tok
                self.log_console(f"Auth verificata: @{ulg} (ID {uid}, Client-ID {cid[:8]}…)")
                return True
        except Exception as exc:
            self.log_console(f"Avviso verifica OAuth: {exc}")

        # Offline / fallback from existing engine attributes
        self.access_token = tok
        uid_raw = str(getattr(self.engine, "user_id", "") or "").strip()
        if uid_raw.isdigit():
            self.user_id = int(uid_raw)
        self.user_login = str(getattr(self.engine, "_user_login", "") or (cfg or {}).get("username", "")).strip().lower()
        cid_raw = str(getattr(self.engine, "auth_client_id", "") or "").strip()
        if cid_raw:
            self.client_id = cid_raw
        return bool(self.user_id)

    def _tdm_headers(self, *, gql: bool = False) -> dict:
        cinfo = _CLIENT_INFO_MAP.get(self.client_id, _CLIENT_INFO_MAP["kimne78kx3ncx6brgo4mv6wki5h1ko"])
        hdr = {
            "Accept": "*/*",
            "Accept-Language": "en-US",
            "Client-Id": self.client_id,
            "User-Agent": cinfo["ua"],
            "Client-Session-Id": self.session_id,
        }
        if self.device_id:
            hdr["X-Device-Id"] = self.device_id
        if gql and self.access_token:
            hdr["Origin"] = cinfo["url"]
            hdr["Referer"] = cinfo["url"] + "/"
            hdr["Authorization"] = f"OAuth {self.access_token}"
        return hdr

    def http_request(self, method: str, url: str, headers: dict | None = None):
        cq = max(1, min(6, int(self.settings.get("connection_quality", 1) or 1)))
        timeout = 6 * cq
        req_hdr = self._tdm_headers(gql=False)
        if headers:
            req_hdr.update(headers)
        for attempt in range(2):
            try:
                return self._http.request(method, url, headers=req_hdr, timeout=timeout)
            except Exception:
                if attempt == 0:
                    time.sleep(0.4)
        return None

    def _get_integrity_token(self, force_refresh: bool = False) -> str:
        tok = str(getattr(self, "_integrity_token", "") or "")
        exp = float(getattr(self, "_integrity_exp", 0.0) or 0.0)
        if not force_refresh and tok and time.time() < exp - 60:
            return tok
        try:
            r = self._http.post("https://gql.twitch.tv/integrity", headers=self._tdm_headers(gql=True), timeout=8)
            if r.status_code == 200:
                jd = r.json() or {}
                new_tok = str(jd.get("token") or "").strip()
                if new_tok:
                    raw_exp = float(jd.get("expiration") or 0)
                    if raw_exp > 1e12:
                        raw_exp /= 1000.0
                    self._integrity_token = new_tok
                    self._integrity_exp = raw_exp if raw_exp > time.time() else (time.time() + 1800.0)
                    return new_tok
        except Exception:
            pass
        return ""

    def gql_request(self, ops, use_integrity: bool = False):
        self.ensure_auth()
        cq = max(1, min(6, int(self.settings.get("connection_quality", 1) or 1)))
        timeout = 8 * cq
        integrity_retried = False
        for attempt in range(3):
            self._limiter.acquire()
            hdrs = self._tdm_headers(gql=True)
            if use_integrity:
                itok = self._get_integrity_token()
                if itok:
                    hdrs["Client-Integrity"] = itok
            try:
                r = self._http.post(GQL_URL, json=ops, headers=hdrs, timeout=timeout)
                if r.status_code >= 500 or r.status_code == 429:
                    time.sleep(1.5 * (attempt + 1))
                    continue
                resp = r.json()
            except Exception as exc:
                if attempt < 2:
                    time.sleep(1.5 * (attempt + 1))
                    continue
                raise TDMGQLException(str(exc)) from exc
            res_list = resp if isinstance(resp, list) else [resp]
            retry = False
            for item in res_list:
                if isinstance(item, dict) and item.get("errors"):
                    errs = item["errors"]
                    msg = str((errs[0] or {}).get("message") or "")
                    code = str(((errs[0] or {}).get("extensions") or {}).get("code") or "")
                    if (code == "IntegrityCheckFailed" or "integrity" in msg.lower()) and not integrity_retried:
                        integrity_retried = True
                        if self._get_integrity_token(force_refresh=True):
                            use_integrity = True
                            retry = True
                            break
                    if msg in ("service timeout", "service unavailable", "context deadline exceeded", "service error"):
                        retry = True
                        break
                    if msg == "server error" and isinstance(item.get("data"), dict):
                        for ed in errs:
                            p = ed.get("path") or []
                            if p:
                                d = item["data"]
                                for k in p[:-1]:
                                    d = d.get(k, {})
                                if isinstance(d, dict):
                                    d[p[-1]] = None
                        continue
                    raise TDMGQLException(str(errs))
            if not retry:
                return resp
            time.sleep(1.5 * (attempt + 1))
        raise TDMGQLException("GQL retry exhausted")

    # --- TDM State Machine ---

    def change_state(self, state: MinerState):
        if self._state is not MinerState.EXIT:
            self._state = state
        self._state_event.set()

    def trigger_reload(self):
        self.log_console("Ricarica manuale inventario e canali...")
        self.change_state(MinerState.INVENTORY_FETCH)

    def force_channel_switch(self):
        self.pinned_channel_id = None
        self.log_console("Cambio canale richiesto...")
        self.change_state(MinerState.CHANNEL_SWITCH)

    def _set_status(self, text: str):
        self.status_text = text
        self._notify_ui()

    def _state_loop(self):
        # Small delay for Twixy startup & config_data readiness
        time.sleep(1.2)
        while not self.stop_requested:
            if self._suspended:
                self._state_event.clear()
                self._state_event.wait(timeout=2.0)
                continue
            if not self.ensure_auth():
                self._set_status("In attesa login Twitch")
                time.sleep(3.0)
                continue

            if self._suspended:
                continue
            self.pubsub.start()
            uid = self.user_id
            if uid:
                self.pubsub.add_topics({
                    f"user-drop-events.{uid}": self._on_pubsub_drop,
                    f"onsite-notifications.{uid}": self._on_pubsub_notif,
                    f"community-points-user-v1.{uid}": self._on_pubsub_points,
                })

            if self._state is MinerState.IDLE:
                self.change_state(MinerState.INVENTORY_FETCH)

            while not self.stop_requested:
                if self._suspended:
                    self._state_event.clear()
                    self._state_event.wait(timeout=2.0)
                    continue
                st = self._state
                try:
                    if st is MinerState.EXIT:
                        return
                    elif st is MinerState.IDLE:
                        self._set_status("Inattivo (nessun drop prioritario)")
                        self._state_event.clear()
                    elif st is MinerState.INVENTORY_FETCH:
                        self._do_inventory_fetch()
                        self.change_state(MinerState.GAMES_UPDATE)
                    elif st is MinerState.GAMES_UPDATE:
                        self._do_games_update()
                        self.change_state(MinerState.CHANNELS_CLEANUP)
                    elif st is MinerState.CHANNELS_CLEANUP:
                        self._do_channels_cleanup()
                        if self.wanted_games or self._get_player_live_login():
                            self.change_state(MinerState.CHANNELS_FETCH)
                        else:
                            self.log_console("Nessuna campagna Drop idonea al momento.")
                            self.change_state(MinerState.IDLE)
                    elif st is MinerState.CHANNELS_FETCH:
                        self._do_channels_fetch()
                        self.change_state(MinerState.CHANNEL_SWITCH)
                    elif st is MinerState.CHANNEL_SWITCH:
                        self._do_channel_switch()
                        self._state_event.clear()
                except Exception as exc:
                    self.log_console(f"Errore stato {st.name}: {exc}")
                    self._state_event.clear()
                    time.sleep(4.0)
                    continue

                if not self._state_event.is_set():
                    self._state_event.wait(timeout=5.0)
                    # Check if user opened a new live stream in Twixy player while idle/watching
                    if not self._state_event.is_set() and self.settings.get("prefer_watched_channel", True):
                        cur_lg = self._get_player_live_login()
                        w = self.watching_channel
                        if cur_lg and (w is None or w.login != cur_lg) and self.pinned_channel_id is None:
                            self.change_state(MinerState.CHANNEL_SWITCH)

    def _maintenance_loop(self):
        while not self.stop_requested:
            time.sleep(30.0)
            if self.stop_requested or self._suspended or not self.access_token:
                continue
            now = time.time()
            # Full inventory refresh every 30 minutes cleanly
            if now - self._last_reload_ts >= 1800.0 and self._state in (MinerState.IDLE, MinerState.CHANNEL_SWITCH):
                self.change_state(MinerState.INVENTORY_FETCH)

    # --- Inventory Fetch (TDM Inventory + ViewerDropsDashboard + Public Fallback + DropCurrentSessionContext) ---

    def _do_inventory_fetch(self):
        self._last_reload_ts = time.time()
        self._set_status("Scaricamento inventario...")

        inv_resp = self.gql_request(TDM_GQL_QUERIES["Inventory"])
        inv = (((inv_resp or {}).get("data") or {}).get("currentUser") or {}).get("inventory") or {}
        ongoing = inv.get("dropCampaignsInProgress") or []
        claimed_benefits = {
            str(b["id"]): _parse_ts(b.get("lastAwardedAt"))
            for b in (inv.get("gameEventDrops") or [])
            if isinstance(b, dict) and b.get("id")
        }
        inventory_data: dict[str, dict] = {c["id"]: c for c in ongoing if isinstance(c, dict) and c.get("id")}

        # Primary TDM Campaigns query (falls back seamlessly if IntegrityCheckFailed)
        avail_camps: dict[str, dict] = {}
        try:
            camp_resp = self.gql_request(TDM_GQL_QUERIES["Campaigns"])
            avail_list = (((camp_resp or {}).get("data") or {}).get("currentUser") or {}).get("dropCampaigns") or []
            for c in avail_list:
                if isinstance(c, dict) and c.get("id") and c.get("status") in ("ACTIVE", "UPCOMING"):
                    avail_camps[c["id"]] = c
        except Exception:
            # Fallback using public active drops discovery + AvailableDrops on sample & watched channels
            try:
                cur_lg = self._get_player_live_login()
                cur_ctx = getattr(self.app, "current_live_context", None) or {}
                cur_chid = str(cur_ctx.get("channel_id") or "")
                pub_list, _ = self.engine.fetch_all_active_drop_campaigns(
                    current_game_name=cur_ctx.get("game_name", ""),
                    channel_id=cur_chid,
                    channel_login=cur_lg,
                )
                sample_logins = []
                now_utc = datetime.now(timezone.utc)
                def_start = (now_utc - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
                def_end = (now_utc + timedelta(days=14)).strftime("%Y-%m-%dT%H:%M:%SZ")
                for p in pub_list or []:
                    cid = str(p.get("id") or "")
                    if not cid:
                        continue
                    slog = str(p.get("sample_channel") or "").strip().lower()
                    if slog and slog not in sample_logins:
                        sample_logins.append(slog)
                    if cid not in inventory_data:
                        end_raw = str(p.get("end_at") or "").strip()
                        end_iso = f"{end_raw}T23:59:59Z" if len(end_raw) == 10 else (end_raw or def_end)
                        tb_list = []
                        for idx, dp in enumerate(p.get("drops_preview") or []):
                            dp_n = str((dp or {}).get("name") or f"Drop {idx + 1}")
                            dp_req = int((dp or {}).get("required_min") or 0)
                            dp_id = str((dp or {}).get("id") or f"{cid}_{idx}")
                            tb_list.append({
                                "id": dp_id,
                                "name": dp_n,
                                "requiredMinutesWatched": dp_req,
                                "startAt": def_start,
                                "endAt": end_iso,
                                "benefitEdges": [{"benefit": {"id": f"ben_{dp_id}", "name": dp_n, "distributionType": "DIRECT_ENTITLEMENT", "imageAssetURL": ""}}],
                            })
                        avail_camps[cid] = {
                            "id": cid,
                            "name": p.get("name") or "Campagna Drop",
                            "status": p.get("status") or "ACTIVE",
                            "startAt": def_start,
                            "endAt": end_iso,
                            "accountLinkURL": p.get("details_url") or DROPS_CAMPAIGNS_URL,
                            "game": {"id": p.get("game_id") or 0, "displayName": p.get("game_name") or "Twitch Drops"},
                            "self": {"isAccountConnected": False},
                            "allow": {"isEnabled": False, "channels": None},
                            "timeBasedDrops": tb_list,
                        }

                # Enrich public campaigns with real dropIDs/self progress via AvailableDrops (exempt from IntegrityCheckFailed)
                if sample_logins:
                    s_ids = []
                    for batch in _chunks(sample_logins[:20], 20):
                        try:
                            st_res = self.gql_request([_with_vars(TDM_GQL_QUERIES["GetStreamInfo"], {"channel": lg}) for lg in batch])
                            for item in (st_res if isinstance(st_res, list) else [st_res]):
                                uid_s = (((item or {}).get("data") or {}).get("user") or {}).get("id")
                                if uid_s:
                                    s_ids.append(str(uid_s))
                        except Exception:
                            pass
                    for ch_s_id in s_ids[:16]:
                        try:
                            av_r = self.gql_request(_with_vars(TDM_GQL_QUERIES["AvailableDrops"], {"channelID": ch_s_id}))
                            for vc in ((((av_r or {}).get("data") or {}).get("channel") or {}).get("viewerDropCampaigns") or []):
                                if isinstance(vc, dict) and vc.get("id"):
                                    vc_id = str(vc["id"])
                                    avail_camps[vc_id] = vc
                                    inventory_data[vc_id] = _merge_campaign_data(inventory_data.get(vc_id, {}), vc)
                        except Exception:
                            pass
            except Exception:
                pass

        # Ensure watched channel's AvailableDrops campaigns (e.g. Special Events) are included too
        cur_lg = self._get_player_live_login()
        if cur_lg:
            try:
                st_info = self.gql_request(_with_vars(TDM_GQL_QUERIES["GetStreamInfo"], {"channel": cur_lg}))
                u_obj = ((st_info or {}).get("data") or {}).get("user") or {}
                ch_id = str(u_obj.get("id") or "")
                if ch_id:
                    av_r = self.gql_request(_with_vars(TDM_GQL_QUERIES["AvailableDrops"], {"channelID": ch_id}))
                    for vc in ((((av_r or {}).get("data") or {}).get("channel") or {}).get("viewerDropCampaigns") or []):
                        if isinstance(vc, dict) and vc.get("id"):
                            vc_id = str(vc["id"])
                            avail_camps.setdefault(vc_id, vc)
                            inventory_data[vc_id] = _merge_campaign_data(inventory_data.get(vc_id, {}), vc)
            except Exception:
                pass

        # Fetch full CampaignDetails in chunks of 20 (TDM exact pattern, keeping Inventory progress authoritative!)
        if avail_camps:
            self._set_status("Scaricamento dettagli campagne...")
            for ch_items in _chunks(list(avail_camps.items()), 20):
                cid_map = dict(ch_items)
                ops = [
                    _with_vars(TDM_GQL_QUERIES["CampaignDetails"], {"channelLogin": str(self.user_id), "dropID": cid})
                    for cid in cid_map
                ]
                try:
                    res_list = self.gql_request(ops)
                    if not isinstance(res_list, list):
                        res_list = [res_list]
                    for rj in res_list:
                        cd = (((rj or {}).get("data") or {}).get("user") or {}).get("dropCampaign")
                        if isinstance(cd, dict) and cd.get("id"):
                            cid = str(cd["id"])
                            # Inventory progress (`inventory_data[cid]`) MUST win over CampaignDetails/avail_camps metadata
                            merged_meta = _merge_campaign_data(cid_map.get(cid) or {}, cd)
                            inventory_data[cid] = _merge_campaign_data(inventory_data.get(cid) or {}, merged_meta)
                except Exception:
                    for cid, cdata in cid_map.items():
                        inventory_data[cid] = _merge_campaign_data(inventory_data.get(cid, {}), cdata)

        # Build DropsCampaign objects
        new_camps: list[DropsCampaign] = []
        for cid, cdata in list(inventory_data.items()):
            if not isinstance(cdata, dict) or cdata.get("game") is None:
                continue
            try:
                new_camps.append(DropsCampaign(self, cdata, claimed_benefits))
            except Exception:
                pass

        new_camps.sort(key=lambda c: c.ends_at)
        new_camps.sort(key=lambda c: c.active, reverse=True)
        new_camps.sort(key=lambda c: c.eligible, reverse=True)

        with self._lock:
            self.inventory = new_camps
            self._drops.clear()
            self._campaigns.clear()
            for camp in new_camps:
                self._drops.update(camp.timed_drops)
                self._campaigns[camp.id] = camp

        # Sync active DropCurrentSessionContext for player's current channel (or currently watched channel)
        target_ch = self.watching_channel
        if target_ch is not None:
            self._sync_current_drop_session(target_ch.id)
        elif cur_lg:
            try:
                st_info = self.gql_request(_with_vars(TDM_GQL_QUERIES["GetStreamInfo"], {"channel": cur_lg}))
                u_id = (((st_info or {}).get("data") or {}).get("user") or {}).get("id")
                if u_id:
                    self._sync_current_drop_session(int(u_id))
            except Exception:
                pass

        self.log_console(f"Inventario caricato: {len(new_camps)} campagne ({len(self._drops)} drop).")
        self._notify_ui()

    def _sync_current_drop_session(self, channel_id: int) -> TimedDrop | None:
        if not channel_id:
            return None
        try:
            ctx = self.gql_request(_with_vars(TDM_GQL_QUERIES["CurrentDrop"], {"channelID": str(channel_id)}))
            d_data = (((ctx or {}).get("data") or {}).get("currentUser") or {}).get("dropCurrentSession")
            if isinstance(d_data, dict) and d_data.get("dropID"):
                did = str(d_data["dropID"])
                cur_m = int(d_data.get("currentMinutesWatched") or 0)
                req_m = int(d_data.get("requiredMinutesWatched") or 0)
                td = self._drops.get(did)
                if td is None:
                    # Load campaign definitions directly from the channel's AvailableDrops
                    try:
                        av_r = self.gql_request(_with_vars(TDM_GQL_QUERIES["AvailableDrops"], {"channelID": str(channel_id)}))
                        for vc in ((((av_r or {}).get("data") or {}).get("channel") or {}).get("viewerDropCampaigns") or []):
                            if isinstance(vc, dict) and vc.get("id"):
                                camp = DropsCampaign(self, vc, {})
                                with self._lock:
                                    self.inventory = [c for c in self.inventory if c.id != camp.id] + [camp]
                                    self._campaigns[camp.id] = camp
                                    self._drops.update(camp.timed_drops)
                    except Exception:
                        pass
                    td = self._drops.get(did)
                if td is not None:
                    if req_m > 0 and td.required_minutes <= 0:
                        td.required_minutes = req_m
                    td.update_minutes(cur_m)
                    self._active_drop = td
                    self._last_progress_mono = time.monotonic()
                    self._countdown_sec = 60
                    return td
        except Exception:
            pass
        return None

    # --- Games Selection, Cleanup, Channel Discovery & Switching ---

    def _camp_display_game(self, camp: DropsCampaign) -> str:
        if camp.game.is_special() and "gta" in (camp.name or "").lower():
            return "Grand Theft Auto VI"
        return camp.game.name

    def get_available_games(self) -> list[str]:
        with self._lock:
            inv_snap = list(self.inventory)
        now = datetime.now(timezone.utc)
        seen: set[str] = set()
        out: list[str] = []
        for camp in inv_snap:
            if camp.expired or (camp.ends_at and camp.ends_at <= now):
                continue
            if camp.finished:
                continue
            gname = self._camp_display_game(camp)
            if gname and gname not in seen:
                seen.add(gname)
                out.append(gname)
        return out

    def set_target_game(self, game_name: str):
        raw = str(game_name or "").strip()
        if not raw or raw.startswith("🌐") or raw.lower().startswith("tutti"):
            target = ""
        else:
            target = raw
        prev_target = str(self.settings.get("target_game") or "").strip()
        self.settings["target_game"] = target
        if prev_target and prev_target != target:
            self.settings["priority"] = [g for g in (self.settings.get("priority") or []) if g != prev_target]
        if target:
            excl = list(self.settings.get("exclude") or [])
            if target in excl:
                excl.remove(target)
                self.settings["exclude"] = excl
            prio = [g for g in (self.settings.get("priority") or []) if g != target]
            prio.insert(0, target)
            self.settings["priority"] = prio
            self.pinned_channel_id = None
        with self._lock:
            if self.watching_channel is not None and not self.can_watch(self.watching_channel):
                self.watching_channel = None
                self._active_drop = None
        self.save_settings()
        self.log_console(f"Gioco target impostato: {target or 'Tutti (Coda Automatica)'}")
        self.change_state(MinerState.GAMES_UPDATE)
        self._watch_wake.set()
        self._notify_ui()

    def _alias_names_for_game(self, game_name: str) -> set[str]:
        gname = str(game_name or "").strip()
        aliases = {gname} if gname else set()
        with self._lock:
            inv_snap = list(self.inventory)
        for camp in inv_snap:
            dname = self._camp_display_game(camp)
            if dname.lower() == gname.lower() or camp.game.name.lower() == gname.lower():
                aliases.add(dname)
                aliases.add(camp.game.name)
        return {a for a in aliases if a}

    def add_to_queue(self, game_name: str):
        gname = str(game_name or "").strip()
        if not gname:
            return
        aliases = self._alias_names_for_game(gname)
        self.settings["target_game"] = ""
        excl = [g for g in (self.settings.get("exclude") or []) if g not in aliases]
        self.settings["exclude"] = excl
        prio = list(self.settings.get("priority") or [])
        if gname not in prio:
            prio.append(gname)
            self.settings["priority"] = prio
        self.save_settings()
        self.log_console(f"➕ Aggiunto alla coda: {gname}")
        self.change_state(MinerState.GAMES_UPDATE)
        self._watch_wake.set()
        self._notify_ui()

    def remove_from_queue(self, game_name: str):
        gname = str(game_name or "").strip()
        if not gname:
            return
        aliases = self._alias_names_for_game(gname)
        if str(self.settings.get("target_game") or "").strip() in aliases:
            self.settings["target_game"] = ""
        self.settings["priority"] = [g for g in (self.settings.get("priority") or []) if g not in aliases]
        excl = list(self.settings.get("exclude") or [])
        for a in aliases:
            if a not in excl:
                excl.append(a)
        self.settings["exclude"] = excl
        with self._lock:
            if self.watching_channel is not None:
                camp = self.get_active_campaign(self.watching_channel)
                ch_g = self.watching_channel.game.name if self.watching_channel.game else ""
                camp_g = self._camp_display_game(camp) if camp else ""
                if ch_g in aliases or camp_g in aliases:
                    self.watching_channel = None
                    self._active_drop = None
        self.save_settings()
        self.log_console(f"➖ Rimosso dalla coda: {gname}")
        self.change_state(MinerState.GAMES_UPDATE)
        self._watch_wake.set()
        self._notify_ui()

    def get_queue_summary(self, limit: int = 5) -> list[dict[str, Any]]:
        with self._lock:
            inv_snap = list(self.inventory)
            wanted_snap = list(self.wanted_games)
            wch = self.watching_channel
            active_camp = self.get_active_campaign(wch) if wch else None
        st = self.settings
        target = str(st.get("target_game") or "").strip().lower()
        exclude = set(st.get("exclude") or [])
        priority = list(st.get("priority") or [])
        pmode = self.get_priority_mode()
        priority_only = pmode is PriorityMode.PRIORITY_ONLY
        next_hour = datetime.now(timezone.utc) + timedelta(hours=1)

        sorted_camps = [c for c in inv_snap if c.can_earn_within(next_hour)]
        if not priority_only:
            if pmode is PriorityMode.ENDING_SOONEST:
                sorted_camps.sort(key=lambda c: c.ends_at)
            elif pmode is PriorityMode.LOW_AVBL_FIRST:
                sorted_camps.sort(key=lambda c: c.availability)
        sorted_camps.sort(
            key=lambda c: priority.index(self._camp_display_game(c))
            if self._camp_display_game(c) in priority
            else (priority.index(c.game.name) if c.game.name in priority else 999999)
        )

        items: list[dict[str, Any]] = []
        for camp in sorted_camps:
            dname = self._camp_display_game(camp)
            if target and dname.lower() != target and camp.game.name.lower() != target:
                continue
            if not target:
                if camp.game.name in exclude or dname in exclude:
                    continue
                if priority_only and camp.game.name not in priority and dname not in priority:
                    continue
            drop = camp.first_drop
            cur_m = drop.current_minutes if drop else 0
            req_m = drop.required_minutes if drop else 0
            rem_m = drop.remaining_minutes if drop else 0
            is_act = bool(
                (active_camp and active_camp.id == camp.id)
                or (not active_camp and len(items) == 0 and camp.game in wanted_snap and wch is not None)
            )
            items.append({
                "pos": len(items) + 1,
                "game": dname,
                "campaign": camp.name,
                "drop": drop.rewards_text() if drop else "Drop attivo",
                "cur_min": cur_m,
                "req_min": req_m,
                "rem_min": rem_m,
                "active": is_act,
            })
            if len(items) >= limit:
                break
        items.sort(key=lambda it: (0 if it["active"] else 1, it["pos"]))
        for idx, it in enumerate(items, start=1):
            it["pos"] = idx
        return items

    def _do_games_update(self):
        with self._lock:
            inv_snap = list(self.inventory)

        # Auto-claim any claimable drops first
        if self.app.config_data.get("auto_claim_drops", True):
            for camp in inv_snap:
                if not camp.upcoming:
                    for d in list(camp.drops):
                        if d.can_claim:
                            d.claim()

        if not inv_snap:
            with self._lock:
                self.wanted_games.clear()
            return

        st = self.settings
        target_game = str(st.get("target_game") or "").strip().lower()
        exclude = set(st.get("exclude") or [])
        priority = list(st.get("priority") or [])
        pmode = self.get_priority_mode()
        priority_only = pmode is PriorityMode.PRIORITY_ONLY
        next_hour = datetime.now(timezone.utc) + timedelta(hours=1)

        sorted_camps = list(inv_snap)
        if not priority_only:
            if pmode is PriorityMode.ENDING_SOONEST:
                sorted_camps.sort(key=lambda c: c.ends_at)
            elif pmode is PriorityMode.LOW_AVBL_FIRST:
                sorted_camps.sort(key=lambda c: c.availability)
        sorted_camps.sort(
            key=lambda c: priority.index(self._camp_display_game(c))
            if self._camp_display_game(c) in priority
            else (priority.index(c.game.name) if c.game.name in priority else 999999)
        )

        wanted: list[Game] = []
        for camp in sorted_camps:
            g = camp.game
            dname = self._camp_display_game(camp)
            if target_game:
                if dname.lower() != target_game and g.name.lower() != target_game:
                    continue
                if camp.can_earn_within(next_hour):
                    if g not in wanted:
                        wanted.append(g)
                    if dname == "Grand Theft Auto VI":
                        gta_g = Game({"id": 1867279146, "name": "Grand Theft Auto VI", "slug": "grand-theft-auto-vi"})
                        if gta_g not in wanted:
                            wanted.append(gta_g)
                continue

            if (
                g not in wanted
                and g.name not in exclude
                and dname not in exclude
                and (not priority_only or g.name in priority or dname in priority)
                and camp.can_earn_within(next_hour)
            ):
                wanted.append(g)
                if g.is_special() and "gta" in camp.name.lower():
                    gta_g = Game({"id": 1867279146, "name": "Grand Theft Auto VI", "slug": "grand-theft-auto-vi"})
                    if gta_g not in wanted:
                        wanted.append(gta_g)

        with self._lock:
            self.wanted_games = wanted
            if self.watching_channel is not None and not self.can_watch(self.watching_channel):
                self.watching_channel = None

    def _do_channels_cleanup(self):
        self._set_status("Pulizia lista canali...")
        with self._lock:
            all_chs = list(self.channels.values())
            self.channels.clear()
        if all_chs:
            topics = []
            for ch in all_chs:
                topics.append(f"video-playback-by-id.{ch.id}")
                topics.append(f"broadcast-settings-update.{ch.id}")
            self.pubsub.remove_topics(topics)

    def _get_player_live_login(self) -> str:
        if getattr(self.app, "is_playing_vod", False) or getattr(self.app, "is_multiview", False):
            return ""
        return str(getattr(self.app, "current_channel", "") or "").strip().lower()

    def _bulk_check_online(self, ch_list: list[Channel]):
        if not ch_list:
            return
        acl_streams: dict[int, dict] = {}
        for batch in _chunks(ch_list, 20):
            ops = [_with_vars(TDM_GQL_QUERIES["GetStreamInfo"], {"channel": ch.login}) for ch in batch]
            try:
                res_list = self.gql_request(ops)
                if not isinstance(res_list, list):
                    res_list = [res_list]
                for rj in res_list:
                    ud = ((rj or {}).get("data") or {}).get("user")
                    if isinstance(ud, dict) and ud.get("id"):
                        acl_streams[int(ud["id"])] = ud
            except Exception:
                pass

        avail_map: dict[int, list[dict]] = {}
        if self.settings.get("available_drops_check", False):
            online_ids = [cid for cid, u in acl_streams.items() if u.get("stream") is not None]
            for batch in _chunks(online_ids, 20):
                ops = [_with_vars(TDM_GQL_QUERIES["AvailableDrops"], {"channelID": str(cid)}) for cid in batch]
                try:
                    res_list = self.gql_request(ops)
                    if not isinstance(res_list, list):
                        res_list = [res_list]
                    for rj in res_list:
                        cd = ((rj or {}).get("data") or {}).get("channel")
                        if isinstance(cd, dict) and cd.get("id"):
                            avail_map[int(cd["id"])] = cd.get("viewerDropCampaigns") or []
                except Exception:
                    pass

        for ch in ch_list:
            ud = acl_streams.get(ch.id)
            if ud and ud.get("stream"):
                ch.external_update(ud, avail_map.get(ch.id, []))

    def _resolve_game_slug(self, game: Game) -> str:
        try:
            vars_d: dict[str, Any] = {}
            if getattr(game, "id", 0):
                vars_d["id"] = str(game.id)
            if getattr(game, "name", ""):
                vars_d["name"] = str(game.name)
            if not vars_d:
                return ""
            q = {
                "query": "query($id: ID, $name: String){ byId: game(id: $id){ slug } byName: game(name: $name){ slug } }",
                "variables": vars_d,
            }
            rj = self.gql_request(q)
            data = (rj or {}).get("data") or {}
            g_obj = data.get("byId") or data.get("byName") or {}
            slug = str(g_obj.get("slug") or "").strip()
            if slug:
                game.slug = slug
            return slug
        except Exception:
            return ""

    def _get_live_streams_for_game(self, game: Game, limit: int = 20, drops_enabled: bool = True) -> list[Channel]:
        filters = ["DROPS_ENABLED"] if drops_enabled else []
        try:
            resp = self.gql_request(
                _with_vars(
                    TDM_GQL_QUERIES["GameDirectory"],
                    {"limit": limit, "slug": game.slug, "options": {"includeRestricted": ["SUB_ONLY_LIVE"], "systemFilters": filters}},
                )
            )
            g_data = ((resp or {}).get("data") or {}).get("game")
            if g_data is None:
                real_slug = self._resolve_game_slug(game)
                if real_slug and real_slug != game.slug:
                    game.slug = real_slug
                if real_slug:
                    resp = self.gql_request(
                        _with_vars(
                            TDM_GQL_QUERIES["GameDirectory"],
                            {"limit": limit, "slug": real_slug, "options": {"includeRestricted": ["SUB_ONLY_LIVE"], "systemFilters": filters}},
                        )
                    )
                    g_data = ((resp or {}).get("data") or {}).get("game")
            edges = ((g_data or {}).get("streams") or {}).get("edges") or []
            return [
                Channel.from_directory(self, ed["node"], drops_enabled=drops_enabled)
                for ed in edges
                if isinstance(ed, dict) and isinstance(ed.get("node"), dict) and ed["node"].get("broadcaster")
            ]
        except Exception:
            return []

    def _do_channels_fetch(self):
        self._set_status("Ricerca canali live con Drop...")
        next_hour = datetime.now(timezone.utc) + timedelta(hours=1)
        no_acl: set[Game] = set()
        acl_chs: list[Channel] = []
        seen_ids: set[int] = set()

        special_games: set[Game] = set()
        for camp in self.inventory:
            if camp.game in self.wanted_games and camp.can_earn_within(next_hour):
                if camp.allowed_channels:
                    for ch in camp.allowed_channels:
                        if ch.id not in seen_ids:
                            seen_ids.add(ch.id)
                            acl_chs.append(ch)
                elif camp.game.is_special():
                    if "gta" in camp.name.lower():
                        special_games.add(Game({"id": 1867279146, "name": "Grand Theft Auto VI", "slug": "grand-theft-auto-vi"}))
                else:
                    no_acl.add(camp.game)

        self._bulk_check_online(acl_chs)
        new_channels: dict[int, Channel] = {ch.id: ch for ch in acl_chs}

        # Include player's active channel if watching live so it's trackable and mineable first
        cur_lg = self._get_player_live_login()
        if cur_lg:
            try:
                p_ch = self._resolve_channel_by_login(cur_lg)
                if p_ch is not None:
                    new_channels[p_ch.id] = p_ch
            except Exception:
                pass

        for g in (no_acl | special_games):
            for ch in self._get_live_streams_for_game(g, limit=18, drops_enabled=True):
                if ch.id not in new_channels:
                    new_channels[ch.id] = ch

        ordered = list(new_channels.values())
        ordered.sort(key=lambda c: c.viewers if c.viewers is not None else -1, reverse=True)
        ordered.sort(key=lambda c: c.acl_based, reverse=True)
        ordered.sort(key=self._get_channel_priority)
        ordered = ordered[:MAX_CHANNELS]

        with self._lock:
            self.channels.clear()
            for ch in ordered:
                self.channels[ch.id] = ch

        # Single PubSub socket holds max 50 topics: 3 user topics + max 23 channels * 2 = 49 <= 50
        topics = {}
        for ch in ordered[:23]:
            topics[f"video-playback-by-id.{ch.id}"] = self._on_pubsub_stream_state
            topics[f"broadcast-settings-update.{ch.id}"] = self._on_pubsub_stream_update
        self.pubsub.add_topics(topics)
        self.log_console(f"Trovati {len(ordered)} canali candidati ({sum(1 for c in ordered if c.online)} online).")
        self._notify_ui(force=True)

    def _resolve_channel_by_login(self, login: str) -> Channel | None:
        resp = self.gql_request(_with_vars(TDM_GQL_QUERIES["GetStreamInfo"], {"channel": login}))
        ud = ((resp or {}).get("data") or {}).get("user")
        if not isinstance(ud, dict) or not ud.get("id"):
            return None
        ch = Channel(self, id=int(ud["id"]), login=login, display_name=ud.get("displayName"))
        if ud.get("stream"):
            ch._stream = Stream.from_get_stream(ch, ud)
        return ch

    def _get_channel_priority(self, ch: Channel) -> int:
        if ch.game is None or ch.game not in self.wanted_games:
            return 999999
        return self.wanted_games.index(ch.game)

    def can_watch(self, ch: Channel) -> bool:
        if not ch.online:
            return False
        target_game = str(self.settings.get("target_game") or "").strip().lower()
        exclude = {str(e).strip().lower() for e in (self.settings.get("exclude") or []) if e}
        with self._lock:
            inv_snap = list(self.inventory)
            wanted_snap = list(self.wanted_games)
        for camp in inv_snap:
            dname = self._camp_display_game(camp)
            if dname.lower() in exclude or camp.game.name.lower() in exclude:
                continue
            if camp.game not in wanted_snap:
                continue
            if target_game:
                if dname.lower() != target_game and camp.game.name.lower() != target_game:
                    continue
                if ch.game is not None and ch.game.name.lower() != target_game and ch.game.name.lower() != camp.game.name.lower():
                    continue
            if camp.can_earn(ch) and (
                (ch.game is not None and ch.drops_enabled and ch.game in wanted_snap)
                or (camp.game.is_special() and (not target_game or dname.lower() == target_game))
            ):
                return True
        return False

    def _do_channel_switch(self):
        self._set_status("Selezione canale...")
        chosen: Channel | None = None

        # 1. Manual user pin via "🎯 Mina Questo"
        if self.pinned_channel_id is not None:
            cand = self.channels.get(self.pinned_channel_id)
            if cand is not None and cand.online and self.can_watch(cand):
                chosen = cand

        # 2. Best eligible channel by priority order
        best_prio_ch: Channel | None = None
        best_prio_val = 999999
        for ch in sorted(self.channels.values(), key=self._get_channel_priority):
            if self.can_watch(ch):
                best_prio_ch = ch
                best_prio_val = self._get_channel_priority(ch)
                break

        # 3. Prefer user's active Twixy live channel if it matches top queue priority (or is the only wanted game)
        if chosen is None and self.settings.get("prefer_watched_channel", True):
            cur_lg = self._get_player_live_login()
            if cur_lg:
                for ch in self.channels.values():
                    if ch.login == cur_lg and ch.online and self.can_watch(ch):
                        if best_prio_ch is None or self._get_channel_priority(ch) <= best_prio_val:
                            chosen = ch
                        break

        if chosen is None:
            chosen = best_prio_ch

        if chosen is not None:
            prev = self.watching_channel
            self.watching_channel = chosen
            mining_on = bool(self.settings.get("auto_mine_enabled", True) or self.pinned_channel_id is not None)
            self._set_status(f"Guardando {chosen.name}" if mining_on else f"In pausa (pronto: {chosen.name})")
            if prev is None or prev.id != chosen.id:
                if mining_on:
                    self.log_console(f"🎯 Canale attivo per Drops: {chosen.name} ({chosen.game or 'Live'})")
                self._sync_current_drop_session(chosen.id)
                self._watch_wake.set()
                if mining_on and self.settings.get("sync_player_on_snipe", False):
                    cur_lg = self._get_player_live_login()
                    if cur_lg != chosen.login:
                        self.app._safe_ui(lambda lg=chosen.login: self.app.start_live_stream(lg))
            self._notify_ui(force=True)
        else:
            self.watching_channel = None
            self._set_status("Inattivo (nessun canale live)")
            self._notify_ui(force=True)

    def get_active_campaign(self, channel: Channel | None = None) -> DropsCampaign | None:
        ch = channel or self.watching_channel
        if ch is None:
            return None
        matches = [c for c in self.inventory if c.can_earn(ch)]
        if matches:
            matches.sort(key=lambda c: c.remaining_minutes)
            return matches[0]
        # Secondary match even if Special Event wasn't in wanted_games yet
        cur_drop = self._active_drop
        if cur_drop is not None and cur_drop.campaign.active:
            return cur_drop.campaign
        return None

    # --- TDM 20-Second Watch Loop & DropCurrentSessionContext Sync ---

    def _watch_loop(self):
        while not self.stop_requested:
            self._watch_wake.clear()
            if self._suspended:
                self._watch_wake.wait(timeout=2.0)
                continue
            if not self.access_token or (not self.settings.get("auto_mine_enabled", True) and self.pinned_channel_id is None):
                self._watch_wake.wait(timeout=2.0)
                continue
            ch = self.watching_channel
            if ch is None:
                self._watch_wake.wait(timeout=2.0)
                continue
            if not ch.online:
                self.watching_channel = None
                self.change_state(MinerState.CHANNEL_SWITCH)
                time.sleep(1.0)
                continue

            t0 = time.monotonic()
            ok = ch.send_watch()
            # Backup 60s Spade GQL pulse once per minute
            now_wall = time.time()
            if now_wall - self._last_spade_ts >= 58.0:
                self._last_spade_ts = now_wall
                ch.send_watch_gql()

            if ok:
                self.log_console(f"Watch pulse (20s HLS HEAD) -> #{ch.login} OK")
            else:
                self.log_console(f"Watch pulse fallito su #{ch.login}")

            # Wait ~15s then inspect DropCurrentSessionContext if WS didn't deliver progress
            elapsed_1 = time.monotonic() - t0
            wait_1 = max(0.5, 15.0 - elapsed_1)
            if self._watch_wake.wait(timeout=wait_1):
                continue
            if self.stop_requested:
                break

            now_m = time.monotonic()
            if now_m - self._last_progress_mono >= 55.0:
                td = self._sync_current_drop_session(ch.id)
                if td is not None:
                    self.log_console(
                        f"DropCurrentSession -> {td.rewards_text()} ({td.current_minutes}/{td.required_minutes} min)"
                    )
                    if td.can_claim and not td.is_claimed and self.app.config_data.get("auto_claim_drops", True):
                        td.claim()
                else:
                    camp = self.get_active_campaign(ch)
                    if camp is not None:
                        camp.bump_minutes(ch)
                        fd = camp.first_drop
                        if fd is not None:
                            self._active_drop = fd
                            self._last_progress_mono = time.monotonic()

            elapsed_2 = time.monotonic() - t0
            rem_wait = max(0.2, WATCH_INTERVAL_SEC - elapsed_2)
            self._watch_wake.wait(timeout=rem_wait)

    # --- PubSub Event Handlers ---

    def _on_pubsub_drop(self, _topic: str, msg: dict):
        mtype = msg.get("type")
        if mtype not in ("drop-progress", "drop-claim"):
            return
        data = msg.get("data") or {}
        did = str(data.get("drop_id") or "")
        drop = self._drops.get(did)
        if mtype == "drop-claim":
            inst = str(data.get("drop_instance_id") or "")
            if drop is None:
                self.log_console(f"WS drop-claim per ID sconosciuto {did}")
                return
            drop.update_claim(inst)
            self.log_console(f"WS Drop pronto da riscattare: {drop.rewards_text()}")
            if self.app.config_data.get("auto_claim_drops", True):
                drop.claim()
            time.sleep(4.0)
            wch = self.watching_channel
            if wch is not None:
                self._sync_current_drop_session(wch.id)
            if drop.campaign.can_earn(wch):
                self._watch_wake.set()
            else:
                self.change_state(MinerState.INVENTORY_FETCH)
            return

        cur_m = int(data.get("current_progress_min") or 0)
        req_m = int(data.get("required_progress_min") or 0)
        if drop is not None:
            if req_m > 0 and drop.required_minutes <= 0:
                drop.required_minutes = req_m
            self.log_console(f"WS Drop update: {drop.rewards_text()} ({cur_m}/{drop.required_minutes}m)")
            drop.update_minutes(cur_m)
            self._active_drop = drop
            self._last_progress_mono = time.monotonic()
            self._countdown_sec = 60
            self._notify_ui()

    def _on_pubsub_notif(self, _topic: str, msg: dict):
        if msg.get("type") == "create-notification":
            nt = ((msg.get("data") or {}).get("notification") or {}).get("type")
            if nt in ("user_drop_reward_reminder_notification", "quests_viewer_reward_campaign_earned_emote"):
                self.change_state(MinerState.INVENTORY_FETCH)

    def _on_pubsub_points(self, _topic: str, msg: dict):
        if msg.get("type") == "claim-available" and self.app.config_data.get("auto_claim_points", True):
            claim = ((msg.get("data") or {}).get("claim") or {})
            cid = str(claim.get("id") or "")
            chid = str(claim.get("channel_id") or "")
            if cid and chid:
                try:
                    self.gql_request(
                        _with_vars(TDM_GQL_QUERIES["ClaimCommunityPoints"], {"input": {"claimID": cid, "channelID": chid}})
                    )
                    self.log_console(f"🪙 +50 Punti Canale riscattati via PubSub")
                except Exception:
                    pass

    def _on_pubsub_stream_state(self, topic: str, msg: dict):
        try:
            chid = int(topic.rsplit(".", 1)[-1])
        except Exception:
            return
        ch = self.channels.get(chid)
        if ch is None:
            return
        mt = msg.get("type")
        if mt == "viewcount":
            if not ch.online:
                ch.check_online()
            else:
                ch.viewers = int(msg.get("viewers") or 0)
                self._notify_ui()
        elif mt == "stream-down":
            ch.set_offline()
        elif mt == "stream-up":
            ch.check_online()

    def _on_pubsub_stream_update(self, topic: str, _msg: dict):
        try:
            chid = int(topic.rsplit(".", 1)[-1])
        except Exception:
            return
        ch = self.channels.get(chid)
        if ch is not None:
            ch.check_online()

    def on_channel_update(self, ch: Channel, before: Stream | None, after: Stream | None):
        w = self.watching_channel
        if w is not None and w.id == ch.id and not self.can_watch(ch):
            self.log_console(f"{ch.name} non è più idoneo o è offline — cambio canale.")
            self.change_state(MinerState.CHANNEL_SWITCH)
        elif before is None and after is not None and self.pinned_channel_id is None:
            if w is None and self.can_watch(ch):
                self.change_state(MinerState.CHANNEL_SWITCH)
        self._notify_ui()

    def pin_and_watch_channel(self, ch: Channel):
        self.pinned_channel_id = ch.id
        self.watching_channel = ch
        self._set_status(f"Guardando {ch.name}")
        self.log_console(f"📌 Selezionato manualmente #{ch.login} per mining Drops")
        self._sync_current_drop_session(ch.id)
        self._watch_wake.set()
        self._notify_ui()

    def _sync_legacy_drops_list(self):
        """Populate `app.current_drops_list` for Twixy topbar/deck Drops Attivi badge."""
        cur_lg = self._get_player_live_login()
        cur_game = str(((getattr(self.app, "current_live_context", None) or {}).get("game_name")) or "").lower()
        out = []
        for camp in list(self.inventory):
            if camp.expired:
                continue
            is_cur = bool(cur_game and camp.game.name.lower() == cur_game) or bool(
                self.watching_channel and cur_lg and self.watching_channel.login == cur_lg and camp.can_earn(self.watching_channel)
            )
            for d in camp.drops:
                out.append({
                    "id": d.id,
                    "campaign_id": camp.id,
                    "game_name": camp.game.name,
                    "campaign_name": camp.name,
                    "reward_name": d.rewards_text(),
                    "required_min": d.required_minutes,
                    "current_min": d.current_minutes,
                    "claimed": d.is_claimed,
                    "drop_instance_id": d.claim_id or "",
                    "is_current_game": is_cur,
                })
        try:
            self.app.current_drops_list = out
        except Exception:
            pass


def ensure_tdm_miner(app) -> TwitchDropsMinerCore:
    miner = getattr(app, "tdm_miner", None)
    if miner is None:
        miner = TwitchDropsMinerCore(app)
        app.tdm_miner = miner
    miner.start()
    return miner


# ---------------------------------------------------------------------------
# Full TwitchDropsMiner 4-Tab GUI inside Twixy's Drops Drawer
# ---------------------------------------------------------------------------


def _canvas_round_rect(canvas: tk.Canvas, x1: float, y1: float, x2: float, y2: float, r: float = 8, **kwargs):
    r = min(r, max(0, (x2 - x1) / 2), max(0, (y2 - y1) / 2))
    pts = [
        x1 + r, y1,
        x2 - r, y1,
        x2, y1,
        x2, y1 + r,
        x2, y2 - r,
        x2, y2,
        x2 - r, y2,
        x1 + r, y2,
        x1, y2,
        x1, y2 - r,
        x1, y1 + r,
        x1, y1,
    ]
    return canvas.create_polygon(pts, smooth=True, **kwargs)


class _CanvasListView(ctk.CTkFrame):
    """Single-Canvas scrollable list with crisp hitboxes & minimal HWNDs."""

    def __init__(self, master, height: int = 0, bg_color=None, border_width: int = 1, corner_radius: int = 10):
        bg = bg_color if bg_color is not None else THEME["bg_card"]
        super().__init__(
            master,
            fg_color=bg,
            corner_radius=corner_radius,
            border_width=border_width,
            border_color=THEME["border"],
            height=height if height > 0 else 200,
        )
        if height > 0:
            self.pack_propagate(False)
        self._bg_hex = _state.tk_color(bg)
        self._canvas = tk.Canvas(
            self,
            bd=0,
            highlightthickness=0,
            bg=self._bg_hex,
            takefocus=0,
        )
        self._vbar = ctk.CTkScrollbar(self, orientation="vertical", command=self._canvas.yview, width=10)
        self._canvas.configure(yscrollcommand=self._vbar.set)
        self._vbar.pack(side="right", fill="y", padx=(0, 3), pady=4)
        self._canvas.pack(side="left", fill="both", expand=True, padx=(4, 0), pady=4)

        self._hitboxes: list[tuple[float, float, float, float, Any]] = []
        self._draw_fn = None
        self._last_w = 0
        self._resize_job = None

        self._canvas.bind("<Configure>", self._on_configure)
        self._canvas.bind("<Button-1>", self._on_click)
        self._canvas.bind("<Motion>", self._on_motion)
        self._canvas.bind("<Leave>", lambda _e: self._safe_cursor(""))
        self._canvas.bind("<Enter>", lambda _e: self._bind_wheel(True))
        self._canvas.bind("<MouseWheel>", self._on_wheel)

    def _safe_cursor(self, cur: str):
        try:
            if self._canvas.winfo_exists():
                self._canvas.configure(cursor=cur)
        except tk.TclError:
            pass

    def _bind_wheel(self, active: bool):
        if not active:
            return
        try:
            if self._canvas.winfo_exists():
                self._canvas.focus_set()
        except tk.TclError:
            pass

    def _on_wheel(self, event):
        try:
            if not self._canvas.winfo_exists():
                return
            from .anim import smooth_scroll_canvas
            return smooth_scroll_canvas(self._canvas, event, step_px=105.0)
        except Exception:
            pass

    def _on_configure(self, event):
        w = int(getattr(event, "width", 0) or 0)
        if w <= 10 or abs(w - self._last_w) < 3:
            return
        self._last_w = w
        if self._resize_job is not None:
            try:
                self.after_cancel(self._resize_job)
            except Exception:
                pass
        try:
            self._resize_job = self.after(20, self.redraw)
        except tk.TclError:
            pass

    def _on_click(self, event):
        try:
            cx = self._canvas.canvasx(event.x)
            cy = self._canvas.canvasy(event.y)
        except tk.TclError:
            return
        for x1, y1, x2, y2, cb in reversed(self._hitboxes):
            if x1 <= cx <= x2 and y1 <= cy <= y2:
                try:
                    cb()
                except Exception:
                    pass
                break

    def _on_motion(self, event):
        try:
            cx = self._canvas.canvasx(event.x)
            cy = self._canvas.canvasy(event.y)
        except tk.TclError:
            return
        hit = any(x1 <= cx <= x2 and y1 <= cy <= y2 for x1, y1, x2, y2, _ in self._hitboxes)
        self._safe_cursor("hand2" if hit else "")

    def add_hitbox(self, x1: float, y1: float, x2: float, y2: float, callback):
        self._hitboxes.append((x1, y1, x2, y2, callback))

    def set_draw_fn(self, fn):
        self._draw_fn = fn
        self.redraw()

    def redraw(self):
        self._resize_job = None
        try:
            if not self.winfo_exists() or not self._canvas.winfo_exists():
                return
        except tk.TclError:
            return
        if self._draw_fn is None:
            return
        try:
            y_frac = self._canvas.yview()[0]
        except Exception:
            y_frac = 0.0
        w = max(self._canvas.winfo_width(), self._last_w, 320)
        h = max(self._canvas.winfo_height(), 80)
        self._canvas.delete("all")
        self._hitboxes.clear()
        total_h = 0
        try:
            total_h = int(self._draw_fn(self._canvas, self, w) or 0)
        except tk.TclError:
            return
        self._canvas.configure(scrollregion=(0, 0, w, max(total_h, h)))
        if total_h > h and y_frac > 0:
            try:
                self._canvas.yview_moveto(min(y_frac, max(0.0, 1.0 - (h / max(1, total_h)))))
            except tk.TclError:
                pass


def _tdm_render_inapp_drops_tab(self, seq=None):
    """Render the complete TwitchDropsMiner GUI inside Twixy's in-app Drops drawer."""
    miner = ensure_tdm_miner(self)
    self._drops_dialog_open = True
    try:
        if getattr(self, "_inapp_menu_open", False) and not getattr(self, "_inapp_drawer_animating", False):
            self.after_idle(lambda: self._position_inapp_drawer(0) if getattr(self, "_inapp_menu_open", False) else None)
    except Exception:
        pass

    root_body = self._inapp_body
    for w in root_body.winfo_children():
        w.destroy()

    # ---------- Top Drops Header (semplice e immediato) ----------
    hdr = ctk.CTkFrame(root_body, fg_color=THEME["bg_card"], corner_radius=12, border_width=1, border_color=THEME["border"])
    hdr.pack(fill="x", padx=10, pady=(8, 6))

    hdr_top = ctk.CTkFrame(hdr, fg_color="transparent")
    hdr_top.pack(fill="x", padx=10, pady=(8, 4))

    ctk.CTkLabel(
        hdr_top,
        text="🎁 Twitch Drops",
        font=ctk.CTkFont("Segoe UI", 14, "bold"),
        text_color=_state.core.C_CYAN,
    ).pack(side="left")

    mine_on_var = tk.BooleanVar(value=bool(miner.settings.get("auto_mine_enabled", True)))

    def _on_toggle_master_mine():
        en = bool(mine_on_var.get())
        miner.settings["auto_mine_enabled"] = en
        miner.save_settings()
        miner._watch_wake.set()
        if en:
            miner.trigger_reload()
        _update_top_bars()

    master_sw = ctk.CTkSwitch(
        hdr_top,
        text="Attivo" if mine_on_var.get() else "Spento",
        variable=mine_on_var,
        command=_on_toggle_master_mine,
        width=42,
        font=ctk.CTkFont("Segoe UI", 11, "bold"),
        text_color=("#059669", "#34D399") if mine_on_var.get() else THEME["text_dim"],
        progress_color=_state.core.C_GREEN,
    )
    master_sw.pack(side="left", padx=(12, 0))

    btn_switch_ch = ctk.CTkButton(
        hdr_top, text="⏭ Cambia", width=78, height=26, corner_radius=8,
        fg_color=_state.core.C_BG_INPUT, hover_color=THEME["bg_card_hover"],
        text_color=THEME["text_main"], font=ctk.CTkFont("Segoe UI", 11, "bold"),
        command=miner.force_channel_switch,
    )
    btn_switch_ch.pack(side="right", padx=(4, 0))

    btn_reload = ctk.CTkButton(
        hdr_top, text="🔄 Aggiorna", width=84, height=26, corner_radius=8,
        fg_color=_state.core.C_ACCENT, hover_color=_state.core.C_ACCENT_HOVER,
        text_color="#ffffff", font=ctk.CTkFont("Segoe UI", 11, "bold"),
        command=miner.trigger_reload,
    )
    btn_reload.pack(side="right")

    if hasattr(self, "_bind_tooltip"):
        self._bind_tooltip(master_sw, "Attiva o metti in pausa il farm automatico dei Drop in background")
        self._bind_tooltip(btn_switch_ch, "Passa a un altro canale live con Drop attivi")
        self._bind_tooltip(btn_reload, "Ricarica subito campagne Drop e canali live")

    hdr_meta = ctk.CTkFrame(hdr, fg_color="transparent")
    hdr_meta.pack(fill="x", padx=10, pady=(0, 8))

    status_lbl = ctk.CTkLabel(
        hdr_meta, text="",
        font=ctk.CTkFont("Segoe UI", 11), text_color=THEME["text_main"], anchor="w",
    )
    status_lbl.pack(side="left", fill="x", expand=True)

    ws_lbl = ctk.CTkLabel(
        hdr_meta, text="",
        font=ctk.CTkFont("Segoe UI", 10, "bold"),
        text_color=("#059669", "#34D399") if miner.pubsub.connected else ("#B45309", "#FBBF24"),
    )
    ws_lbl.pack(side="right")

    # ---------- 4 Segmented TDM Tabs ----------
    tab_var = tk.StringVar(value=getattr(self, "_tdm_ui_tab", "⛏️ Miner"))
    seg = ctk.CTkSegmentedButton(
        root_body,
        values=["⛏️ Miner", "🎒 Inventario", "⚙️ Impostazioni", "❓ Guida"],
        variable=tab_var,
        height=32,
        font=ctk.CTkFont("Segoe UI", 11, "bold"),
        fg_color=_state.core.C_BG_INPUT,
        selected_color=_state.core.C_ACCENT,
        selected_hover_color=_state.core.C_ACCENT_HOVER,
        unselected_color=THEME["bg_card"],
        unselected_hover_color=THEME["bg_card_hover"],
        text_color=THEME["text_main"],
    )
    seg.pack(fill="x", padx=10, pady=(2, 6))

    content_area = ctk.CTkFrame(root_body, fg_color="transparent")
    content_area.pack(fill="both", expand=True, padx=10, pady=(0, 8))

    state_ui = {"refs": {}, "last_console_len": -1, "tick_job": None, "show_log": False}

    def _update_top_bars():
        try:
            if not root_body.winfo_exists() or getattr(self, "_inapp_tab_seq", 0) != (seq if seq is not None else getattr(self, "_inapp_tab_seq", 0)):
                return
            is_en = bool(miner.settings.get("auto_mine_enabled", True))
            if mine_on_var.get() != is_en:
                mine_on_var.set(is_en)
            master_sw.configure(
                text="Attivo" if is_en else "Spento",
                text_color=("#059669", "#34D399") if is_en else THEME["text_dim"],
            )
            wch = miner.watching_channel
            cur_player_ch = str(getattr(self, "current_channel", "") or "").strip()
            if not is_en:
                st_line = "⏸ Farm in pausa — attiva lo switch qui sopra per minare Drop in background."
            elif wch is not None:
                if cur_player_ch and cur_player_ch.lower() != str(wch.login or "").lower() and not getattr(self, "is_playing_vod", False):
                    st_line = f"🟢 Minando in background: #{wch.name} (intanto guardi #{cur_player_ch})"
                else:
                    st_line = f"🟢 Minando Drop su #{wch.name}"
            else:
                st_line = f"⏳ {miner.status_text}"
            status_lbl.configure(text=st_line)
            ws_c = ("#059669", "#34D399") if miner.pubsub.connected else ("#B45309", "#FBBF24")
            ws_lbl.configure(text="● Live" if miner.pubsub.connected else "◌ Connessione...", text_color=ws_c)
        except tk.TclError:
            pass

    def _build_miner_tab():
        for w in content_area.winfo_children():
            w.destroy()

        # 1) Scegli i giochi da farmare
        target_card = ctk.CTkFrame(content_area, fg_color=THEME["bg_card"], corner_radius=12, border_width=1, border_color=THEME["border"])
        target_card.pack(fill="x", pady=(0, 6))

        t_row = ctk.CTkFrame(target_card, fg_color="transparent")
        t_row.pack(fill="x", padx=10, pady=(7, 4))
        ctk.CTkLabel(
            t_row, text="1. Giochi da farmare:", font=ctk.CTkFont("Segoe UI", 11, "bold"), text_color=THEME["text_main"],
        ).pack(side="left", padx=(0, 6))

        avail_games = miner.get_available_games()
        if not avail_games:
            avail_games = ["Grand Theft Auto VI"]
        add_var = tk.StringVar(value=avail_games[0])

        add_menu = ctk.CTkOptionMenu(
            t_row,
            variable=add_var,
            values=avail_games,
            height=26,
            corner_radius=7,
            fg_color=_state.core.C_BG_INPUT,
            button_color=_state.core.C_ACCENT,
            button_hover_color=_state.core.C_ACCENT_HOVER,
            text_color=THEME["text_main"],
            font=ctk.CTkFont("Segoe UI", 11, "bold"),
        )
        add_menu.pack(side="left", fill="x", expand=True, padx=(0, 6))

        ctk.CTkButton(
            t_row,
            text="+ Aggiungi",
            width=84,
            height=26,
            corner_radius=7,
            fg_color=_state.core.C_GREEN,
            hover_color="#059669",
            text_color="#FFFFFF",
            font=ctk.CTkFont("Segoe UI", 11, "bold"),
            command=lambda: (miner.add_to_queue(add_var.get()), _refresh_miner_tab()),
        ).pack(side="right")

        queue_canvas = _CanvasListView(target_card, height=84, bg_color=_state.core.C_BG_INPUT, border_width=0, corner_radius=8)
        queue_canvas.pack(fill="x", padx=8, pady=(0, 7))

        # 2) Drop attualmente in progresso
        prog_card = ctk.CTkFrame(content_area, fg_color=THEME["bg_card"], corner_radius=12, border_width=1, border_color=_state.core.C_ACCENT)
        prog_card.pack(fill="x", pady=(0, 6))

        p_hdr = ctk.CTkFrame(prog_card, fg_color="transparent")
        p_hdr.pack(fill="x", padx=10, pady=(7, 2))
        p_game_lbl = ctk.CTkLabel(p_hdr, text="2. Drop in corso", font=ctk.CTkFont("Segoe UI", 12, "bold"), text_color=THEME["text_main"])
        p_game_lbl.pack(side="left")
        p_timer_lbl = ctk.CTkLabel(p_hdr, text="", font=ctk.CTkFont("Consolas", 11, "bold"), text_color=_state.core.C_CYAN)
        p_timer_lbl.pack(side="right")

        p_drop_lbl = ctk.CTkLabel(prog_card, text="Nessun drop in corso.", font=ctk.CTkFont("Segoe UI", 11), text_color=THEME["text_dim"], anchor="w")
        p_drop_lbl.pack(fill="x", padx=10, pady=(0, 4))

        drop_bar = ctk.CTkProgressBar(prog_card, height=9, progress_color=_state.core.C_GREEN, fg_color=_state.core.C_BG_INPUT)
        drop_bar.pack(fill="x", padx=10, pady=(0, 3))
        drop_bar.set(0.0)

        p_foot = ctk.CTkFrame(prog_card, fg_color="transparent")
        p_foot.pack(fill="x", padx=10, pady=(0, 7))
        p_pct_lbl = ctk.CTkLabel(p_foot, text="0 / 0 min (0%)", font=ctk.CTkFont("Consolas", 11), text_color=THEME["text_main"])
        p_pct_lbl.pack(side="left")

        p_claim_btn = ctk.CTkButton(
            p_foot, text="🎁 Riscatta Drop", width=116, height=24, corner_radius=7,
            fg_color=_state.core.C_GREEN, hover_color="#059669", text_color="#FFFFFF",
            font=ctk.CTkFont("Segoe UI", 11, "bold"),
        )

        # 3) Canali live con Drop (Mina in background o ▶ Guarda nel player)
        ch_hdr = ctk.CTkFrame(content_area, fg_color="transparent")
        ch_hdr.pack(fill="x", pady=(2, 2))
        ctk.CTkLabel(
            ch_hdr, text="3. Canali live con Drop", font=ctk.CTkFont("Segoe UI", 11, "bold"),
            text_color=THEME["text_main"], anchor="w",
        ).pack(side="left")
        ctk.CTkLabel(
            ch_hdr, text="Mina = background • ▶ = apri nel player", font=ctk.CTkFont("Segoe UI", 10),
            text_color=THEME["text_dim"], anchor="e",
        ).pack(side="right")
        ch_canvas = _CanvasListView(content_area, height=185, bg_color=THEME["bg_card"], border_width=1, corner_radius=10)
        ch_canvas.pack(fill="both", expand=True, pady=(0, 6))

        # 4) Log tecnico comprimibile (chiuso di default per mantenere la vista pulita)
        log_bar = ctk.CTkFrame(content_area, fg_color="transparent")
        log_bar.pack(fill="x", pady=(0, 2))
        console_txt = tk.Text(
            content_area, height=5, bd=0, highlightthickness=1, highlightbackground=_state.tk_color(THEME["border"]),
            bg=_state.tk_color(_state.core.C_BG_INPUT), fg=_state.tk_color(THEME["text_main"]),
            font=("Consolas", 9), wrap="word", state="disabled",
        )

        def _toggle_log():
            state_ui["show_log"] = not state_ui.get("show_log", False)
            if state_ui["show_log"]:
                log_toggle_btn.configure(text="📋 Nascondi log tecnico")
                console_txt.pack(fill="x", pady=(2, 0))
            else:
                log_toggle_btn.configure(text="📋 Mostra log tecnico")
                console_txt.pack_forget()

        log_toggle_btn = ctk.CTkButton(
            log_bar,
            text="📋 Nascondi log tecnico" if state_ui.get("show_log") else "📋 Mostra log tecnico",
            height=22,
            corner_radius=6,
            fg_color="transparent",
            hover_color=THEME["bg_card_hover"],
            text_color=THEME["text_dim"],
            font=ctk.CTkFont("Segoe UI", 10),
            anchor="w",
            command=_toggle_log,
        )
        log_toggle_btn.pack(side="left")
        if state_ui.get("show_log"):
            console_txt.pack(fill="x", pady=(2, 0))

        state_ui["refs"] = {
            "tab": "miner",
            "add_var": add_var,
            "add_menu": add_menu,
            "queue_canvas": queue_canvas,
            "p_game_lbl": p_game_lbl,
            "p_timer_lbl": p_timer_lbl,
            "p_drop_lbl": p_drop_lbl,
            "drop_bar": drop_bar,
            "p_pct_lbl": p_pct_lbl,
            "p_claim_btn": p_claim_btn,
            "ch_canvas": ch_canvas,
            "console_txt": console_txt,
        }
        state_ui["last_console_len"] = -1
        _refresh_miner_tab()

    def _refresh_miner_tab():
        refs = state_ui.get("refs") or {}
        try:
            if refs.get("tab") != "miner" or not refs["p_game_lbl"].winfo_exists():
                return
        except tk.TclError:
            return

        # Sync add-game menu & 1-Canvas current queue with (-) remove button
        try:
            avail = miner.get_available_games()
            if not avail:
                avail = ["Grand Theft Auto VI"]
            refs["add_menu"].configure(values=avail)
            if refs["add_var"].get() not in avail:
                refs["add_var"].set(avail[0])

            q_items = miner.get_queue_summary(limit=12)

            def _draw_queue(cv: tk.Canvas, view: _CanvasListView, w: int) -> int:
                if not q_items:
                    cv.create_text(
                        w / 2, 36,
                        text="Coda vuota. Usa '+' sopra per aggiungere un gioco con drop.",
                        fill=_state.tk_color(THEME["text_dim"]),
                        font=("Segoe UI", 10),
                    )
                    return 76
                y = 4
                row_h = 26
                c_card = _state.tk_color(THEME["bg_card"])
                c_act = _state.tk_color(("#EEF2FF", "#1E1B4B"))
                c_acc = _state.tk_color(_state.core.C_ACCENT)
                c_txt = _state.tk_color(THEME["text_main"])
                c_red = _state.tk_color(THEME["live_red"])
                for it in q_items:
                    is_a = bool(it["active"])
                    _canvas_round_rect(
                        cv, 4, y, w - 6, y + row_h, r=6,
                        fill=c_act if is_a else c_card,
                        outline=c_acc if is_a else "",
                        width=1 if is_a else 0,
                    )
                    tag = "▶ IN CORSO" if is_a else "⏳"
                    txt = f"#{it['pos']} {tag} {it['game']} — {it['campaign']} ({it['cur_min']}/{it['req_min']}m)"
                    max_c = max(24, int((w - 58) / 6.2))
                    if len(txt) > max_c:
                        txt = txt[:max_c - 1] + "…"
                    cv.create_text(
                        12, y + row_h / 2, anchor="w", text=txt,
                        fill=c_txt, font=("Segoe UI", 9, "bold" if is_a else "normal"),
                    )
                    rx1, ry1, rx2, ry2 = w - 34, y + 3, w - 10, y + row_h - 3
                    _canvas_round_rect(cv, rx1, ry1, rx2, ry2, r=5, fill=c_red, outline="")
                    cv.create_text((rx1 + rx2) / 2, (ry1 + ry2) / 2, text="−", fill="#FFFFFF", font=("Segoe UI", 11, "bold"))
                    view.add_hitbox(rx1, ry1, rx2, ry2, lambda gn=it["game"]: (miner.remove_from_queue(gn), _refresh_miner_tab()))
                    y += row_h + 4
                return y + 4

            refs["queue_canvas"].set_draw_fn(_draw_queue)
        except tk.TclError:
            return

        wch = miner.watching_channel
        camp = miner.get_active_campaign(wch) if wch else None
        drop = camp.first_drop if camp else miner._active_drop

        if drop is not None:
            dgame = miner._camp_display_game(drop.campaign)
            refs["p_game_lbl"].configure(text=f"🎮 {dgame} — {drop.campaign.name}")
            refs["p_drop_lbl"].configure(text=f"Ricompensa: {drop.rewards_text()}  ({drop.campaign.claimed_drops}/{drop.campaign.total_drops} campagna)")
            refs["drop_bar"].set(drop.progress)
            pct_i = int(round(drop.progress * 100))
            est = f" (+{drop.extra_current_minutes}m stimati)" if drop.extra_current_minutes > 0 else ""
            refs["p_pct_lbl"].configure(text=f"{drop.current_minutes} / {drop.required_minutes} min ({pct_i}%){est}")
            rem_td = timedelta(minutes=max(0, drop.remaining_minutes))
            sec_left = max(0, 60 - int(time.monotonic() - miner._last_progress_mono)) if miner._last_progress_mono else 0
            refs["p_timer_lbl"].configure(text=f"⏳ {_fmt_td(rem_td)} ({sec_left}s)")
            btn = refs["p_claim_btn"]
            if drop.can_claim and not drop.is_claimed:
                btn.configure(command=lambda d=drop: d.claim(open_browser_on_fail=True))
                if not btn.winfo_manager():
                    btn.pack(side="right")
            elif btn.winfo_manager():
                btn.pack_forget()
        else:
            refs["p_game_lbl"].configure(text="Progresso della Campagna")
            refs["p_drop_lbl"].configure(text="Nessun drop attivo rilevato su questo canale." if wch else "Nessun canale selezionato.")
            refs["drop_bar"].set(0.0)
            refs["p_pct_lbl"].configure(text="0 / 0 min (0%)")
            refs["p_timer_lbl"].configure(text="")
            if refs["p_claim_btn"].winfo_manager():
                refs["p_claim_btn"].pack_forget()

        # Single-Canvas Channels list
        with miner._lock:
            chs = list(miner.channels.values())[:25]

        def _draw_channels(cv: tk.Canvas, view: _CanvasListView, w: int) -> int:
            if not chs:
                cv.create_text(
                    w / 2, 55,
                    text="Nessun canale in elenco. Premi Ricarica o apri una live.",
                    fill=_state.tk_color(THEME["text_dim"]),
                    font=("Segoe UI", 10),
                )
                return 110
            y = 4
            row_h = 34
            c_row = _state.tk_color(_state.core.C_BG_INPUT)
            c_row_w = _state.tk_color(("#EEF2FF", "#1E1B4B"))
            c_acc = _state.tk_color(_state.core.C_ACCENT)
            c_grn = _state.tk_color(_state.core.C_GREEN)
            c_card = _state.tk_color(THEME["bg_card"])
            c_txt = _state.tk_color(THEME["text_main"])
            c_dim = _state.tk_color(THEME["text_dim"])

            for ch in chs:
                is_w = bool(wch and wch.id == ch.id)
                _canvas_round_rect(
                    cv, 4, y, w - 6, y + row_h, r=7,
                    fill=c_row_w if is_w else c_row,
                    outline=c_acc if is_w else "",
                    width=1 if is_w else 0,
                )
                st_ico = "🎯 " if is_w else ("✔ " if ch.online else "❌ ")
                v_str = f" • {ch.viewers:,}" if ch.viewers is not None else ""
                g_str = f" — {ch.game.name}" if ch.game else (" (Offline)" if not ch.online else "")
                label = f"{st_ico}{ch.name}{g_str}{v_str}"
                max_chars = max(24, int((w - 135) / 6.5))
                if len(label) > max_chars:
                    label = label[:max_chars - 1] + "…"
                cv.create_text(
                    12, y + row_h / 2, anchor="w", text=label,
                    fill=c_txt if ch.online else c_dim,
                    font=("Segoe UI", 10, "bold" if is_w else "normal"),
                )

                # Play button (▶)
                px1, py1, px2, py2 = w - 38, y + 6, w - 12, y + row_h - 6
                _canvas_round_rect(cv, px1, py1, px2, py2, r=5, fill=c_acc, outline="")
                cv.create_text((px1 + px2) / 2, (py1 + py2) / 2, text="▶", fill="#FFFFFF", font=("Segoe UI", 9, "bold"))
                view.add_hitbox(px1, py1, px2, py2, lambda lg=ch.login: self.start_live_stream(lg))

                # Mina button
                if ch.online:
                    mx1, my1, mx2, my2 = px1 - 52, y + 6, px1 - 6, y + row_h - 6
                    _canvas_round_rect(cv, mx1, my1, mx2, my2, r=5, fill=c_grn if is_w else c_card, outline="")
                    cv.create_text((mx1 + mx2) / 2, (my1 + my2) / 2, text="Mina", fill="#FFFFFF" if is_w else c_txt, font=("Segoe UI", 9, "bold"))
                    view.add_hitbox(mx1, my1, mx2, my2, lambda c_obj=ch: miner.pin_and_watch_channel(c_obj))

                y += row_h + 4
            return y + 4

        refs["ch_canvas"].set_draw_fn(_draw_channels)

        # Console update
        con = refs["console_txt"]
        lines = list(miner.console_lines)
        if len(lines) != state_ui["last_console_len"]:
            state_ui["last_console_len"] = len(lines)
            con.configure(state="normal")
            con.delete("1.0", "end")
            con.insert("end", "\n".join(lines[-80:]))
            con.see("end")
            con.configure(state="disabled")

    def _build_inventory_tab():
        for w in content_area.winfo_children():
            w.destroy()

        flt_row = ctk.CTkFrame(content_area, fg_color="transparent")
        flt_row.pack(fill="x", pady=(0, 6))

        f_not_linked = tk.BooleanVar(value=True)
        f_upcoming = tk.BooleanVar(value=True)
        f_expired = tk.BooleanVar(value=False)
        f_finished = tk.BooleanVar(value=False)
        q_var = tk.StringVar(value="")

        for lbl_t, var_b in (("Non collegate", f_not_linked), ("In arrivo", f_upcoming), ("Scadute", f_expired), ("Finiti", f_finished)):
            ctk.CTkCheckBox(
                flt_row, text=lbl_t, variable=var_b, checkbox_width=16, checkbox_height=16,
                font=ctk.CTkFont("Segoe UI", 10), text_color=THEME["text_main"],
                command=lambda: _render_inv_cards(),
            ).pack(side="left", padx=(0, 8))

        ctk.CTkButton(
            flt_row, text="🌐 Collegamenti", width=106, height=24, corner_radius=7,
            fg_color=_state.core.C_BG_INPUT, hover_color=THEME["bg_card_hover"], text_color=_state.core.C_CYAN,
            font=ctk.CTkFont("Segoe UI", 10, "bold"),
            command=lambda: _open_url_with_confirm(self, DROPS_CAMPAIGNS_URL),
        ).pack(side="right")

        q_entry = ctk.CTkEntry(content_area, textvariable=q_var, placeholder_text="🔍 Filtra gioco o campagna...", height=28, font=ctk.CTkFont("Segoe UI", 11))
        q_entry.pack(fill="x", pady=(0, 6))

        inv_canvas = _CanvasListView(content_area, bg_color=THEME["bg_shell"], border_width=0, corner_radius=0)
        inv_canvas.pack(fill="both", expand=True)

        def _render_inv_cards():
            try:
                if not inv_canvas.winfo_exists():
                    return
            except tk.TclError:
                return
            q = q_var.get().strip().lower()
            prio = list(miner.settings.get("priority") or [])
            excl = set(miner.settings.get("exclude") or [])
            with miner._lock:
                inv_snap = list(miner.inventory)

            filtered: list[DropsCampaign] = []
            for camp in inv_snap:
                if not f_not_linked.get() and not camp.linked and not camp.game.is_special():
                    continue
                if not f_upcoming.get() and camp.upcoming:
                    continue
                if not f_expired.get() and camp.expired:
                    continue
                if not f_finished.get() and camp.finished and not camp.expired:
                    continue
                dname = miner._camp_display_game(camp)
                if q and q not in dname.lower() and q not in camp.game.name.lower() and q not in camp.name.lower():
                    continue
                filtered.append(camp)

            def _add_prio(gn: str):
                lst = list(miner.settings.get("priority") or [])
                if gn not in lst:
                    lst.append(gn)
                    miner.settings["priority"] = lst
                    miner.save_settings()
                    miner.trigger_reload()
                _render_inv_cards()

            def _toggle_excl(gn: str):
                ex_l = list(miner.settings.get("exclude") or [])
                if gn in ex_l:
                    ex_l.remove(gn)
                else:
                    ex_l.append(gn)
                miner.settings["exclude"] = ex_l
                miner.save_settings()
                miner.trigger_reload()
                _render_inv_cards()

            def _draw_inv(cv: tk.Canvas, view: _CanvasListView, w: int) -> int:
                if not filtered:
                    cv.create_text(
                        w / 2, 50,
                        text="Nessuna campagna corrisponde ai filtri selezionati.",
                        fill=_state.tk_color(THEME["text_dim"]),
                        font=("Segoe UI", 10),
                    )
                    return 120

                c_card = _state.tk_color(THEME["bg_card"])
                c_inp = _state.tk_color(_state.core.C_BG_INPUT)
                c_acc = _state.tk_color(_state.core.C_ACCENT)
                c_bdr = _state.tk_color(THEME["border"])
                c_txt = _state.tk_color(THEME["text_main"])
                c_dim = _state.tk_color(THEME["text_dim"])
                c_grn = _state.tk_color(_state.core.C_GREEN)
                c_cyn = _state.tk_color(_state.core.C_CYAN)

                y = 4
                for camp in filtered:
                    dname = miner._camp_display_game(camp)
                    drop_count = len(camp.drops)
                    claim_extra = sum(24 for d in camp.drops if d.can_claim and not d.is_claimed)
                    card_h = 56 + drop_count * 44 + claim_extra

                    _canvas_round_rect(
                        cv, 2, y, w - 6, y + card_h, r=9,
                        fill=c_card,
                        outline=c_acc if camp.active else c_bdr,
                        width=1,
                    )
                    st_txt = "Attivo ✔" if camp.active else ("In arrivo ⏳" if camp.upcoming else "Scaduto ❌")
                    lk_txt = "Collegato ✔" if camp.linked else ("Evento Speciale" if camp.game.is_special() else "Non collegato")
                    title = f"🎮 {dname} — {camp.name}"
                    max_t = max(22, int((w - 220) / 6.8))
                    if len(title) > max_t:
                        title = title[:max_t - 1] + "…"
                    cv.create_text(14, y + 16, anchor="w", text=title, fill=c_txt, font=("Segoe UI", 10, "bold"))
                    cv.create_text(
                        w - 14, y + 16, anchor="e", text=f"{st_txt} • {lk_txt}",
                        fill=c_grn if camp.active else c_dim, font=("Segoe UI", 9, "bold"),
                    )

                    ch_acl = ", ".join(c.name for c in camp.allowed_channels[:3]) + (f" (+{len(camp.allowed_channels)-3})" if len(camp.allowed_channels) > 3 else "") if camp.allowed_channels else "Tutti i canali"
                    meta_txt = f"Fine: {camp.ends_at.astimezone().strftime('%d/%m %H:%M')} • Canali: {ch_acl}"
                    max_m = max(24, int((w - 200) / 5.8))
                    if len(meta_txt) > max_m:
                        meta_txt = meta_txt[:max_m - 1] + "…"
                    cv.create_text(14, y + 36, anchor="w", text=meta_txt, fill=c_dim, font=("Segoe UI", 9))

                    # Buttons: Escludi & +Priorità
                    ex_x1, ex_y1, ex_x2, ex_y2 = w - 82, y + 27, w - 14, y + 47
                    _canvas_round_rect(cv, ex_x1, ex_y1, ex_x2, ex_y2, r=5, fill=c_inp, outline="")
                    is_excl = (dname in excl or camp.game.name in excl)
                    cv.create_text((ex_x1 + ex_x2) / 2, (ex_y1 + ex_y2) / 2, text="✔ Escluso" if is_excl else "🚫 Escludi", fill=c_dim, font=("Segoe UI", 8, "bold"))
                    view.add_hitbox(ex_x1, ex_y1, ex_x2, ex_y2, lambda gn=dname: _toggle_excl(gn))

                    pr_x1, pr_y1, pr_x2, pr_y2 = ex_x1 - 80, y + 27, ex_x1 - 6, y + 47
                    _canvas_round_rect(cv, pr_x1, pr_y1, pr_x2, pr_y2, r=5, fill=c_inp, outline="")
                    is_prio = (dname in prio or camp.game.name in prio)
                    cv.create_text((pr_x1 + pr_x2) / 2, (pr_y1 + pr_y2) / 2, text="★ Priorità" if is_prio else "⭐ +Priorità", fill=_state.tk_color(("#B45309", "#FBBF24")), font=("Segoe UI", 8, "bold"))
                    view.add_hitbox(pr_x1, pr_y1, pr_x2, pr_y2, lambda gn=dname: _add_prio(gn))

                    dy = y + 52
                    for d in camp.drops:
                        dh = 62 if (d.can_claim and not d.is_claimed) else 38
                        _canvas_round_rect(cv, 12, dy, w - 14, dy + dh, r=7, fill=c_inp, outline="")
                        r_txt = d.rewards_text()
                        max_r = max(20, int((w - 180) / 6.2))
                        if len(r_txt) > max_r:
                            r_txt = r_txt[:max_r - 1] + "…"
                        cv.create_text(22, dy + 12, anchor="w", text=r_txt, fill=c_txt, font=("Segoe UI", 9, "bold"))
                        st_d = "✔ Riscattato" if d.is_claimed else f"{d.current_minutes}/{d.required_minutes}m ({int(round(d.progress * 100))}%)"
                        cv.create_text(w - 24, dy + 12, anchor="e", text=st_d, fill=c_grn if d.is_claimed else c_cyn, font=("Consolas", 9))

                        # Progress bar
                        bx1, by1, bx2, by2 = 22, dy + 24, w - 24, dy + 30
                        _canvas_round_rect(cv, bx1, by1, bx2, by2, r=3, fill=c_card, outline="")
                        frac = 1.0 if d.is_claimed else max(0.0, min(1.0, d.progress))
                        if frac > 0.01:
                            fw = max(6, (bx2 - bx1) * frac)
                            _canvas_round_rect(cv, bx1, by1, bx1 + fw, by2, r=3, fill=c_grn if d.is_claimed else c_acc, outline="")

                        if d.can_claim and not d.is_claimed:
                            cx1, cy1, cx2, cy2 = 22, dy + 35, w - 24, dy + 56
                            _canvas_round_rect(cv, cx1, cy1, cx2, cy2, r=5, fill=c_grn, outline="")
                            cv.create_text((cx1 + cx2) / 2, (cy1 + cy2) / 2, text="🎁 Riscatta Ora", fill="#FFFFFF", font=("Segoe UI", 9, "bold"))
                            view.add_hitbox(cx1, cy1, cx2, cy2, lambda dd=d: (dd.claim(open_browser_on_fail=True), _render_inv_cards()))

                        dy += dh + 6

                    y += card_h + 8
                return y + 6

            inv_canvas.set_draw_fn(_draw_inv)

        q_var.trace_add("write", lambda *_: _render_inv_cards())
        state_ui["refs"] = {"tab": "inventory", "refresh_fn": _render_inv_cards}
        _render_inv_cards()

    def _build_settings_tab():
        for w in content_area.winfo_children():
            w.destroy()

        s_scroll = ctk.CTkScrollableFrame(content_area, fg_color="transparent")
        s_scroll.pack(fill="both", expand=True)
        st = miner.settings

        # General TDM switches (etichette chiare senza gergo tecnico)
        gen_card = ctk.CTkFrame(s_scroll, fg_color=THEME["bg_card"], corner_radius=10, border_width=1, border_color=THEME["border"])
        gen_card.pack(fill="x", pady=(0, 8))
        ctk.CTkLabel(gen_card, text="Impostazioni Farm Automatico", font=ctk.CTkFont("Segoe UI", 12, "bold"), text_color=THEME["text_main"], anchor="w").pack(fill="x", padx=10, pady=(8, 4))

        def _mk_switch(label_t, key_name, default_val, hint_t=""):
            v = tk.BooleanVar(value=bool(st.get(key_name, default_val)))
            def _on():
                st[key_name] = bool(v.get())
                miner.save_settings()
                miner._watch_wake.set()
                _update_top_bars()
            ctk.CTkSwitch(gen_card, text=label_t, variable=v, command=_on, font=ctk.CTkFont("Segoe UI", 11, "bold" if hint_t else "normal"), text_color=THEME["text_main"], progress_color=_state.core.C_ACCENT).pack(anchor="w", padx=10, pady=(4, 0 if hint_t else 3))
            if hint_t:
                ctk.CTkLabel(gen_card, text=hint_t, font=ctk.CTkFont("Segoe UI", 9), text_color=THEME["text_dim"], anchor="w", justify="left", wraplength=540).pack(fill="x", padx=(58, 10), pady=(0, 4))

        _mk_switch(
            "Farm automatico dei Drop in background", "auto_mine_enabled", True,
            "Mina i minuti per i Drop senza dover tenere aperta la live nel player.",
        )
        _mk_switch(
            "Dai precedenza alla live che sto guardando", "prefer_watched_channel", True,
            "Se OFF, puoi guardare qualsiasi altra live mentre Twixy mina i tuoi giochi in coda.",
        )
        _mk_switch(
            "Apri anche nel player la live che sto minando", "sync_player_on_snipe", False,
            "Lascia OFF se vuoi minare in background mentre guardi un altro streamer.",
        )
        _mk_switch("Includi Eventi Speciali / campagne non collegate", "mine_unlinked", True)
        _mk_switch("Includi Badge ed Emote tra i Drop", "enable_badges_emotes", True)
        _mk_switch("Controllo rigoroso dei canali abilitati ai Drop", "available_drops_check", False)

        # Priority mode + Connection quality
        row_pm = ctk.CTkFrame(gen_card, fg_color="transparent")
        row_pm.pack(fill="x", padx=10, pady=(6, 4))
        ctk.CTkLabel(row_pm, text="Modalità Priorità:", font=ctk.CTkFont("Segoe UI", 11, "bold"), text_color=THEME["text_main"]).pack(side="left")
        pm_var = tk.StringVar(value=PRIORITY_MODE_LABELS[miner.get_priority_mode()])
        def _on_pm(choice):
            pm = LABEL_TO_PRIORITY_MODE.get(choice, PriorityMode.ENDING_SOONEST)
            st["priority_mode"] = pm.name
            miner.save_settings()
        ctk.CTkOptionMenu(row_pm, values=list(PRIORITY_MODE_LABELS.values()), variable=pm_var, command=_on_pm, width=190, height=26, fg_color=_state.core.C_BG_INPUT, button_color=_state.core.C_ACCENT).pack(side="right")

        row_cq = ctk.CTkFrame(gen_card, fg_color="transparent")
        row_cq.pack(fill="x", padx=10, pady=(2, 8))
        ctk.CTkLabel(row_cq, text="Qualità Connessione (timeout 1..6):", font=ctk.CTkFont("Segoe UI", 11), text_color=THEME["text_main"]).pack(side="left")
        cq_var = tk.StringVar(value=str(st.get("connection_quality", 1)))
        def _on_cq(choice):
            st["connection_quality"] = int(choice)
            miner.save_settings()
        ctk.CTkOptionMenu(row_cq, values=["1", "2", "3", "4", "5", "6"], variable=cq_var, command=_on_cq, width=80, height=26, fg_color=_state.core.C_BG_INPUT, button_color=_state.core.C_ACCENT).pack(side="right")

        # Priority & Exclude lists manager
        game_choices = sorted({c.game.name for c in miner.inventory if c.game and c.game.name}) or ["Grand Theft Auto VI"]

        def _build_list_editor(title_txt, list_key, allow_reorder: bool):
            box = ctk.CTkFrame(s_scroll, fg_color=THEME["bg_card"], corner_radius=10, border_width=1, border_color=THEME["border"])
            box.pack(fill="x", pady=(0, 8))
            ctk.CTkLabel(box, text=title_txt, font=ctk.CTkFont("Segoe UI", 12, "bold"), text_color=THEME["text_main"], anchor="w").pack(fill="x", padx=10, pady=(8, 4))

            add_r = ctk.CTkFrame(box, fg_color="transparent")
            add_r.pack(fill="x", padx=10, pady=(0, 4))
            g_var = tk.StringVar(value=game_choices[0] if game_choices else "")
            combo = ctk.CTkComboBox(add_r, values=game_choices, variable=g_var, height=28, fg_color=_state.core.C_BG_INPUT, button_color=_state.core.C_ACCENT)
            combo.pack(side="left", fill="x", expand=True, padx=(0, 6))

            items_fr = ctk.CTkFrame(box, fg_color="transparent")
            items_fr.pack(fill="x", padx=10, pady=(0, 8))

            def _redraw_items():
                for cw in items_fr.winfo_children():
                    cw.destroy()
                cur_list = list(st.get(list_key) or [])
                if not cur_list:
                    ctk.CTkLabel(items_fr, text="(Lista vuota)", font=ctk.CTkFont("Segoe UI", 10), text_color=THEME["text_dim"]).pack(anchor="w")
                    return
                for idx, gname in enumerate(cur_list):
                    ir = ctk.CTkFrame(items_fr, fg_color=_state.core.C_BG_INPUT, corner_radius=7)
                    ir.pack(fill="x", pady=2)
                    ctk.CTkLabel(ir, text=f"{idx+1}. {gname}", font=ctk.CTkFont("Segoe UI", 11), text_color=THEME["text_main"], anchor="w").pack(side="left", fill="x", expand=True, padx=8, pady=3)
                    def _del(i=idx):
                        lst = list(st.get(list_key) or [])
                        if 0 <= i < len(lst):
                            lst.pop(i)
                            st[list_key] = lst
                            miner.save_settings()
                        _redraw_items()
                    ctk.CTkButton(ir, text="✕", width=24, height=20, corner_radius=5, fg_color="transparent", hover_color=("#FECACA", "#591D2D"), text_color=THEME["text_dim"], command=_del).pack(side="right", padx=3)
                    if allow_reorder:
                        def _mv(i=idx, d=1):
                            lst = list(st.get(list_key) or [])
                            ni = i + d
                            if 0 <= i < len(lst) and 0 <= ni < len(lst):
                                lst[i], lst[ni] = lst[ni], lst[i]
                                st[list_key] = lst
                                miner.save_settings()
                            _redraw_items()
                        ctk.CTkButton(ir, text="▼", width=24, height=20, corner_radius=5, fg_color="transparent", hover_color=THEME["bg_card_hover"], text_color=THEME["text_main"], command=lambda i=idx: _mv(i, 1)).pack(side="right", padx=1)
                        ctk.CTkButton(ir, text="▲", width=24, height=20, corner_radius=5, fg_color="transparent", hover_color=THEME["bg_card_hover"], text_color=THEME["text_main"], command=lambda i=idx: _mv(i, -1)).pack(side="right", padx=1)

            def _add_item():
                val = g_var.get().strip()
                if not val:
                    return
                lst = list(st.get(list_key) or [])
                if val not in lst:
                    lst.append(val)
                    st[list_key] = lst
                    miner.save_settings()
                _redraw_items()

            ctk.CTkButton(add_r, text="+ Aggiungi", width=86, height=28, corner_radius=7, fg_color=_state.core.C_ACCENT, hover_color=_state.core.C_ACCENT_HOVER, text_color="#FFF", font=ctk.CTkFont("Segoe UI", 11, "bold"), command=_add_item).pack(side="right")
            _redraw_items()

        _build_list_editor("⭐ Lista Priorità Giochi (ordine dall'alto)", "priority", allow_reorder=True)
        _build_list_editor("🚫 Lista Giochi Esclusi", "exclude", allow_reorder=False)

        ctk.CTkButton(
            s_scroll, text="💾 Applica & Ricarica Miner", height=32, corner_radius=8,
            fg_color=_state.core.C_GREEN, hover_color="#059669", text_color="#FFFFFF",
            font=ctk.CTkFont("Segoe UI", 12, "bold"),
            command=lambda: (miner.save_settings(), miner.trigger_reload()),
        ).pack(fill="x", pady=(2, 8))

        state_ui["refs"] = {"tab": "settings"}

    def _build_help_tab():
        for w in content_area.winfo_children():
            w.destroy()
        h_scroll = ctk.CTkScrollableFrame(content_area, fg_color=THEME["bg_card"], corner_radius=10, border_width=1, border_color=THEME["border"])
        h_scroll.pack(fill="both", expand=True)

        l_row = ctk.CTkFrame(h_scroll, fg_color="transparent")
        l_row.pack(fill="x", padx=10, pady=(10, 6))
        ctk.CTkButton(l_row, text="🌐 Apri Inventario Twitch", height=30, corner_radius=8, fg_color=_state.core.C_ACCENT, hover_color=_state.core.C_ACCENT_HOVER, command=lambda: _open_url_with_confirm(self, DROPS_INVENTORY_URL)).pack(side="left", fill="x", expand=True, padx=(0, 4))
        ctk.CTkButton(l_row, text="🔗 Gestisci Collegamenti Campagne", height=30, corner_radius=8, fg_color=_state.core.C_BG_INPUT, hover_color=THEME["bg_card_hover"], text_color=THEME["text_main"], command=lambda: _open_url_with_confirm(self, DROPS_CAMPAIGNS_URL)).pack(side="right", fill="x", expand=True, padx=(4, 0))

        guide_txt = (
            "COME FUNZIONA IN 3 PASSI\n"
            "1. Attiva lo switch 'Attivo' in alto (e assicurati di essere loggato su Twixy).\n"
            "2. Nella scheda Miner scegli i giochi con Drop dal menu a tendina e premi '+ Aggiungi'.\n"
            "3. Twixy sceglie automaticamente un canale live con Drop attivi e accumula i minuti in background.\n\n"
            "POSSO MINARE UNA LIVE MENTRE NE GUARDO UN'ALTRA?\n"
            "• SÌ! Il miner lavora in background senza aprire il video nel player.\n"
            "• Tieni OFF 'Apri anche nel player la live che sto minando' nelle Impostazioni.\n"
            "• Se vuoi che il miner resti fisso sui giochi in coda anche mentre guardi un altro streamer, "
            "tieni OFF 'Dai precedenza alla live che sto guardando'.\n"
            "• Nota Twitch: Twitch permette di progredire su 1 sola campagna Drop alla volta; se la live che "
            "guardi nel player NON ha Drop attivi, puoi guardarla tranquillamente mentre i Drop avanzano in background.\n\n"
            "RISCATTO DEI DROP\n"
            "• Quando una barra arriva al 100%, premi 'Riscatta Drop' (o apri l'Inventario Twitch dal tasto sopra)."
        )
        ctk.CTkLabel(h_scroll, text=guide_txt, font=ctk.CTkFont("Segoe UI", 11), text_color=THEME["text_main"], justify="left", anchor="w", wraplength=580).pack(fill="x", padx=12, pady=(4, 12))
        state_ui["refs"] = {"tab": "help"}

    def _switch_subtab(choice):
        self._tdm_ui_tab = choice
        if choice == "⛏️ Miner":
            _build_miner_tab()
        elif choice == "🎒 Inventario":
            _build_inventory_tab()
        elif choice == "⚙️ Impostazioni":
            _build_settings_tab()
        else:
            _build_help_tab()

    seg.configure(command=_switch_subtab)
    _switch_subtab(tab_var.get())
    _update_top_bars()

    def _on_miner_push():
        try:
            _update_top_bars()
            _refresh_miner_tab()
        except tk.TclError:
            pass

    miner.register_ui_listener(_on_miner_push)

    def _tick_1s():
        try:
            cur_seq = getattr(self, "_inapp_tab_seq", 0)
            if not root_body.winfo_exists() or not getattr(self, "_inapp_menu_open", False) or (seq is not None and cur_seq != seq):
                return
            _update_top_bars()
            refs = state_ui.get("refs") or {}
            if refs.get("tab") == "miner" and refs.get("p_timer_lbl") and refs["p_timer_lbl"].winfo_exists():
                wch = miner.watching_channel
                camp = miner.get_active_campaign(wch) if wch else None
                drop = camp.first_drop if camp else miner._active_drop
                if drop is not None and miner._last_progress_mono:
                    rem_td = timedelta(minutes=max(0, drop.remaining_minutes))
                    sec_left = max(0, 60 - int(time.monotonic() - miner._last_progress_mono))
                    refs["p_timer_lbl"].configure(text=f"⏳ {_fmt_td(rem_td)} ({sec_left}s)")
            state_ui["tick_job"] = self.after(1000, _tick_1s)
        except tk.TclError:
            pass

    state_ui["tick_job"] = self.after(1000, _tick_1s)
