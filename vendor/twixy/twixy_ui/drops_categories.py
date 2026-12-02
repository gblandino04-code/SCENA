"""Twitch Drops watch-time/eligibility/inventory fixes and unrestricted Category search."""

import base64
import gzip
import json
import threading
import time
import uuid

import customtkinter as ctk

from . import _state
from .anim import frozen_redraw
from .theme import THEME

_GQL_CLIENT_ID = "kimne78kx3ncx6brgo4mv6wki5h1ko"
_AVAILABLE_DROPS_SHA256 = "9a62a09bce5b53e26e64a671e530bc599cb6aab1e5ba3cbd5d85966d3940716f"

_SPADE_SEND_EVENTS_MUTATION = """
mutation SendEvents($input: SendSpadeEventsInput!) {
  sendSpadeEvents(input: $input) {
    statusCode
  }
}
"""

_CHANNEL_GAME_ID_QUERY = """
query ($login: String!) {
  channel: user(login: $login) {
    id
    stream {
      id
      game {
        id
        name
        displayName
      }
    }
  }
}
"""

_SEARCH_GAMES_FOR_QUERY = """
query ($q: String!) {
  searchFor(userQuery: $q, platform: "web") {
    games {
      items {
        id
        name
        displayName
        viewersCount
        boxArtURL(width: 160, height: 214)
      }
    }
  }
}
"""

_SEARCH_CATEGORIES_QUERY = """
query ($q: String!, $first: Int!) {
  searchCategories(query: $q, first: $first) {
    edges {
      node {
        id
        name
        displayName
        viewersCount
        boxArtURL(width: 160, height: 214)
      }
    }
  }
}
"""

_CATEGORY_STREAMS_PAGED_QUERY = """
query CategoryStreamsPaged($name: String!, $first: Int!, $after: Cursor) {
  game(name: $name) {
    id
    name
    displayName
    streams(first: $first, after: $after) {
      pageInfo {
        hasNextPage
      }
      edges {
        cursor
        node {
          id
          title
          viewersCount
          createdAt
          game {
            name
          }
          freeformTags {
            name
          }
          broadcaster {
            id
            login
            displayName
            profileImageURL(width: 70)
            videos(first: 1, type: ARCHIVE) {
              edges {
                node {
                  id
                  game {
                    name
                  }
                }
              }
            }
          }
        }
      }
    }
  }
}
"""

_spade_session_lock = threading.Lock()


# ---------------------------------------------------------------------------
# Twitch Drops Watch-Time, Eligibility & Inventory Fixes
# ---------------------------------------------------------------------------

def _ensure_spade_identity(engine):
    """Resolve and cache Twitch currentUser numeric id + login when missing."""
    uid = str(getattr(engine, "user_id", "") or "").strip()
    ulogin = str(getattr(engine, "_user_login", "") or "").strip()
    token = str(getattr(engine, "oauth_token", "") or "").strip()
    if not token:
        return uid, ulogin
    if uid.isdigit() and ulogin:
        return uid, ulogin
    if getattr(engine, "_spade_id_resolved", False):
        return uid, ulogin
    engine._spade_id_resolved = True
    try:
        cid = str(getattr(engine, "auth_client_id", "") or _GQL_CLIENT_ID).strip()
        res = engine.gql_post(
            {"query": "query { currentUser { id login } }"},
            use_auth=True,
            custom_client_id=cid,
        )
        cu = ((res or {}).get("data") or {}).get("currentUser") or {}
        if cu.get("id"):
            uid = str(cu["id"]).strip()
            engine.user_id = uid
        if cu.get("login"):
            ulogin = str(cu["login"]).strip().lower()
            engine._user_login = ulogin
    except Exception:
        pass
    return uid, ulogin


def _resolve_channel_game_info(engine, channel_login, broadcast_id=""):
    """Fetch and cache channel_id, broadcast_id, game_id and game_name."""
    login_low = str(channel_login or "").strip().lower()
    b_id = str(broadcast_id or "").strip()
    if not login_low:
        return {}
    cache = getattr(engine, "_game_id_cache", None)
    if not isinstance(cache, dict):
        cache = {}
        engine._game_id_cache = cache
    key = (login_low, b_id)
    cached = cache.get(key)
    if cached and cached.get("game_id") is not None:
        return cached
    try:
        res = engine.gql_post(
            {"query": _CHANNEL_GAME_ID_QUERY, "variables": {"login": login_low}},
            use_auth=False,
            custom_client_id=_GQL_CLIENT_ID,
        )
        ch = ((res or {}).get("data") or {}).get("channel") or {}
        st = ch.get("stream") or {}
        gm = st.get("game") or {}
        info = {
            "channel_id": str(ch.get("id") or ""),
            "broadcast_id": str(st.get("id") or b_id),
            "game_id": str(gm.get("id") or ""),
            "game_name": str(gm.get("displayName") or gm.get("name") or ""),
        }
        if info["game_id"] or info["channel_id"]:
            cache[(login_low, info["broadcast_id"])] = info
            cache[(login_low, b_id)] = info
        return info
    except Exception:
        return {}


def _get_or_advance_play_session(engine, channel_login, broadcast_id):
    """Return per-(channel, broadcast) play_session_id, seconds_offset, minutes_logged, and video-play flag."""
    now = time.time()
    key = (str(channel_login or "").strip().lower(), str(broadcast_id or "").strip())
    with _spade_session_lock:
        sessions = getattr(engine, "_spade_sessions", None)
        if not isinstance(sessions, dict):
            sessions = {}
            engine._spade_sessions = sessions
        sess = sessions.get(key)
        if not isinstance(sess, dict):
            sess = {
                "play_session_id": uuid.uuid4().hex,
                "start_ts": now,
                "minutes_logged": 0,
                "video_play_sent": False,
            }
            sessions[key] = sess
        send_video_play = not bool(sess.get("video_play_sent"))
        sess["video_play_sent"] = True
        sess["minutes_logged"] = int(sess.get("minutes_logged", 0)) + 1
        secs = max(1, int(now - float(sess.get("start_ts", now))))
        return (
            sess["play_session_id"],
            sess["minutes_logged"],
            secs,
            now,
            send_video_play,
        )


def _post_spade_events(engine, events):
    """Send Spade telemetry events via Twitch Web GQL sendSpadeEvents (GZIP_B64), falling back to beacon/spade HTTP."""
    if not events:
        return False
    raw_bytes = json.dumps(events, separators=(",", ":")).encode("utf-8")

    gql_ok = False
    # 1. Primary Twitch Web GQL sendSpadeEvents (encoding: GZIP_B64, repository: twilight)
    try:
        gql_cid = str(getattr(engine, "auth_client_id", "") or _GQL_CLIENT_ID).strip()
        gz_bytes = gzip.compress(raw_bytes, compresslevel=1)
        b64_gz = base64.b64encode(gz_bytes).decode("ascii")
        gql_payload = {
            "operationName": "SendEvents",
            "query": _SPADE_SEND_EVENTS_MUTATION,
            "variables": {
                "input": {
                    "data": b64_gz,
                    "repository": "twilight",
                    "encoding": "GZIP_B64",
                }
            },
        }
        res = engine.gql_post(
            gql_payload,
            use_auth=bool(getattr(engine, "oauth_token", "")),
            custom_client_id=gql_cid,
        )
        sc = (((res or {}).get("data") or {}).get("sendSpadeEvents") or {}).get("statusCode")
        if sc in (200, 204):
            gql_ok = True
    except Exception:
        pass

    # 2. HTTP delivery (beacon.twitch.tv/track -> fallback spade.twitch.tv/track)
    beacon_ok = False
    b64_plain = base64.b64encode(raw_bytes).decode("ascii")
    headers = {"User-Agent": getattr(engine, "USER_AGENT", "Mozilla/5.0")}
    token = str(getattr(engine, "oauth_token", "") or "").strip()
    if token:
        headers["Authorization"] = f"OAuth {token}"

    try:
        r = engine.session.post("https://beacon.twitch.tv/track", data={"data": b64_plain}, headers=headers, timeout=6)
        if r is not None and r.status_code in (200, 204):
            beacon_ok = True
    except Exception:
        pass

    if not beacon_ok:
        endpoints = []
        cached_spade = getattr(engine, "_spade_url_cache", "")
        if cached_spade and cached_spade != "https://beacon.twitch.tv/track":
            endpoints.append(cached_spade)
        if "https://spade.twitch.tv/track" not in endpoints:
            endpoints.append("https://spade.twitch.tv/track")
        for url in endpoints:
            try:
                r = engine.session.post(url, data={"data": b64_plain}, headers=headers, timeout=6)
                if r is not None and r.status_code in (200, 204):
                    beacon_ok = True
                    break
            except Exception:
                continue

    return bool(gql_ok or beacon_ok)


def _drops_send_minute_watched_heartbeat(self, channel_login, channel_id, broadcast_id, game_name="", game_id=""):
    """Send rich Twitch Web GQL + Beacon Spade heartbeat (`video-play` + `minute-watched`) for Drops progress."""
    try:
        login_low = str(channel_login or "").strip().lower()
        if not login_low:
            return False

        uid, ulogin = _ensure_spade_identity(self)
        g_info = _resolve_channel_game_info(self, login_low, broadcast_id=broadcast_id)
        eff_ch_id = str(channel_id or g_info.get("channel_id") or "").strip()
        eff_b_id = str(broadcast_id or g_info.get("broadcast_id") or "").strip()
        eff_game = str(game_name or g_info.get("game_name") or "").strip()
        eff_game_id = str(game_id or g_info.get("game_id") or "").strip()
        device_id = str(getattr(self, "device_id", "") or uuid.uuid4().hex).strip()
        uid_int = int(uid) if str(uid).isdigit() else None

        play_sid, min_logged, sec_offset, now_ts, need_vplay = _get_or_advance_play_session(
            self, login_low, eff_b_id
        )

        base_props = {
            "channel": login_low,
            "channel_id": eff_ch_id,
            "broadcast_id": eff_b_id,
            "game": eff_game,
            "game_id": eff_game_id,
            "player": "site",
            "platform": "web",
            "backend": "mediaplayer",
            "hidden": False,
            "muted": False,
            "volume": 1.0,
            "is_ad_playing": False,
            "chat_visible": True,
            "app_fullscreen": False,
            "is_live": True,
            "live": True,
            "logged_in": bool(uid_int),
            "login": ulogin,
            "device_id": device_id,
            "distinct_id": ulogin or device_id,
            "location": "channel",
            "content_mode": "live",
            "play_session_id": play_sid,
            "seconds_offset": sec_offset,
            "client_time": round(now_ts, 3),
            "batch_time": int(now_ts),
        }
        if uid_int is not None:
            base_props["user_id"] = uid_int

        events = []
        if need_vplay:
            vplay_props = dict(base_props)
            vplay_props["quality"] = "chunked"
            events.append({"event": "video-play", "properties": vplay_props})

        mw_props = dict(base_props)
        mw_props["minutes_logged"] = min_logged
        events.append({"event": "minute-watched", "properties": mw_props})

        # Also invoke TDM's 20s HLS HEAD watch mechanism when a matching TDM channel is active
        try:
            app_ref = getattr(self, "_active_app_ref", None)
            miner = getattr(app_ref, "tdm_miner", None) if app_ref is not None else None
            wch = getattr(miner, "watching_channel", None) if miner is not None else None
            if wch is not None and wch.login == login_low:
                wch.send_watch()
        except Exception:
            pass

        return _post_spade_events(self, events)
    except Exception:
        return False


def _is_special_event_game(name):
    low = str(name or "").strip().lower()
    return low in ("special events", "twitch / evento", "")


def _campaign_has_watch_drops(camp):
    """Return True if campaign has at least one time-based watch drop (required_min > 0)."""
    for dp in camp.get("drops_preview") or []:
        try:
            if int(dp.get("required_min") or 0) > 0:
                return True
        except Exception:
            pass
    return False


def _fetch_channel_available_drops_fallback(engine, channel_id, current_game_name=""):
    """Query Twitch DropsHighlightService_AvailableDrops as fallback when viewerDropCampaigns missed Special Events."""
    if not channel_id or not getattr(engine, "oauth_token", ""):
        return []
    try:
        payload = {
            "operationName": "DropsHighlightService_AvailableDrops",
            "variables": {"channelID": str(channel_id)},
            "extensions": {
                "persistedQuery": {
                    "version": 1,
                    "sha256Hash": _AVAILABLE_DROPS_SHA256,
                }
            },
        }
        res = engine.gql_post(payload, use_auth=True, custom_client_id=_GQL_CLIENT_ID)
        raw_list = (
            ((res or {}).get("data") or {}).get("channel") or {}
        ).get("viewerDropCampaigns") or []
        out = []
        for dc in raw_list:
            if not isinstance(dc, dict):
                continue
            status = str(dc.get("status") or "").upper()
            if status not in ("ACTIVE", ""):
                continue
            dg = (dc.get("game") or {})
            dg_name = str(dg.get("displayName") or dg.get("name") or "").strip()
            preview = []
            for tb in dc.get("timeBasedDrops") or []:
                if not isinstance(tb, dict):
                    continue
                req_m = int(tb.get("requiredMinutesWatched") or 0)
                names = []
                for be in tb.get("benefitEdges") or []:
                    bn = ((be or {}).get("benefit") or {}).get("name")
                    if bn:
                        names.append(str(bn))
                preview.append({
                    "id": str(tb.get("id") or ""),
                    "name": ", ".join(names) if names else str(tb.get("name") or "Ricompensa Drop"),
                    "required_min": req_m,
                })
            end_raw = str(dc.get("endAt") or "")
            out.append({
                "id": str(dc.get("id") or ""),
                "name": str(dc.get("name") or "Drop Attivo"),
                "status": "ACTIVE",
                "end_at": end_raw[:10] if len(end_raw) >= 10 else "",
                "game_name": dg_name or str(current_game_name or ""),
                "drops_preview": preview,
                "details_url": str(dc.get("detailsURL") or "https://www.twitch.tv/drops/campaigns"),
            })
        return out
    except Exception:
        return []


def _drops_fetch_channel_live_context(self, channel_login):
    """Preserve original live context and fix game_id + Special Events drop eligibility."""
    ctx = _state.orig._orig_fetch_channel_live_context(self, channel_login)
    if not isinstance(ctx, dict):
        return ctx
    try:
        login_low = str(channel_login or "").strip().lower()
        ch_id = str(ctx.get("channel_id") or "").strip()
        b_id = str(ctx.get("broadcast_id") or "").strip()
        g_name = str(ctx.get("game_name") or "").strip()

        g_info = _resolve_channel_game_info(self, login_low, broadcast_id=b_id)
        if g_info.get("game_id"):
            ctx["game_id"] = g_info["game_id"]
        if not ch_id and g_info.get("channel_id"):
            ch_id = g_info["channel_id"]
            ctx["channel_id"] = ch_id
        if not b_id and g_info.get("broadcast_id"):
            b_id = g_info["broadcast_id"]
            ctx["broadcast_id"] = b_id

        camps = list(ctx.get("channel_drop_campaigns") or [])
        if not camps and ch_id:
            camps = _fetch_channel_available_drops_fallback(self, ch_id, current_game_name=g_name)
            if camps:
                ctx["channel_drop_campaigns"] = camps

        if camps:
            g_low = g_name.lower()
            elig = bool(ctx.get("drops_eligible"))
            for c in camps:
                c_stat = str(c.get("status") or "").upper()
                if c_stat not in ("ACTIVE", ""):
                    continue
                c_game = str(c.get("game_name") or "").strip()
                c_low = c_game.lower()
                if (g_low and c_low == g_low) or _is_special_event_game(c_game) or _campaign_has_watch_drops(c):
                    elig = True
                    break
            ctx["drops_eligible"] = elig

        self._last_channel_drop_ctx = {
            "channel": login_low,
            "channel_id": ch_id,
            "broadcast_id": b_id,
            "game_name": g_name,
            "game_id": str(ctx.get("game_id") or ""),
            "campaigns": camps,
            "drops_eligible": bool(ctx.get("drops_eligible")),
        }
    except Exception:
        pass
    return ctx


def _drops_fetch_inventory_and_campaigns(self, current_game_name=""):
    """Fetch user's Twitch Drops inventory `(drops_list, auto_claimable_ids)` and merge active Special Event / unstarted channel watch drops."""
    orig_ret = _state.orig._orig_fetch_drops_inventory(self, current_game_name=current_game_name)
    if isinstance(orig_ret, tuple) and len(orig_ret) == 2:
        res = list(orig_ret[0] or [])
        auto_claimable_ids = list(orig_ret[1] or [])
    else:
        res = list(orig_ret or [])
        auto_claimable_ids = []
    try:
        # Retry with standard Twilight GQL client_id if auth inventory returned empty
        if not res and getattr(self, "oauth_token", ""):
            q = {
                "query": """
                query {
                  currentUser {
                    inventory {
                      dropCampaignsInProgress {
                        id
                        name
                        game { displayName }
                        timeBasedDrops {
                          id
                          name
                          requiredMinutesWatched
                          benefitEdges { benefit { name } }
                          self {
                            currentMinutesWatched
                            isClaimed
                            dropInstanceID
                          }
                        }
                      }
                    }
                  }
                }
                """
            }
            data = self.gql_post(q, use_auth=True, custom_client_id=_GQL_CLIENT_ID)
            inv = (((data or {}).get("data") or {}).get("currentUser") or {}).get("inventory") or {}
            cur_g_low = str(current_game_name or "").strip().lower()
            for camp in inv.get("dropCampaignsInProgress") or []:
                if not isinstance(camp, dict):
                    continue
                g_name = str(((camp.get("game") or {}).get("displayName")) or "Gioco")
                c_name = str(camp.get("name") or "Campagna Drop")
                for d in camp.get("timeBasedDrops") or []:
                    if not isinstance(d, dict):
                        continue
                    req_m = int(d.get("requiredMinutesWatched") or 0)
                    ds = d.get("self") or {}
                    cur_m = int(ds.get("currentMinutesWatched") or 0)
                    bens = [((b or {}).get("benefit") or {}).get("name") for b in (d.get("benefitEdges") or [])]
                    bens = [str(x) for x in bens if x]
                    res.append({
                        "id": str(d.get("id") or ""),
                        "campaign_id": str(camp.get("id") or ""),
                        "game_name": g_name,
                        "campaign_name": c_name,
                        "reward_name": ", ".join(bens) if bens else str(d.get("name") or "Drop"),
                        "required_min": req_m,
                        "current_min": cur_m,
                        "claimed": bool(ds.get("isClaimed")),
                        "drop_instance_id": str(ds.get("dropInstanceID") or ""),
                        "is_current_game": bool(cur_g_low and g_name.lower() == cur_g_low),
                    })

        # Match Special Events / current channel campaigns against inventory & inject 0m watch drops
        ch_ctx = getattr(self, "_last_channel_drop_ctx", None) or {}
        ch_camps = list(ch_ctx.get("campaigns") or [])
        ch_game_low = str(ch_ctx.get("game_name") or current_game_name or "").strip().lower()
        active_camp_names = set()
        active_camp_ids = set()
        for c in ch_camps:
            cn = str(c.get("name") or "").strip().lower()
            cid = str(c.get("id") or "").strip()
            if cn:
                active_camp_names.add(cn)
            if cid:
                active_camp_ids.add(cid)

        present_keys = set()
        for item in res:
            cname_low = str(item.get("campaign_name") or "").strip().lower()
            cid_str = str(item.get("campaign_id") or "").strip()
            rname_low = str(item.get("reward_name") or "").strip().lower()
            g_low = str(item.get("game_name") or "").strip().lower()
            if (cid_str and cid_str in active_camp_ids) or (cname_low and cname_low in active_camp_names):
                item["is_current_game"] = True
            elif ch_game_low and g_low == ch_game_low:
                item["is_current_game"] = True
            present_keys.add((cname_low, rname_low))
            if item.get("id"):
                present_keys.add(("id", str(item["id"])))

        # Inject watch drops active on the watched channel that aren't in inventory yet (e.g. 0m watched Special Events)
        for c in ch_camps:
            c_name = str(c.get("name") or "Drop Attivo").strip()
            c_low = c_name.lower()
            c_id = str(c.get("id") or "").strip()
            c_game = str(c.get("game_name") or ch_ctx.get("game_name") or current_game_name or "Twitch Drops").strip()
            for idx, dp in enumerate(c.get("drops_preview") or []):
                req_m = int(dp.get("required_min") or 0)
                if req_m <= 0:
                    continue
                dp_name = str(dp.get("name") or f"Drop {idx + 1}").strip()
                dp_id = str(dp.get("id") or f"{c_id}_{idx}")
                if (c_low, dp_name.lower()) in present_keys or ("id", dp_id) in present_keys:
                    continue
                res.append({
                    "id": dp_id,
                    "campaign_id": c_id,
                    "game_name": c_game,
                    "campaign_name": c_name,
                    "reward_name": dp_name,
                    "required_min": req_m,
                    "current_min": 0,
                    "claimed": False,
                    "drop_instance_id": "",
                    "is_current_game": True,
                })

        res.sort(
            key=lambda x: (
                0 if x.get("is_current_game") else 1,
                1 if x.get("claimed") else 0,
                -int(x.get("current_min") or 0),
                -int(x.get("required_min") or 0),
            )
        )
    except Exception:
        pass
    return res, auto_claimable_ids


def _drops_is_current_stream_drop_eligible(self):
    """Return `(eligible, active_drop)` like the core, also matching Special Events / channel watch campaigns."""
    eligible, active_drop = False, None
    try:
        res = _state.orig._orig_is_current_stream_drop_eligible(self)
        if isinstance(res, tuple) and len(res) == 2:
            eligible, active_drop = bool(res[0]), res[1]
        else:
            eligible = bool(res)
    except Exception:
        pass
    if eligible:
        return eligible, active_drop
    try:
        if getattr(self, "is_playing_vod", False) or not getattr(self, "current_channel", ""):
            return False, active_drop
        ctx = getattr(self, "current_live_context", None) or {}
        for d in getattr(self, "current_drops_list", None) or []:
            if not d.get("claimed") and int(d.get("required_min") or 0) > 0 and d.get("is_current_game"):
                return True, (active_drop or d)
        if ctx.get("drops_eligible"):
            return True, active_drop
        for c in ctx.get("channel_drop_campaigns") or []:
            if str(c.get("status") or "").upper() in ("ACTIVE", "") and _campaign_has_watch_drops(c):
                return True, active_drop
    except Exception:
        pass
    return False, active_drop


def _drops_background_worker(self):
    """Fixed 48s Spade heartbeat cadence + points auto-claim + faster Drops inventory sync."""
    last_heartbeat = 0.0
    last_drops_check = 0.0
    last_notif_check = 0.0
    last_full_ctx_check = 0.0
    last_poll_pred_check = 0.0
    force_drops_sync_at = 0.0
    last_hb_targets_key = None

    while getattr(self, "app_running", False):
        try:
            time.sleep(2.0)
            if not getattr(self, "app_running", False):
                break
            if getattr(self, "is_gaming_mode", False):
                continue

            active_mv = bool(getattr(self, "is_multiview", False) and getattr(self, "multi_tiles", None))
            watching_live = bool(getattr(self, "current_channel", "") and not getattr(self, "is_playing_vod", False))
            on_live = bool(watching_live and not getattr(self, "is_paused", False))
            now = time.time()

            # 0. Start/keep TwitchDropsMiner core running (handles 20s HLS watch loop, PubSub & inventory)
            miner_active = False
            miner_watching_login = ""
            if getattr(self.engine, "oauth_token", ""):
                try:
                    from .tdm_miner import ensure_tdm_miner
                    miner = ensure_tdm_miner(self)
                    miner_active = bool(
                        miner
                        and miner._started
                        and (miner.settings.get("auto_mine_enabled", True) or miner.pinned_channel_id is not None)
                    )
                    wch_m = getattr(miner, "watching_channel", None) if miner_active else None
                    miner_watching_login = str(getattr(wch_m, "login", "") or "").strip().lower()
                except Exception:
                    miner_active = False
                    miner_watching_login = ""

            # 1. Notifications every 90s
            if getattr(self.engine, "oauth_token", "") and (now - last_notif_check >= 90):
                last_notif_check = now
                try:
                    n_res = self.engine.fetch_notifications(limit=15)
                    self.remote_unseen_notif = int((n_res or {}).get("unseen_count", 0))
                    self._safe_ui(self._update_notif_badge_ui)
                except Exception:
                    pass

            # 2. Polls & Predictions every 6s on single live channel
            if watching_live and not active_mv and (now - last_poll_pred_check >= 6):
                last_poll_pred_check = now
                try:
                    pp = self.engine.fetch_channel_polls_and_predictions(self.current_channel)
                    if isinstance(pp, dict) and isinstance(getattr(self, "current_live_context", None), dict):
                        self.current_live_context["active_poll"] = pp.get("active_poll")
                        self.current_live_context["active_prediction"] = pp.get("active_prediction")
                        self._safe_ui(self._update_points_and_poll_ui)
                except Exception:
                    pass

            # 3. Auto-claim Channel Points bonus every 20s
            if (watching_live or active_mv) and getattr(self.engine, "oauth_token", "") and (now - last_full_ctx_check >= 20):
                last_full_ctx_check = now
                auto_pts = bool(getattr(self, "config_data", {}).get("auto_claim_points", True))
                if not active_mv and watching_live:
                    try:
                        ctx = self.engine.fetch_channel_live_context(self.current_channel)
                        self.current_live_context = ctx
                        self._safe_ui(self._update_points_and_poll_ui)
                        claim_id = (ctx or {}).get("claim_id")
                        ch_id = (ctx or {}).get("channel_id")
                        if claim_id and ch_id and auto_pts:
                            if self.engine.claim_community_points_bonus(ch_id, claim_id):
                                if getattr(self, "chat", None):
                                    self.chat._enqueue(
                                        ("SISTEMA", "#F59E0B", "+50 Punti Canale riscattati automaticamente!", "System")
                                    )
                                self._push_local_notification(
                                    "BONUS PUNTI",
                                    f"+50 Punti Canale riscattati automaticamente su #{self.current_channel}",
                                    kind="points",
                                )
                                ctx["claim_id"] = None
                                ctx["points_balance"] = int(ctx.get("points_balance", 0)) + 50
                                self._safe_ui(self._update_points_and_poll_ui)
                    except Exception:
                        pass
                elif active_mv:
                    for tile in list(getattr(self, "multi_tiles", []) or []):
                        t_ch = getattr(tile, "channel", "")
                        if not t_ch:
                            continue
                        try:
                            t_ctx = self.engine.fetch_channel_live_context(t_ch)
                            cid = (t_ctx or {}).get("claim_id")
                            chid = (t_ctx or {}).get("channel_id")
                            if cid and chid and auto_pts:
                                if self.engine.claim_community_points_bonus(chid, cid):
                                    self._push_local_notification(
                                        "BONUS MULTILIVE",
                                        f"+50 Punti riscattati automaticamente su #{t_ch}",
                                        kind="points",
                                    )
                        except Exception:
                            pass

            # 4. Spade Minute-Watched Heartbeat every 48s
            # Salta se TDM sta già minando lo stesso canale, oppure se TDM sta minando un altro canale
            # e la live nel player ha anch'essa i Drop (evita che Twitch sposti il progresso Drop dal miner al player).
            cur_live_low = str(getattr(self, "current_channel", "") or "").strip().lower()
            tdm_same = bool(miner_active and on_live and not active_mv and miner_watching_login and miner_watching_login == cur_live_low)
            tdm_drop_conflict = False
            if miner_active and on_live and not active_mv and miner_watching_login and not tdm_same:
                try:
                    _er_hb = self._is_current_stream_drop_eligible()
                    tdm_drop_conflict = bool(_er_hb[0]) if isinstance(_er_hb, tuple) else bool(_er_hb)
                except Exception:
                    tdm_drop_conflict = False
            tdm_covers_current = tdm_same or tdm_drop_conflict
            if (on_live or active_mv) and not tdm_covers_current:
                targets = []
                if active_mv:
                    for tile in list(getattr(self, "multi_tiles", []) or []):
                        if tile.channel and not getattr(tile, "is_paused", False):
                            t_ctx = getattr(tile, "live_ctx", None) or {}
                            t_st = getattr(tile, "stream_info", None) or {}
                            targets.append((
                                tile.channel,
                                t_ctx.get("channel_id", ""),
                                t_ctx.get("broadcast_id", ""),
                                t_ctx.get("game_name") or t_st.get("game", ""),
                                t_ctx.get("game_id", ""),
                            ))
                elif on_live:
                    ctx = getattr(self, "current_live_context", None) or {}
                    st = getattr(self, "current_stream_info", None) or {}
                    targets.append((
                        self.current_channel,
                        ctx.get("channel_id", ""),
                        ctx.get("broadcast_id", ""),
                        ctx.get("game_name") or st.get("game", ""),
                        ctx.get("game_id", ""),
                    ))

                cur_key = tuple(t[0].lower() for t in targets)
                switched = bool(cur_key and cur_key != last_hb_targets_key)
                if targets and (switched or last_heartbeat == 0.0 or (now - last_heartbeat >= 48.0)):
                    last_heartbeat = now
                    last_hb_targets_key = cur_key
                    hb_sent = False
                    for t_ch, t_cid, t_bid, t_game, t_gid in targets:
                        if self.engine.send_minute_watched_heartbeat(
                            t_ch, t_cid, t_bid, game_name=t_game, game_id=t_gid
                        ):
                            hb_sent = True
                    if hb_sent:
                        self._last_heartbeat_ts = now
                        force_drops_sync_at = now + 4.0
            else:
                last_hb_targets_key = None

            # 5. Drops Inventory Sync & Auto-Claim (delegated to TDM when active)
            if getattr(self.engine, "oauth_token", "") and not miner_active:
                elig_now = False
                try:
                    _er = self._is_current_stream_drop_eligible()
                    elig_now = bool(_er[0]) if isinstance(_er, tuple) else bool(_er)
                except Exception:
                    pass
                drops_interval = 15.0 if (getattr(self, "_drops_dialog_open", False) or elig_now) else 45.0
                due_force = bool(force_drops_sync_at > 0 and now >= force_drops_sync_at)
                if due_force or (now - last_drops_check >= drops_interval):
                    last_drops_check = now
                    force_drops_sync_at = 0.0
                    try:
                        ctx = getattr(self, "current_live_context", None) or {}
                        st = getattr(self, "current_stream_info", None) or {}
                        g_cur = ctx.get("game_name") or st.get("game", "")
                        inv_ret = self.engine.fetch_drops_inventory_and_campaigns(current_game_name=g_cur)
                        if isinstance(inv_ret, tuple) and len(inv_ret) == 2:
                            drops_list, claimable = list(inv_ret[0] or []), list(inv_ret[1] or [])
                        else:
                            drops_list, claimable = list(inv_ret or []), []
                        self.current_drops_list = drops_list

                        if getattr(self, "config_data", {}).get("auto_claim_drops", True):
                            for cid in claimable:
                                if cid:
                                    self.engine.claim_drop_reward(cid)
                            for d in drops_list:
                                if not isinstance(d, dict):
                                    continue
                                inst_id = d.get("drop_instance_id")
                                if inst_id and not d.get("claimed"):
                                    if self.engine.claim_drop_reward(inst_id):
                                        d["claimed"] = True
                                        r_name = d.get("reward_name", "Drop")
                                        if getattr(self, "chat", None):
                                            self.chat._enqueue(
                                                ("SISTEMA", "#06B6D4", f"Drop riscattato automaticamente: {r_name}", "System")
                                            )
                                        self._push_local_notification(
                                            "DROP RISCATTATO",
                                            f"Drop sbloccato e riscattato: {r_name}",
                                            kind="drop_claimed",
                                        )

                        self._safe_ui(self._update_drops_badge_ui)
                        cb_rt = getattr(self, "_drops_realtime_cb", None)
                        if callable(cb_rt) and getattr(self, "_drops_dialog_open", False):
                            self._safe_ui(cb_rt)
                    except Exception:
                        pass
        except Exception:
            time.sleep(2.0)


# ---------------------------------------------------------------------------
# Unrestricted Category Search & Full Category Streams
# ---------------------------------------------------------------------------

def _search_twitch_categories_remote(engine, query):
    """Query Twitch searchFor(games) + searchCategories so every category (any viewer count & fuzzy match) is found."""
    q = str(query or "").strip()
    if len(q) < 2:
        return []
    found = []
    seen = set()

    def _add_cat(node):
        if not isinstance(node, dict):
            return
        name = str(node.get("name") or "").strip()
        disp = str(node.get("displayName") or name).strip()
        if not name and not disp:
            return
        key = (name or disp).lower()
        if key in seen:
            return
        seen.add(key)
        box = str(node.get("boxArtURL") or "").strip()
        if "{width}" in box or "{height}" in box:
            box = box.replace("{width}", "160").replace("{height}", "214")
        try:
            viewers = int(node.get("viewersCount") or 0)
        except Exception:
            viewers = 0
        found.append({
            "id": str(node.get("id") or ""),
            "name": name or disp,
            "display_name": disp or name,
            "avatar_url": box,
            "viewers": viewers,
            "tags": ["Games"],
            "_is_search_result": True,
            "_search_rank": len(found),
            "_matched_queries": {q.lower()},
        })

    # 1. searchFor.games catches fuzzy/typo spellings + related games (e.g. 'bralwhalla' -> Brawlhalla + Ballhalla)
    try:
        res = engine.gql_post(
            {"query": _SEARCH_GAMES_FOR_QUERY, "variables": {"q": q}},
            use_auth=False,
            custom_client_id=_GQL_CLIENT_ID,
        )
        items = (((res or {}).get("data") or {}).get("searchFor") or {}).get("games") or {}
        for it in items.get("items") or []:
            _add_cat(it)
    except Exception:
        pass

    # 2. searchCategories catches additional exact/partial categories up to 30 results
    try:
        res2 = engine.gql_post(
            {"query": _SEARCH_CATEGORIES_QUERY, "variables": {"q": q, "first": 30}},
            use_auth=False,
            custom_client_id=_GQL_CLIENT_ID,
        )
        edges = (((res2 or {}).get("data") or {}).get("searchCategories") or {}).get("edges") or []
        for ed in edges:
            _add_cat((ed or {}).get("node"))
    except Exception:
        pass

    return found


_BROWSE_RECOMMENDED_STREAMS_QUERY = """
query BrowseRecommendedStreams($first: Int!, $after: Cursor, $sort: StreamSort, $langs: [Language!]) {
  streams(first: $first, after: $after, options: {sort: $sort, languages: $langs}) {
    pageInfo {
      hasNextPage
    }
    edges {
      cursor
      node {
        id
        title
        viewersCount
        createdAt
        previewImageURL(width: 440, height: 248)
        game {
          name
          displayName
        }
        freeformTags {
          name
        }
        broadcaster {
          id
          login
          displayName
          profileImageURL(width: 70)
          roles {
            isPartner
          }
        }
      }
    }
  }
}
"""


def fetch_twitch_recommended_streams(engine, limit=24, after=None, sort="RELEVANCE", lang_code=""):
    """Recupera le live consigliate dalla directory Sfoglia di Twitch via GQL (personalizzate con OAuth se loggato)."""
    if engine is None:
        return [], None, False
    langs = [str(lang_code).upper()] if lang_code else None
    vars_dict = {
        "first": max(6, min(40, int(limit or 24))),
        "after": after,
        "sort": sort if sort in ("RELEVANCE", "VIEWER_COUNT") else "RELEVANCE",
        "langs": langs,
    }
    try:
        res = engine.gql_post(
            {"query": _BROWSE_RECOMMENDED_STREAMS_QUERY, "variables": vars_dict},
            use_auth=bool(getattr(engine, "oauth_token", "")),
            custom_client_id=_GQL_CLIENT_ID,
        )
        streams_obj = (((res or {}).get("data") or {}).get("streams")) or {}
        edges = streams_obj.get("edges") or []
        has_next = bool((streams_obj.get("pageInfo") or {}).get("hasNextPage"))
        out = []
        seen = set()
        last_cursor = after
        for ed in edges:
            if not isinstance(ed, dict):
                continue
            if ed.get("cursor"):
                last_cursor = ed["cursor"]
            st = ed.get("node") or {}
            br = st.get("broadcaster") or {}
            login = str(br.get("login") or "").strip().lower()
            if not login or login in seen:
                continue
            seen.add(login)
            gm = st.get("game") or {}
            tags = [str(t.get("name")) for t in (st.get("freeformTags") or []) if isinstance(t, dict) and t.get("name")]
            out.append({
                "login": login,
                "display_name": str(br.get("displayName") or login),
                "avatar_url": str(br.get("profileImageURL") or ""),
                "thumbnail_url": str(st.get("previewImageURL") or ""),
                "is_live": True,
                "viewers": int(st.get("viewersCount") or 0),
                "started_at": str(st.get("createdAt") or ""),
                "title": str(st.get("title") or ""),
                "game": str(gm.get("displayName") or gm.get("name") or "Just Chatting"),
                "tags": tags,
                "is_verified": bool((br.get("roles") or {}).get("isPartner", False)),
            })
        return out, last_cursor, has_next
    except Exception:
        return [], after, False


def _load_sfoglia_recommended_async(app, *, reset=False, force=False):
    """Carica in background le live consigliate di Twitch per la sezione Sfoglia."""
    lang = str(getattr(app, "_sfoglia_lang", "") or "")
    sort_m = str(getattr(app, "_sfoglia_live_sort", "RELEVANCE") or "RELEVANCE")
    sig = (lang, sort_m)
    if not reset and not force and getattr(app, "_sfoglia_rec_sig", None) == sig and getattr(app, "_sfoglia_rec_streams", None):
        return
    if getattr(app, "_sfoglia_rec_loading", False) and not reset:
        return
    app._sfoglia_rec_loading = True
    seq = int(getattr(app, "_sfoglia_rec_seq", 0) or 0) + 1
    app._sfoglia_rec_seq = seq
    if reset or getattr(app, "_sfoglia_rec_sig", None) != sig:
        app._sfoglia_rec_streams = []
        app._sfoglia_rec_cursor = None
        app._sfoglia_rec_has_next = False
        app._sfoglia_rec_sig = sig
    after_cur = None if reset else getattr(app, "_sfoglia_rec_cursor", None)

    def _worker():
        items, next_cur, has_next = fetch_twitch_recommended_streams(
            getattr(app, "engine", None), limit=24, after=after_cur, sort=sort_m, lang_code=lang
        )

        def _apply():
            if seq != getattr(app, "_sfoglia_rec_seq", 0) or not getattr(app, "app_running", True):
                return
            app._sfoglia_rec_loading = False
            existing = list(getattr(app, "_sfoglia_rec_streams", None) or [])
            seen = {str(c.get("login") or "").lower() for c in existing}
            for it in items:
                lg = str(it.get("login") or "").lower()
                if lg and lg not in seen:
                    seen.add(lg)
                    existing.append(it)
            app._sfoglia_rec_streams = existing
            app._sfoglia_rec_cursor = next_cur
            app._sfoglia_rec_has_next = has_next
            if getattr(app, "_center_scene", "") == "categories":
                app._render_categories_grid()

        try:
            app._safe_ui(_apply)
        except Exception:
            app._sfoglia_rec_loading = False

    threading.Thread(target=_worker, daemon=True).start()


def _ensure_sfoglia_browse_ui(app):
    """Trasforma l'header di `categories_frame` in un hub Sfoglia stile Twitch (Tutto | Categorie | Live consigliate)."""
    cf = getattr(app, "categories_frame", None)
    if cf is None or not cf.winfo_exists():
        return
    if not hasattr(app, "_sfoglia_tab"):
        app._sfoglia_tab = "Tutto"
    if not hasattr(app, "_sfoglia_lang"):
        app._sfoglia_lang = ""
    if not hasattr(app, "_sfoglia_live_sort"):
        app._sfoglia_live_sort = "RELEVANCE"

    if getattr(app, "_sfoglia_tabs_bar", None) is not None:
        try:
            if app._sfoglia_tabs_bar.winfo_exists():
                _sync_sfoglia_tabs_ui(app)
                return
        except Exception:
            pass

    # Rimuovi la categoria "Esports" dalle pillole di filtro di Sfoglia
    try:
        f_btns = getattr(app, "_cat_filter_btns", None)
        if isinstance(f_btns, dict):
            esp_b = f_btns.pop("Esports", None)
            if esp_b is not None and esp_b.winfo_exists():
                esp_b.pack_forget()
                esp_b.destroy()
        stack_e = list(cf.winfo_children())
        while stack_e:
            node = stack_e.pop()
            if isinstance(node, ctk.CTkButton):
                if str(node.cget("text") or "").strip().lower() == "esports":
                    node.pack_forget()
                    node.destroy()
            elif hasattr(node, "winfo_children"):
                stack_e.extend(node.winfo_children())
    except Exception:
        pass

    # Aggiorna il titolo "Categorie" -> "Sfoglia" e sottotitolo nell'header core (ricorsivo)
    try:
        stack = list(cf.winfo_children())
        while stack:
            node = stack.pop()
            if isinstance(node, ctk.CTkLabel):
                txt = str(node.cget("text") or "").strip()
                if txt == "Categorie":
                    node.configure(text=" Sfoglia")
                elif "categorie di twitch" in txt.lower():
                    node.configure(text="Esplora categorie e live consigliate su Twitch")
            elif hasattr(node, "winfo_children"):
                stack.extend(node.winfo_children())
    except Exception:
        pass

    bar = ctk.CTkFrame(cf, fg_color="transparent", height=38)
    bar.pack_propagate(False)
    sc = getattr(app, "cat_grid_scroll", None)
    sc_outer = getattr(sc, "_parent_frame", sc) if sc is not None else None
    if sc_outer is not None and sc_outer.winfo_exists() and sc_outer.winfo_manager() == "pack" and sc_outer.master is cf:
        bar.pack(side="top", fill="x", padx=22, pady=(0, 8), before=sc_outer)
    else:
        bar.pack(side="top", fill="x", padx=22, pady=(0, 8))
    app._sfoglia_tabs_bar = bar

    # Tab switcher stile Twitch: Tutto | Live consigliate | Categorie (auto-size senza clipping!)
    tabs_wrap = ctk.CTkFrame(bar, fg_color=THEME["bg_card"], corner_radius=10, border_width=1, border_color=THEME["border"])
    tabs_wrap.pack(side="left", pady=1)

    app._sfoglia_tab_btns = {}

    def _set_tab(tab_name):
        app._sfoglia_tab = tab_name
        _sync_sfoglia_tabs_ui(app)
        if tab_name in ("Tutto", "Live consigliate"):
            _load_sfoglia_recommended_async(app, reset=False, force=False)
        app._render_categories_grid()

    app._set_sfoglia_tab = _set_tab

    for t_key, t_lbl, t_w in (("Tutto", "Tutto", 66), ("Live consigliate", "Live consigliate", 122), ("Categorie", "Categorie", 88)):
        tb = ctk.CTkButton(
            tabs_wrap,
            text=t_lbl,
            height=28,
            width=t_w,
            corner_radius=8,
            fg_color="transparent",
            hover_color=THEME["bg_btn_sec"],
            text_color=THEME["text_dim"],
            font=ctk.CTkFont("Segoe UI", 12, "bold"),
            command=lambda k=t_key: _set_tab(k),
        )
        tb.pack(side="left", padx=3, pady=3)
        app._sfoglia_tab_btns[t_key] = tb

    # Controlli dedicati alle Live consigliate (Lingua + Ordina + Aggiorna)
    live_ctrls = ctk.CTkFrame(bar, fg_color="transparent")
    live_ctrls.pack(side="right", pady=2)
    app._sfoglia_live_ctrls = live_ctrls

    app._sfoglia_lang_btns = {}

    def _set_lang(code):
        app._sfoglia_lang = code
        _sync_sfoglia_tabs_ui(app)
        _load_sfoglia_recommended_async(app, reset=True, force=True)
        app._render_categories_grid()

    for l_code, l_lbl in (("", "Tutte"), ("IT", "Italiano"), ("EN", "English")):
        lb = ctk.CTkButton(
            live_ctrls,
            text=l_lbl,
            height=28,
            width=58,
            corner_radius=8,
            fg_color=THEME["bg_btn_sec"],
            hover_color=THEME["bg_card_hover"],
            text_color=THEME["text_dim"],
            font=ctk.CTkFont("Segoe UI Semibold", 11),
            command=lambda c=l_code: _set_lang(c),
        )
        lb.pack(side="left", padx=(0, 4))
        app._sfoglia_lang_btns[l_code] = lb

    sort_btn = ctk.CTkButton(
        live_ctrls,
        text="Consigliate",
        height=28,
        width=108,
        corner_radius=8,
        fg_color=THEME["bg_card"],
        hover_color=THEME["bg_card_hover"],
        text_color=THEME["text_main"],
        border_width=1,
        border_color=THEME["border"],
        font=ctk.CTkFont("Segoe UI Semibold", 11),
        command=lambda: _toggle_sfoglia_sort(),
    )
    sort_btn.pack(side="left", padx=(4, 4))
    app._sfoglia_sort_btn = sort_btn

    def _toggle_sfoglia_sort():
        cur_s = getattr(app, "_sfoglia_live_sort", "RELEVANCE")
        app._sfoglia_live_sort = "VIEWER_COUNT" if cur_s == "RELEVANCE" else "RELEVANCE"
        _sync_sfoglia_tabs_ui(app)
        _load_sfoglia_recommended_async(app, reset=True, force=True)
        app._render_categories_grid()

    ref_btn = ctk.CTkButton(
        live_ctrls,
        text="↻",
        width=30,
        height=28,
        corner_radius=8,
        fg_color=THEME["bg_btn_sec"],
        hover_color=THEME["accent"],
        text_color=THEME["text_main"],
        font=ctk.CTkFont("Segoe UI", 13, "bold"),
        command=lambda: (_load_sfoglia_recommended_async(app, reset=True, force=True), app._render_categories_grid()),
    )
    ref_btn.pack(side="left")
    if hasattr(app, "_bind_tooltip"):
        app._bind_tooltip(ref_btn, "Aggiorna live consigliate da Twitch")

    _sync_sfoglia_tabs_ui(app)


def _sync_sfoglia_tabs_ui(app):
    cur_t = getattr(app, "_sfoglia_tab", "Tutto")
    for k, btn in (getattr(app, "_sfoglia_tab_btns", None) or {}).items():
        try:
            if btn.winfo_exists():
                sel = (k == cur_t)
                btn.configure(
                    fg_color=THEME["accent"] if sel else "transparent",
                    hover_color=THEME["accent_hover"] if sel else THEME["bg_btn_sec"],
                    text_color="#FFFFFF" if sel else THEME["text_dim"],
                )
        except Exception:
            pass
    cur_l = str(getattr(app, "_sfoglia_lang", "") or "")
    for c, btn in (getattr(app, "_sfoglia_lang_btns", None) or {}).items():
        try:
            if btn.winfo_exists():
                sel = (c == cur_l)
                btn.configure(
                    fg_color=THEME["accent"] if sel else THEME["bg_btn_sec"],
                    text_color="#FFFFFF" if sel else THEME["text_dim"],
                )
        except Exception:
            pass
    sbtn = getattr(app, "_sfoglia_sort_btn", None)
    if sbtn is not None and sbtn.winfo_exists():
        is_rel = getattr(app, "_sfoglia_live_sort", "RELEVANCE") == "RELEVANCE"
        sbtn.configure(text="Consigliate" if is_rel else "Più spettatori")
    lc = getattr(app, "_sfoglia_live_ctrls", None)
    if lc is not None and lc.winfo_exists():
        if cur_t == "Categorie":
            if lc.winfo_manager():
                lc.pack_forget()
        else:
            if not lc.winfo_manager():
                lc.pack(side="right", pady=2)


def _cat_open_categories_mode(self, filter_tag="Tutte", initial_tab=None):
    """Apre Sfoglia in modo atomico (vecchia UI nascosta PRIMA che Sfoglia venga dipinto: zero sovrapposizioni/flash)."""
    try:
        self._close_sidebar_popover()
    except Exception:
        pass
    self._categories_visible_limit = 24
    if initial_tab in ("Tutto", "Live consigliate", "Categorie"):
        self._sfoglia_tab = initial_tab
    elif not getattr(self, "_sfoglia_tab", None):
        self._sfoglia_tab = "Tutto"
    ws_freeze = getattr(self, "workspace", None) or getattr(self, "center_stage", None) or self
    with frozen_redraw(ws_freeze):
        self._set_center_stage_scene("categories")
        try:
            self.update_idletasks()
        except Exception:
            pass
        _ensure_sfoglia_browse_ui(self)
        _sync_cat_cols_now(self)
        ft = filter_tag or "Tutte"
        if str(ft).strip().lower() == "esports":
            ft = "Tutte"
        self._set_categories_filter(ft)
        self._load_categories_data()
        try:
            self.update_idletasks()
        except Exception:
            pass


def _cat_load_categories_data(self, force=False):
    """Load top 100 initial Twitch categories AND recommended live streams for Sfoglia."""
    _load_sfoglia_recommended_async(self, reset=bool(force), force=bool(force))
    if getattr(self, "_categories_data", None) and not force:
        self._update_bottom_top4_categories()
        self._render_categories_grid()
        return

    def _worker():
        try:
            cats = self.engine.fetch_top_categories(limit=100)
            self._categories_data = list(cats or [])
            try:
                self._prefetch_thumbs_sync([c.get("avatar_url") for c in self._categories_data[:20] if c.get("avatar_url")])
            except Exception:
                pass
            self._safe_ui(self._update_bottom_top4_categories)
            self._safe_ui(self._render_categories_grid)
        except Exception:
            if getattr(self, "_center_scene", "") == "categories":
                self._safe_ui(self._render_categories_grid)

    threading.Thread(target=_worker, daemon=True).start()


def _cat_matches_filter(cat_item, pill):
    """Match category item against pill while allowing remote Twitch game search results."""
    try:
        if _state.orig._orig_cat_matches_filter(cat_item, pill):
            return True
    except Exception:
        pass
    if pill in ("Tutte", "Giochi") and isinstance(cat_item, dict) and cat_item.get("_is_search_result"):
        return True
    return False


def _trigger_remote_cat_search(app, query):
    """Debounce and execute remote Twitch category search for the current cat_search_var."""
    q_low = str(query or "").strip().lower()
    if len(q_low) < 2:
        return

    cache = getattr(app, "_cat_remote_cache", None)
    if not isinstance(cache, dict):
        cache = {}
        app._cat_remote_cache = cache
    pending = getattr(app, "_cat_remote_pending", None)
    if not isinstance(pending, set):
        pending = set()
        app._cat_remote_pending = pending

    if q_low in cache or q_low in pending:
        return
    pending.add(q_low)

    def _worker():
        try:
            results = _search_twitch_categories_remote(app.engine, query)
            cache[q_low] = results

            # Prefetch only first 8 covers synchronously so cards appear right away
            try:
                urls = [c.get("avatar_url") for c in results[:8] if c.get("avatar_url")]
                if urls and hasattr(app, "_prefetch_thumbs_sync"):
                    app._prefetch_thumbs_sync(urls)
            except Exception:
                pass

            # Merge remote results into _categories_data so cards/streams reuse exact category keys
            def _merge_and_render():
                if not getattr(app, "app_running", False):
                    return
                cur_cats = list(getattr(app, "_categories_data", None) or [])
                by_key = {}
                for c in cur_cats:
                    k = str(c.get("name") or c.get("display_name") or "").strip().lower()
                    if k:
                        by_key[k] = c
                for r in results:
                    k = str(r.get("name") or r.get("display_name") or "").strip().lower()
                    if not k:
                        continue
                    existing = by_key.get(k)
                    if existing is not None:
                        mq = existing.get("_matched_queries")
                        if not isinstance(mq, set):
                            mq = set()
                            existing["_matched_queries"] = mq
                        mq.add(q_low)
                        existing.setdefault("_search_rank", r.get("_search_rank", 999))
                        if not existing.get("avatar_url") and r.get("avatar_url"):
                            existing["avatar_url"] = r["avatar_url"]
                        if int(r.get("viewers") or 0) > int(existing.get("viewers") or 0):
                            existing["viewers"] = r["viewers"]
                    else:
                        cur_cats.append(r)
                        by_key[k] = r
                app._categories_data = cur_cats
                app._render_categories_grid()

            app._safe_ui(_merge_and_render)

            # Prefetch remaining covers (8..24) asynchronously and refresh if still on same query
            rest_urls = [c.get("avatar_url") for c in results[8:24] if c.get("avatar_url")]
            if rest_urls and hasattr(app, "_prefetch_thumbs_sync"):
                try:
                    app._prefetch_thumbs_sync(rest_urls)
                    if getattr(app, "app_running", False):
                        cur_q = (app.cat_search_var.get() if hasattr(app, "cat_search_var") else "").strip().lower()
                        if cur_q == q_low:
                            app._safe_ui(app._render_categories_grid)
                except Exception:
                    pass
        finally:
            pending.discard(q_low)

    threading.Thread(target=_worker, daemon=True).start()


def _schedule_remote_cat_search(app, query):
    """Schedule remote category search after a short typing debounce (~220ms)."""
    q = str(query or "").strip()
    q_low = q.lower()
    if len(q_low) < 2:
        return
    cache = getattr(app, "_cat_remote_cache", {}) or {}
    if q_low in cache:
        return
    after_id = getattr(app, "_cat_search_debounce_id", None)
    if after_id:
        try:
            app.after_cancel(after_id)
        except Exception:
            pass
    app._cat_search_last_q = q_low
    try:
        app._cat_search_debounce_id = app.after(220, lambda qq=q: _trigger_remote_cat_search(app, qq))
    except Exception:
        _trigger_remote_cat_search(app, q)


def _merge_remote_cached_into_cats(app, q_low):
    """Return local + cached remote categories matching q_low (including fuzzy Twitch search results)."""
    cats = list(getattr(app, "_categories_data", None) or [])
    by_key = {}
    out = []
    for c in cats:
        k = str(c.get("name") or c.get("display_name") or "").strip().lower()
        if k and k not in by_key:
            by_key[k] = c
            out.append(c)

    remote_list = (getattr(app, "_cat_remote_cache", {}) or {}).get(q_low) or []
    for r in remote_list:
        k = str(r.get("name") or r.get("display_name") or "").strip().lower()
        if not k:
            continue
        existing = by_key.get(k)
        if existing is not None:
            mq = existing.get("_matched_queries")
            if not isinstance(mq, set):
                mq = set()
                existing["_matched_queries"] = mq
            mq.add(q_low)
        else:
            out.append(r)
            by_key[k] = r
    return out


def _reset_grid_columns(grid_widget, active_cols, max_cols=8, uniform_name="catgrid", min_w=0):
    """Configure active grid columns and clear leftover weights/uniform groups on unused columns."""
    if grid_widget is None:
        return
    try:
        cols = max(1, int(active_cols))
        for c_i in range(max(cols, int(max_cols))):
            if c_i < cols:
                grid_widget.grid_columnconfigure(c_i, weight=1, uniform=uniform_name, minsize=min_w)
            else:
                grid_widget.grid_columnconfigure(c_i, weight=0, uniform="", minsize=0)
    except Exception:
        pass


def _sync_cat_cols_now(self):
    """Set `_cat_grid_cols` from the current visible width before drawing (no extra re-render)."""
    try:
        _install_responsive_grid_binds(self)
        cf = getattr(self, "categories_frame", None)
        _cat_adapt_header(self, int(cf.winfo_width() or 0) if cf is not None else 0)
        avail = _visible_scroll_width(getattr(self, "cat_grid_scroll", None), cf)
        if avail >= 60:
            self._cat_grid_cols = max(1, min(7, avail // _CAT_CARD_SLOT_W))
    except Exception:
        pass


def _render_sfoglia_live_cards_block(app, parent, streams, avail_w, max_items=None, show_all_action=None):
    """Renderizza la griglia delle Live consigliate da Twitch con le stesse card glass cliccabili e stellina preferiti."""
    from .home_view import _build_live_glass_card, _build_section_header

    gap = 14
    cols = 5 if avail_w >= 1180 else (4 if avail_w >= 920 else (3 if avail_w >= 660 else 2))
    card_w = max(200, int((avail_w - gap * (cols - 1)) // cols))

    sec = ctk.CTkFrame(parent, fg_color="transparent", corner_radius=0)
    sec.pack(side="top", fill="x", padx=6, pady=(2, 16))

    _build_section_header(
        sec,
        "followed",
        "Live consigliate",
        count_val=len(streams) if streams else None,
        action_text="Mostra tutte →" if callable(show_all_action) else "",
        on_action=show_all_action,
    )

    if not streams:
        loading = bool(getattr(app, "_sfoglia_rec_loading", False))
        msg = "Caricamento live consigliate da Twitch..." if loading else "Nessuna live trovata per questi filtri."
        ctk.CTkLabel(
            sec, text=msg, font=ctk.CTkFont("Segoe UI", 12),
            text_color=THEME["text_dim"], fg_color="transparent",
        ).pack(anchor="w", padx=4, pady=12)
        return

    show_list = streams[:max_items] if max_items else streams
    grid_wrap = ctk.CTkFrame(sec, fg_color="transparent", corner_radius=0)
    grid_wrap.pack(side="top", fill="x")
    for idx, it in enumerate(show_list):
        r_i, c_i = divmod(idx, cols)
        card = _build_live_glass_card(app, grid_wrap, it, card_w, is_favorite_row=False)
        card.grid(row=r_i, column=c_i, padx=(0, gap if c_i < cols - 1 else 0), pady=(0, gap), sticky="w")


def _cat_render_categories_grid(self):
    """Render Sfoglia hub: Tutto (Live consigliate + Categorie), Live consigliate o Categorie con ricerca Twitch GQL."""
    if not hasattr(self, "cat_grid_scroll") or not self.cat_grid_scroll.winfo_exists():
        return
    _ensure_sfoglia_browse_ui(self)
    _sync_cat_cols_now(self)

    tab = str(getattr(self, "_sfoglia_tab", "Tutto") or "Tutto")
    q = (self.cat_search_var.get() if hasattr(self, "cat_search_var") else "").strip()
    q_low = q.lower()

    if tab in ("Tutto", "Live consigliate") and not getattr(self, "_sfoglia_rec_streams", None):
        _load_sfoglia_recommended_async(self, reset=False, force=False)

    # Prepara le Live consigliate filtrate per ricerca corrente
    rec_all = list(getattr(self, "_sfoglia_rec_streams", None) or [])
    if q_low:
        rec_filtered = [
            c for c in rec_all
            if q_low in str(c.get("display_name") or "").lower()
            or q_low in str(c.get("login") or "").lower()
            or q_low in str(c.get("game") or "").lower()
            or q_low in str(c.get("title") or "").lower()
            or any(q_low in str(t).lower() for t in (c.get("tags") or ()))
        ]
    else:
        rec_filtered = rec_all

    # --- TAB "Live consigliate" (solo live consigliate Twitch con paginazione) ---
    if tab == "Live consigliate":
        with frozen_redraw(getattr(self, "categories_frame", None) or getattr(self, "cat_grid_scroll", None)):
            for w in self.cat_grid_scroll.winfo_children():
                w.destroy()
            _reset_grid_columns(self.cat_grid_scroll, 1, max_cols=8, uniform_name="catgrid")
            avail = max(460, _visible_scroll_width(self.cat_grid_scroll, getattr(self, "categories_frame", None)) - 24)
            host = ctk.CTkFrame(self.cat_grid_scroll, fg_color="transparent", corner_radius=0)
            host.grid(row=0, column=0, sticky="nsew", padx=2, pady=2)
            _render_sfoglia_live_cards_block(self, host, rec_filtered, avail, max_items=None, show_all_action=None)
            if getattr(self, "_sfoglia_rec_has_next", False) and not q_low:
                ctk.CTkButton(
                    host,
                    text="Carica altre live consigliate",
                    height=36,
                    corner_radius=10,
                    fg_color=THEME["bg_card"],
                    hover_color=THEME["bg_card_hover"],
                    text_color=THEME["text_main"],
                    border_width=1,
                    border_color=THEME["border_glow"],
                    font=ctk.CTkFont("Segoe UI", 12, "bold"),
                    command=lambda: _load_sfoglia_recommended_async(self, reset=False, force=True),
                ).pack(fill="x", padx=8, pady=(4, 16))
        return

    # Trigger remote category search if typing >= 2 chars
    remote_cache = getattr(self, "_cat_remote_cache", None) or {}
    if len(q_low) >= 2 and q_low not in remote_cache:
        _schedule_remote_cat_search(self, q)

    # --- TAB "Tutto" (Live consigliate in alto + Categorie subito sotto) OPPURE "Categorie" ---
    if tab == "Categorie" and len(q_low) < 2:
        with frozen_redraw(getattr(self, "categories_frame", None) or getattr(self, "cat_grid_scroll", None)):
            res = _state.orig._orig_render_categories_grid(self)
            _reset_grid_columns(self.cat_grid_scroll, getattr(self, "_cat_grid_cols", 3), max_cols=8, uniform_name="catgrid")
            return res

    with frozen_redraw(getattr(self, "categories_frame", None) or getattr(self, "cat_grid_scroll", None)):
        for w in self.cat_grid_scroll.winfo_children():
            w.destroy()

        cols = max(1, int(getattr(self, "_cat_grid_cols", 5)))
        _reset_grid_columns(self.cat_grid_scroll, cols, max_cols=8, uniform_name="catgrid")
        row_offset = 0

        # In modalità "Tutto": mostra in cima le Live consigliate da Twitch + intestazione Categorie sotto
        if tab == "Tutto":
            avail = max(460, _visible_scroll_width(self.cat_grid_scroll, getattr(self, "categories_frame", None)) - 24)
            live_cols = 5 if avail >= 1180 else (4 if avail >= 920 else (3 if avail >= 660 else 2))
            live_box = ctk.CTkFrame(self.cat_grid_scroll, fg_color="transparent", corner_radius=0)
            live_box.grid(row=0, column=0, columnspan=cols, sticky="ew", padx=2, pady=(0, 4))
            _render_sfoglia_live_cards_block(
                self,
                live_box,
                rec_filtered,
                avail,
                max_items=live_cols * 2,
                show_all_action=lambda: self._set_sfoglia_tab("Live consigliate") if hasattr(self, "_set_sfoglia_tab") else None,
            )
            cat_hdr_box = ctk.CTkFrame(self.cat_grid_scroll, fg_color="transparent", corner_radius=0)
            cat_hdr_box.grid(row=1, column=0, columnspan=cols, sticky="ew", padx=8, pady=(2, 4))
            from .home_view import _build_section_header
            _build_section_header(
                cat_hdr_box,
                "grid",
                "Categorie",
                action_text="Solo categorie →",
                on_action=lambda: self._set_sfoglia_tab("Categorie") if hasattr(self, "_set_sfoglia_tab") else None,
            )
            row_offset = 2

        pill = getattr(self, "_categories_filter", "Tutte")
        cats = _merge_remote_cached_into_cats(self, q_low) if len(q_low) >= 2 else list(getattr(self, "_categories_data", None) or [])
        q_tokens = [tok for tok in q_low.split() if tok]
        direct_matches = []
        fuzzy_matches = []
        for c in cats:
            if not _cat_matches_filter(c, pill):
                continue
            d_low = str(c.get("display_name") or "").lower()
            n_low = str(c.get("name") or "").lower()
            if not q_low:
                direct_matches.append(c)
                continue
            # Match diretto: query esatta (o tutte le parole cercate) presente nel nome della categoria
            is_direct = (
                (q_low in d_low)
                or (q_low in n_low)
                or (len(q_tokens) > 1 and all((tk in d_low or tk in n_low) for tk in q_tokens))
            )
            if is_direct:
                direct_matches.append(c)
            elif q_low in (c.get("_matched_queries") or ()):
                fuzzy_matches.append(c)
        # Mostra solo i match diretti quando presenti (es. "Brawlhalla" -> NON mostra "Ballhalla" o "Road To Ballhalla"!)
        # Usa il fallback fuzzy solo se non c'è alcun match diretto (es. refusi di battitura)
        filtered = direct_matches if direct_matches else fuzzy_matches

        sort_mode = getattr(self, "_categories_sort", "popular")
        if sort_mode == "popular":
            if len(q_low) >= 2:
                def _pop_key(c):
                    d_low = str(c.get("display_name") or "").lower()
                    n_low = str(c.get("name") or "").lower()
                    exact = 0 if (d_low == q_low or n_low == q_low) else (1 if (d_low.startswith(q_low) or n_low.startswith(q_low)) else (2 if (q_low in d_low or q_low in n_low) else 3))
                    rank = int(c.get("_search_rank", 999)) if q_low in (c.get("_matched_queries") or ()) else 999
                    return (exact, -int(c.get("viewers") or 0) if exact < 3 else 0, rank, -int(c.get("viewers") or 0))
                filtered.sort(key=_pop_key)
            else:
                filtered.sort(key=lambda c: -int(c.get("viewers") or 0))
        else:
            filtered.sort(key=lambda c: str(c.get("display_name") or c.get("name") or "").lower())

        self._cat_filtered_cache = list(filtered)
        if not filtered:
            msg = "Ricerca categorie Twitch in corso..." if (len(q_low) >= 2 and q_low not in remote_cache) else "Nessuna categoria trovata su Twitch per questa ricerca."
            ctk.CTkLabel(
                self.cat_grid_scroll,
                text=msg,
                font=ctk.CTkFont("Segoe UI", 13),
                text_color=THEME["text_dim"],
            ).grid(row=row_offset, column=0, columnspan=cols, pady=40, padx=20)
            return

        limit = max(int(getattr(self, "_categories_visible_limit", 24)), 24 if tab == "Tutto" else 45)
        visible = filtered[:limit]
        for idx, cat in enumerate(visible):
            r_i, c_i = divmod(idx, cols)
            self._create_single_cat_grid_card(cat, r_i + row_offset, c_i)

        if len(filtered) > limit:
            next_row = row_offset + ((len(visible) - 1) // cols + 1)
            self._cat_load_more_btn = ctk.CTkButton(
                self.cat_grid_scroll,
                text=f"Carica altri ({len(filtered) - limit} rimanenti)",
                height=36,
                corner_radius=10,
                fg_color=THEME["bg_card"],
                hover_color=THEME["bg_card_hover"],
                text_color=THEME["text_main"],
                border_width=1,
                border_color=THEME["border_glow"],
                font=ctk.CTkFont("Segoe UI", 12, "bold"),
                command=self._load_more_categories,
            )
            self._cat_load_more_btn.grid(row=next_row, column=0, columnspan=cols, pady=(6, 16), padx=10, sticky="ew")


def _cat_fetch_category_streams(self, category_name, limit=100):
    """Fetch up to `limit` live streams for any Twitch category using cursor pagination."""
    cat = str(category_name or "").strip()
    if not cat:
        return []
    target = max(5, min(max(int(limit or 100), 100), 100))
    out = []
    seen = set()
    after = None

    while len(out) < target:
        batch_size = min(50, target - len(out))
        res = self.gql_post(
            {
                "query": _CATEGORY_STREAMS_PAGED_QUERY,
                "variables": {"name": cat, "first": batch_size, "after": after},
            },
            use_auth=False,
            custom_client_id=_GQL_CLIENT_ID,
        )
        gm = ((res or {}).get("data") or {}).get("game")
        if not isinstance(gm, dict):
            break
        streams_obj = gm.get("streams") or {}
        edges = streams_obj.get("edges") or []
        if not edges:
            break

        next_cursor = None
        for ed in edges:
            if not isinstance(ed, dict):
                continue
            if ed.get("cursor"):
                next_cursor = ed["cursor"]
            st = ed.get("node") or {}
            br = st.get("broadcaster") or {}
            login = str(br.get("login") or "").strip().lower()
            if not login or login in seen:
                continue
            seen.add(login)

            tags = [str(t.get("name")) for t in (st.get("freeformTags") or []) if isinstance(t, dict) and t.get("name")]
            vod_edges = ((br.get("videos") or {}).get("edges")) or []
            vod_game = ""
            if vod_edges and isinstance(vod_edges[0], dict):
                vod_game = str((((vod_edges[0].get("node") or {}).get("game")) or {}).get("name") or "")
            out.append({
                "login": login,
                "display_name": str(br.get("displayName") or login),
                "avatar_url": str(br.get("profileImageURL") or ""),
                "is_live": True,
                "viewers": int(st.get("viewersCount") or 0),
                "started_at": str(st.get("createdAt") or ""),
                "title": str(st.get("title") or ""),
                "game": str(((st.get("game") or {}).get("name")) or vod_game or gm.get("displayName") or cat),
                "tags": tags,
            })

        has_next = bool((streams_obj.get("pageInfo") or {}).get("hasNextPage"))
        if not has_next or not next_cursor or next_cursor == after:
            break
        after = next_cursor

    if not out:
        try:
            return _state.orig._orig_fetch_category_streams(self, cat, limit=min(target, 60))
        except Exception:
            return []
    return out


def _cat_open_category_streams(self, category_name):
    """Use the core category opener (correct `_search_data` dict shape) but show up to 100 live streams."""
    self._cat_streams_wanted = 100
    self._search_visible_limit = 60
    try:
        _install_responsive_grid_binds(self)
        sf = getattr(self, "search_frame", None)
        avail = _visible_scroll_width(getattr(self, "search_grid_scroll", None), sf)
        if avail >= 60:
            self._search_grid_cols = max(1, min(3, avail // _SEARCH_CARD_SLOT_W))
    except Exception:
        pass
    res = _state.orig._orig_open_category_streams(self, category_name)
    self._search_visible_limit = 60
    return res


# ---------------------------------------------------------------------------
# Responsive Categories / Search grids (no clipping when the window shrinks)
# ---------------------------------------------------------------------------

_CAT_CARD_SLOT_W = 186   # 172px canvas card + 2*6px grid padx + margin
_SEARCH_CARD_SLOT_W = 374  # 356px media/channel card + 2*8px grid padx + margin


def _visible_scroll_width(scroll_frame, fallback_frame=None):
    """Return the usable inner width of a CTkScrollableFrame (its canvas viewport)."""
    w = 0
    try:
        cnv = getattr(scroll_frame, "_parent_canvas", None)
        if cnv is not None and cnv.winfo_exists():
            w = int(cnv.winfo_width() or 0)
    except Exception:
        w = 0
    if w <= 20 and fallback_frame is not None:
        try:
            w = int(fallback_frame.winfo_width() or 0) - 40
        except Exception:
            w = 0
    return max(0, w)


def _cat_adapt_header(self, frame_w):
    """Compact the Categories filter pills / sort row when the center stage gets narrow."""
    try:
        compact = frame_w < 820
        very_compact = frame_w < 640
        mode = "vc" if very_compact else ("c" if compact else "n")
        if mode == getattr(self, "_cat_header_mode", None):
            return
        self._cat_header_mode = mode
        btns = getattr(self, "_cat_filter_btns", None)
        btn_list = list(btns.values()) if isinstance(btns, dict) else list(btns or [])
        pill_w = 50 if very_compact else (60 if compact else 74)
        pill_font = 10 if compact else 11
        for b in btn_list:
            try:
                if b.winfo_exists():
                    b.configure(width=pill_w, font=ctk.CTkFont("Segoe UI", pill_font, "bold"))
            except Exception:
                pass
        sort_menu = getattr(self, "cat_sort_menu", None)
        if sort_menu is not None and sort_menu.winfo_exists():
            try:
                sort_menu.configure(width=118 if compact else 142)
            except Exception:
                pass
            # Hide the "Ordina per:" caption when space is tight
            try:
                for sib in sort_menu.master.winfo_children():
                    if isinstance(sib, ctk.CTkLabel) and str(sib.cget("text")).strip().startswith("Ordina"):
                        if compact and sib.winfo_manager():
                            sib._twx_pack_info = sib.pack_info()
                            sib.pack_forget()
                        elif not compact and not sib.winfo_manager():
                            info = getattr(sib, "_twx_pack_info", None) or {"side": "right", "padx": 4}
                            info = {k: v for k, v in info.items() if k != "in"}
                            sib.pack(after=sort_menu, **info)
            except Exception:
                pass
        entry = getattr(self, "cat_search_entry", None)
        if entry is not None and entry.winfo_exists():
            try:
                entry.configure(width=130 if very_compact else (160 if compact else 195))
            except Exception:
                pass
    except Exception:
        pass


def _cat_on_categories_frame_configure(self, e=None):
    """Recompute category grid columns from the real visible width (1..7 cols), so cards never get clipped."""
    try:
        cf = getattr(self, "categories_frame", None)
        if cf is None or not cf.winfo_exists():
            return
        _cat_adapt_header(self, int(cf.winfo_width() or 0))
        avail = _visible_scroll_width(getattr(self, "cat_grid_scroll", None), cf)
        if avail < 60:
            return
        new_cols = max(1, min(7, avail // _CAT_CARD_SLOT_W))
        if new_cols != getattr(self, "_cat_grid_cols", None):
            self._cat_grid_cols = new_cols
            job = getattr(self, "_cat_resize_after", None)
            if job is not None:
                try:
                    self.after_cancel(job)
                except Exception:
                    pass
            self._cat_resize_after = self.after(60, self._render_categories_grid)
    except Exception:
        pass


def _cat_on_search_frame_configure(self, e=None):
    """Recompute search/category-streams grid columns from the visible width (1..3 cols)."""
    try:
        sf = getattr(self, "search_frame", None)
        if sf is None or not sf.winfo_exists():
            return
        avail = _visible_scroll_width(getattr(self, "search_grid_scroll", None), sf)
        if avail < 60:
            return
        new_cols = max(1, min(3, avail // _SEARCH_CARD_SLOT_W))
        if new_cols != getattr(self, "_search_grid_cols", None):
            self._search_grid_cols = new_cols
            job = getattr(self, "_search_resize_after", None)
            if job is not None:
                try:
                    self.after_cancel(job)
                except Exception:
                    pass
            self._search_resize_after = self.after(60, self._render_search_grid)
    except Exception:
        pass


def _install_responsive_grid_binds(app):
    """Also listen to the scroll canvases (their width changes when sidebars/chat toggle)."""
    for scroll_name, handler in (
        ("cat_grid_scroll", app._on_categories_frame_configure),
        ("search_grid_scroll", app._on_search_frame_configure),
    ):
        try:
            sc = getattr(app, scroll_name, None)
            cnv = getattr(sc, "_parent_canvas", None)
            if cnv is not None and cnv.winfo_exists() and not getattr(cnv, "_twx_resp_bound", False):
                cnv.bind("<Configure>", lambda _e, h=handler: h(), add="+")
                cnv._twx_resp_bound = True
        except Exception:
            pass


def _redesigned_update_drops_badge_ui(self, *args, **kwargs):
    """Aggiorna in sicurezza il badge Drops senza mai sollevare TclError su shield_badge non packato.
    Impedisce che _orig_start_live_stream / _orig_apply_stream_ready abortiscano prima di _play_url!"""
    try:
        if not getattr(self, "app_running", True):
            return
        badge = getattr(self, "drops_live_badge", None)
        if badge is None or not badge.winfo_exists():
            return
        badge_wrap = getattr(badge, "_shadow_wrap", badge)
        force_hide = bool(args and args[0] is False)
        if force_hide:
            eligible, active_drop = False, None
        else:
            eligible, active_drop = self._is_current_stream_drop_eligible()
        if not eligible:
            if badge_wrap.winfo_manager():
                badge_wrap.pack_forget()
            return
        if isinstance(active_drop, dict) and active_drop:
            req_m = max(1, int(active_drop.get("required_min", 1) or 1))
            cur_m = int(active_drop.get("current_min", 0) or 0)
            pct = min(100, int(round((cur_m * 100.0) / req_m)))
            badge.configure(text=f" Drops Attivi • {pct}%")
        else:
            badge.configure(text=" Drops Attivi")
        if not badge_wrap.winfo_manager():
            sb = getattr(self, "shield_badge", None)
            if sb is not None and sb.winfo_exists() and sb.winfo_manager() == "pack":
                badge_wrap.pack(side="right", padx=4, after=sb)
            else:
                badge_wrap.pack(side="right", padx=4)
    except Exception:
        pass
    try:
        if hasattr(self, "_sync_header_drops_indicator"):
            self._sync_header_drops_indicator()
        from .home_view import schedule_home_refresh
        schedule_home_refresh(self, delay_ms=220)
    except Exception:
        pass
