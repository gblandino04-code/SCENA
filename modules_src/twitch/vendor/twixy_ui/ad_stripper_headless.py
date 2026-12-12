"""Bootstrap headless del proxy anti-ad e fetcher live di Twixy su xtra_gui_core."""

from __future__ import annotations

import threading
from typing import Any

try:
    from . import _state
except ImportError:
    _state = getattr(_scena_load_local_rel('__init__'), '_state')
try:
    from .ad_stripper_dvr import (
    _install_resilient_dns_cache,
    _is_slot_cloudfront_live,
    _pop_slot_soft_reopen,
    _redesigned_ad_dl_file,
    _redesigned_ad_ingest_live,
    _redesigned_ad_init,
    _redesigned_ad_parse_segs,
    _redesigned_ad_poller_loop,
    _redesigned_ad_set_live_delay_ms,
    _redesigned_ad_set_slot_paused,
    _redesigned_ad_start_server,
    _redesigned_fetch_and_strip_ads,
    _redesigned_get_live_dvr_stats,
    _redesigned_get_vod_proxy_stats,
    _redesigned_prewarm_slot,
    _redesigned_set_target_stream,
    _redesigned_try_fetch_playlist,
    _xtra_absolutize_and_filter_m3u8,
    _xtra_fetch_via_gql_usher,
    _xtra_fetch_via_stream_proxy,
    _xtra_get_live_stream_qualities,
    _xtra_refresh_slot_urls,
    _xtra_trim_live_tail_segments,
    )
except ImportError:
    _scena_rel_mod = _scena_load_local_rel('ad_stripper_dvr')
    _install_resilient_dns_cache = getattr(_scena_rel_mod, '_install_resilient_dns_cache')
    _is_slot_cloudfront_live = getattr(_scena_rel_mod, '_is_slot_cloudfront_live')
    _pop_slot_soft_reopen = getattr(_scena_rel_mod, '_pop_slot_soft_reopen')
    _redesigned_ad_dl_file = getattr(_scena_rel_mod, '_redesigned_ad_dl_file')
    _redesigned_ad_ingest_live = getattr(_scena_rel_mod, '_redesigned_ad_ingest_live')
    _redesigned_ad_init = getattr(_scena_rel_mod, '_redesigned_ad_init')
    _redesigned_ad_parse_segs = getattr(_scena_rel_mod, '_redesigned_ad_parse_segs')
    _redesigned_ad_poller_loop = getattr(_scena_rel_mod, '_redesigned_ad_poller_loop')
    _redesigned_ad_set_live_delay_ms = getattr(_scena_rel_mod, '_redesigned_ad_set_live_delay_ms')
    _redesigned_ad_set_slot_paused = getattr(_scena_rel_mod, '_redesigned_ad_set_slot_paused')
    _redesigned_ad_start_server = getattr(_scena_rel_mod, '_redesigned_ad_start_server')
    _redesigned_fetch_and_strip_ads = getattr(_scena_rel_mod, '_redesigned_fetch_and_strip_ads')
    _redesigned_get_live_dvr_stats = getattr(_scena_rel_mod, '_redesigned_get_live_dvr_stats')
    _redesigned_get_vod_proxy_stats = getattr(_scena_rel_mod, '_redesigned_get_vod_proxy_stats')
    _redesigned_prewarm_slot = getattr(_scena_rel_mod, '_redesigned_prewarm_slot')
    _redesigned_set_target_stream = getattr(_scena_rel_mod, '_redesigned_set_target_stream')
    _redesigned_try_fetch_playlist = getattr(_scena_rel_mod, '_redesigned_try_fetch_playlist')
    _xtra_absolutize_and_filter_m3u8 = getattr(_scena_rel_mod, '_xtra_absolutize_and_filter_m3u8')
    _xtra_fetch_via_gql_usher = getattr(_scena_rel_mod, '_xtra_fetch_via_gql_usher')
    _xtra_fetch_via_stream_proxy = getattr(_scena_rel_mod, '_xtra_fetch_via_stream_proxy')
    _xtra_get_live_stream_qualities = getattr(_scena_rel_mod, '_xtra_get_live_stream_qualities')
    _xtra_refresh_slot_urls = getattr(_scena_rel_mod, '_xtra_refresh_slot_urls')
    _xtra_trim_live_tail_segments = getattr(_scena_rel_mod, '_xtra_trim_live_tail_segments')

_PATCH_LOCK = threading.Lock()


def apply_ad_stripper_headless(core: Any) -> bool:
    """Applica 1:1 i patch anti-ad/DVR/Usher/CloudFront di Twixy sopra xtra_gui_core in headless."""
    if core is None:
        return False
    with _PATCH_LOCK:
        if getattr(core, "_scena_ad_stripper_patched", False):
            return True

        ad_cls = getattr(core, "AdStripperHLSServer", None)
        eng_cls = getattr(core, "TwixyEngine", None)
        if ad_cls is None or eng_cls is None:
            return False

        _state.core = core
        orig = _state.orig

        if not hasattr(orig, "_orig_ad_init"):
            orig._orig_ad_parse_segs = ad_cls.parse_m3u8_segments
            orig._orig_ad_set_live_delay_ms = ad_cls.set_live_delay_ms
            orig._orig_ad_init = ad_cls.__init__
            orig._orig_ad_start_server = ad_cls._start_server
            orig._orig_ad_ingest_live = ad_cls._ingest_live_playlist
            orig._orig_ad_poller_loop = ad_cls._live_clip_poller_loop
            orig._orig_ad_set_paused = ad_cls.set_slot_paused
            orig._orig_set_target_stream = ad_cls.set_target_stream
            orig._orig_fetch_and_strip_ads = ad_cls.fetch_and_strip_ads
            orig._orig_try_fetch_playlist = ad_cls._try_fetch_playlist
            orig._orig_trim_live_tail = ad_cls._trim_live_tail_segments
            orig._orig_abs_filter_m3u8 = ad_cls._absolutize_and_filter_m3u8
            orig._orig_ad_dl_file = ad_cls._download_url_to_file

            orig._orig_fetch_xtra_proxy = eng_cls._fetch_via_xtra_stream_proxy
            orig._orig_fetch_xtra_gql = eng_cls._fetch_via_xtra_gql_usher
            orig._orig_get_live_qualities = eng_cls.get_live_stream_qualities

        ad_cls.MAX_LIVE_BUFFER_SEC = 1800.0
        ad_cls.__init__ = _redesigned_ad_init
        ad_cls.parse_m3u8_segments = staticmethod(_redesigned_ad_parse_segs)
        ad_cls.set_live_delay_ms = _redesigned_ad_set_live_delay_ms
        ad_cls._download_url_to_file = _redesigned_ad_dl_file
        ad_cls._start_server = _redesigned_ad_start_server
        ad_cls._ingest_live_playlist = _redesigned_ad_ingest_live
        ad_cls._live_clip_poller_loop = _redesigned_ad_poller_loop
        ad_cls.set_slot_paused = _redesigned_ad_set_slot_paused
        ad_cls.get_live_dvr_stats = _redesigned_get_live_dvr_stats
        ad_cls.get_vod_proxy_stats = _redesigned_get_vod_proxy_stats
        ad_cls._trim_live_tail_segments = staticmethod(_xtra_trim_live_tail_segments)
        ad_cls._absolutize_and_filter_m3u8 = staticmethod(_xtra_absolutize_and_filter_m3u8)
        ad_cls.set_target_stream = _redesigned_set_target_stream
        ad_cls._try_fetch_playlist = _redesigned_try_fetch_playlist
        ad_cls.fetch_and_strip_ads = _redesigned_fetch_and_strip_ads
        ad_cls.is_slot_cloudfront_live = _is_slot_cloudfront_live
        ad_cls.pop_slot_soft_reopen = _pop_slot_soft_reopen
        ad_cls.prewarm_slot = _redesigned_prewarm_slot

        eng_cls._fetch_via_xtra_stream_proxy = _xtra_fetch_via_stream_proxy
        eng_cls._fetch_via_xtra_gql_usher = _xtra_fetch_via_gql_usher
        eng_cls.refresh_slot_urls = _xtra_refresh_slot_urls
        eng_cls.get_live_stream_qualities = _xtra_get_live_stream_qualities

        try:
            _install_resilient_dns_cache()
        except Exception:
            pass

        core._scena_ad_stripper_patched = True
        return True
