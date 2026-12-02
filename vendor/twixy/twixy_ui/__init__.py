"""
Pacchetto UI & Live DVR per Twixy (Blue Navy + glow viola scuro + Live DVR multi-click).

Organizza in moduli indipendenti i patch applicati sopra `xtra_gui_core.TwixyDesktopApp`,
`xtra_gui_core.AdStripperHLSServer` e `xtra_gui_core.TwixyEngine`.
"""

import atexit

from . import _state
from .anim import _redesigned_install_clean_scroll, install_global_ctk_smooth_scroll
from .irc_chat import _irc_run_resilient
from .ad_stripper_dvr import (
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
    _redesigned_set_target_stream,
    _redesigned_try_fetch_playlist,
    _xtra_absolutize_and_filter_m3u8,
    _xtra_fetch_via_gql_usher,
    _xtra_fetch_via_stream_proxy,
    _xtra_refresh_slot_urls,
    _xtra_get_live_stream_qualities,
    _xtra_trim_live_tail_segments,
)
from .canvas_cards import (
    _canvas_open_channel_points_dialog,
    _canvas_open_emote_picker,
    _redesigned_create_central_channel_card,
    _redesigned_create_central_media_card,
    _redesigned_create_single_cat_grid_card,
    _redesigned_switch_inapp_tab,
)
from .cards_follow import (
    _fetch_live_archive_sync,
    _is_channel_followed,
    _open_redesign_card_dots_menu,
    _perform_follow_toggle,
    _redesigned_create_single_channel_card,
    _redesigned_gql_post_with_uptime,
    _redesigned_node_to_channel_card,
    _redesigned_start_live_stream,
    _redesigned_start_vod_stream,
    _refresh_follow_state_async,
    _start_vod_chat_replay,
)
from .hype_train import (
    _redesigned_update_points_and_poll_ui,
    fetch_channel_polls_and_predictions_fast,
)
from .info_sheet import close_info_sheet, open_info_sheet, toggle_info_sheet
from .layout import (
    _apply_follow_btn_state,
    _attach_title_hover,
    _build_info_bar_widgets,
    _build_single_row_controls,
    _dismiss_all_tooltips,
    _info_open_vods_archive,
    _info_share_channel,
    _info_toggle_fav,
    _info_toggle_follow,
    _on_redesign_resize,
    _position_inapp_drawer,
    _redesigned_bind_tooltip,
    _redesigned_build_chat_sidebar,
    _redesigned_build_enterprise_ui,
    _redesigned_startup_phase_build_ui,
    _redesigned_build_splash_overlay,
    _redesigned_render_splash_frame,
    _redesigned_setup_cat_slot,
    _redesigned_build_inapp_menu_drawer,
    _redesigned_build_shadow_toolkit,
    _redesigned_close_account_bubble,
    _redesigned_close_emote_picker,
    _redesigned_close_inapp_menu,
    _redesigned_close_sidebar_popover,
    _redesigned_drain_ui_call_queue,
    _redesigned_open_account_bubble,
    _redesigned_on_root_click_bubble,
    _redesigned_open_card_context_menu,
    _redesigned_open_channel_points_dialog,
    _redesigned_open_clip_dialog,
    _redesigned_open_emote_picker,
    _redesigned_apply_theme,
    _redesigned_open_inapp_menu,
    _redesigned_open_sort_menu,
    _redesigned_open_tags_popover,
    _redesigned_render_categories_grid,
    _redesigned_render_channel_cards_locked,
    _redesigned_render_inapp_notif_tab,
    _redesigned_render_inapp_settings_tab,
    _redesigned_render_search_grid,
    _redesigned_render_vod_cards_locked,
    _redesigned_render_vods_grid,
    _redesigned_refresh_nav_tab_styles,
    _redesigned_set_center_stage_scene,
    _redesigned_show_unlocked_emote_dialog,
    _refit_info_title,
    _refresh_wallpaper_surfaces,
    _sync_info_bar_from_state,
    _toggle_player_extra_menu,
)
from .multiview import (
    _get_multiview_live_candidates,
    _hide_multiview_sidebar_menu,
    _launch_staged_multiview,
    _redesigned_add_channel_to_multiview,
    _redesigned_build_multiview_container,
    _redesigned_enter_multiview_mode,
    _redesigned_exit_multiview_mode,
    _redesigned_on_nav_tab_click,
    _redesigned_open_add_multiview_dialog,
    _redesigned_toggle_multiview_mode,
    _render_multiview_sidebar_menu,
    _show_multiview_sidebar_menu,
    _toggle_staged_multiview_channel,
)
from .drops_categories import (
    _cat_fetch_category_streams,
    _cat_load_categories_data,
    _cat_matches_filter,
    _cat_on_categories_frame_configure,
    _cat_on_search_frame_configure,
    _cat_open_categories_mode,
    _redesigned_update_drops_badge_ui,
    _cat_open_category_streams,
    _cat_render_categories_grid,
    _drops_background_worker,
    _drops_fetch_channel_live_context,
    _drops_fetch_inventory_and_campaigns,
    _drops_is_current_stream_drop_eligible,
    _drops_send_minute_watched_heartbeat,
)
from .tdm_miner import _tdm_render_inapp_drops_tab
from .player_dvr import (
    _apply_seek_relative_now,
    _cancel_seek_accum,
    _enter_live_archive_at,
    _enter_live_dvr_behind,
    _fallback_seek_earliest_local_dvr,
    _flush_seek_relative,
    _get_live_dvr_timing,
    _hide_behind_live_tooltip,
    _jump_to_live_edge,
    _kill_child_mpv_processes,
    _live_dvr_reset_state,
    _on_live_badge_click,
    _open_current_live_vod,
    _preview_seek_relative,
    _redesigned_apply_stream_ready,
    _redesigned_claim_drop_reward,
    _redesigned_get_effective_vod_total_seconds,
    _redesigned_layout_video_canvas,
    _redesigned_on_close,
    _redesigned_on_seek_drag,
    _redesigned_on_seek_press,
    _redesigned_on_seek_release,
    _redesigned_seek_relative,
    _redesigned_send_mpv_ipc,
    _redesigned_set_vod_seek,
    _redesigned_stop_all_engines,
    _redesigned_sync_live_time,
    _redesigned_sync_vod_time,
    _redesigned_toggle_chat,
    _redesigned_toggle_chat_in_fullscreen,
    _redesigned_toggle_fullscreen,
    _redesigned_toggle_pause,
    _redesigned_toggle_pip,
    _redesigned_toggle_theater_mode,
    _redesigned_update_top4,
    _refresh_viewers_30s,
    _restore_stage_layout,
    _show_behind_live_tooltip,
    _sync_active_player_volume,
    _update_live_badge_state,
    _video_only_layout,
)
from .player_hud import (
    _recover_live_soft,
    _redesigned_apply_vlc_media_delay_opts,
    _redesigned_bind_vlc_runtime,
    _redesigned_background_player_telemetry_worker,
    _redesigned_build_fullscreen_hud,
    _redesigned_build_vod_hover_hud,
    _redesigned_get_live_delay_ms,
    _redesigned_get_mpv_delay_args,
    _redesigned_hide_vod_hover_hud,
    _redesigned_is_vod_overlay_allowed,
    _redesigned_on_engine_changed,
    _redesigned_on_quality_changed,
    _redesigned_play_url,
    _redesigned_poll_mouse_and_pip_interaction,
    _redesigned_show_fullscreen_hud,
    _redesigned_show_vod_hover_hud,
)
from .splash_cosmic import (
    _redesigned_compose_splash_artwork,
    _redesigned_dismiss_splash_overlay,
    _redesigned_draw_splash_progress_fill,
    _redesigned_render_splash_frame as _cosmic_render_splash_frame,
    _redesigned_tick_splash_animation,
)
from .theme import (
    THEME,
    _apply_theme_constants,
    _redesigned_set_win_titlebar_theme,
    _redesigned_windows_set_titlebar_color,
)
from .gaming_mode import _apply_gaming_mode_layout, toggle_gaming_mode
from .watch_party import toggle_watch_party_panel


def _gm_guard_noop(orig_fn):
    def _wrapped(self, *args, **kwargs):
        if getattr(self, "is_gaming_mode", False):
            return None
        return orig_fn(self, *args, **kwargs)
    return _wrapped


def _gm_flush_chat_queue(self, *args, **kwargs):
    if getattr(self, "is_gaming_mode", False):
        if getattr(self, "app_running", True):
            try:
                self.after(1000, self._flush_chat_queue)
            except Exception:
                pass
        return None
    return _state.orig._orig_flush_chat_queue(self, *args, **kwargs)


def _capture_originals(core):
    """Salva i riferimenti originali dei metodi di `xtra_gui_core` prima dei patch."""
    app_cls = core.TwixyDesktopApp
    ad_cls = core.AdStripperHLSServer
    eng_cls = core.TwixyEngine
    orig = _state.orig

    orig._orig_apply_stream_ready = app_cls._apply_stream_ready
    orig._orig_start_live_stream = app_cls.start_live_stream
    orig._orig_start_vod_stream = app_cls.start_vod_stream
    orig._orig_toggle_chat = app_cls.toggle_chat
    orig._orig_toggle_theater = app_cls.toggle_theater_mode
    orig._orig_toggle_pip = app_cls.toggle_pip_mode
    orig._orig_toggle_fullscreen = app_cls.toggle_fullscreen
    orig._orig_set_vod_seek = app_cls._set_vod_seek_controls_visible
    orig._orig_seek_relative = app_cls.seek_relative
    orig._orig_toggle_pause = app_cls.toggle_pause
    orig._orig_sync_vod_time = app_cls._sync_vod_time_widgets
    orig._orig_get_effective_vod_total_seconds = app_cls._get_effective_vod_total_seconds
    orig._orig_on_seek_release = app_cls.on_seek_release
    orig._orig_update_top4 = app_cls._update_bottom_top4_categories
    orig._orig_claim_drop = eng_cls.claim_drop_reward
    orig._orig_stop_all_engines = getattr(app_cls, "_stop_all_engines", None)
    orig._orig_on_close = getattr(app_cls, "on_close", None)
    orig._orig_on_seek_drag = app_cls.on_seek_drag
    orig._orig_build_vod_hover_hud = app_cls._build_vod_hover_hud
    orig._orig_build_splash_overlay = getattr(app_cls, "_build_splash_overlay", None)
    orig._orig_render_splash_frame = getattr(app_cls, "_render_splash_frame", None)
    orig._orig_compose_splash_artwork = getattr(app_cls, "_compose_splash_artwork", None)
    orig._orig_draw_splash_progress_fill = getattr(app_cls, "_draw_splash_progress_fill", None)
    orig._orig_tick_splash_animation = getattr(app_cls, "_tick_splash_animation", None)
    orig._orig_dismiss_splash_overlay = getattr(app_cls, "_dismiss_splash_overlay", None)
    orig._orig_show_vod_hover_hud = app_cls._show_vod_hover_hud
    orig._orig_hide_vod_hover_hud = getattr(app_cls, "_hide_vod_hover_hud", None)
    orig._orig_is_vod_overlay_allowed = app_cls._is_vod_overlay_allowed
    orig._orig_build_fullscreen_hud = app_cls._build_fullscreen_hud
    orig._orig_show_fullscreen_hud = app_cls._show_fullscreen_hud
    orig._orig_sync_live_time_widgets = app_cls._sync_live_time_widgets
    orig._orig_bg_telemetry_worker = app_cls._background_player_telemetry_worker
    orig._orig_play_url = app_cls._play_url
    orig._orig_on_engine_changed = app_cls.on_engine_changed
    orig._orig_on_quality_changed = app_cls.on_quality_changed
    orig._orig_get_live_delay_ms = app_cls._get_live_delay_ms
    orig._orig_get_mpv_delay_args = app_cls._get_mpv_delay_args
    orig._orig_apply_vlc_media_delay_opts = app_cls._apply_vlc_media_delay_opts
    orig._orig_build_multiview_container = app_cls._build_multiview_container
    orig._orig_exit_multiview_mode = app_cls._exit_multiview_mode
    orig._orig_on_nav_tab_click = app_cls._on_nav_tab_click
    orig._orig_open_account_bubble = app_cls._open_account_bubble
    orig._orig_close_account_bubble = app_cls._close_account_bubble
    orig._orig_open_emote_picker_raw = app_cls.open_emote_picker
    orig._orig_open_emote_picker = _canvas_open_emote_picker
    orig._orig_close_emote_picker = app_cls.close_emote_picker
    orig._orig_open_sort_menu = app_cls._open_sort_menu
    orig._orig_open_tags_popover = app_cls._open_tags_popover
    orig._orig_open_card_context_menu = app_cls._open_card_context_menu
    orig._orig_close_sidebar_popover = app_cls._close_sidebar_popover
    orig._orig_open_channel_points_dialog_raw = app_cls.open_channel_points_dialog
    orig._orig_open_channel_points_dialog = _canvas_open_channel_points_dialog
    orig._orig_show_unlocked_emote_dialog = app_cls._show_unlocked_emote_dialog
    orig._orig_open_clip_dialog = app_cls.open_clip_dialog
    orig._orig_bind_tooltip = app_cls._bind_tooltip
    orig._orig_create_single_cat_grid_card = app_cls._create_single_cat_grid_card
    orig._orig_create_central_media_card = app_cls._create_central_media_card
    orig._orig_create_central_channel_card = app_cls._create_central_channel_card
    orig._orig_switch_inapp_tab = app_cls._switch_inapp_tab
    orig._orig_build_shadow_toolkit = app_cls._build_shadow_toolkit
    orig._orig_set_center_stage_scene = app_cls._set_center_stage_scene
    orig._orig_render_categories_grid = app_cls._render_categories_grid
    orig._orig_render_search_grid = app_cls._render_search_grid
    orig._orig_render_vods_grid = app_cls._render_vods_grid
    orig._orig_render_channel_cards_locked = app_cls._render_channel_cards_locked
    orig._orig_render_vod_cards_locked = app_cls._render_vod_cards_locked
    orig._orig_build_inapp_menu_drawer = app_cls._build_inapp_menu_drawer
    orig._orig_render_inapp_drops_tab = app_cls._render_inapp_drops_tab
    orig._orig_render_inapp_settings_tab = app_cls._render_inapp_settings_tab
    orig._orig_drain_ui_call_queue = app_cls._drain_ui_call_queue
    orig._orig_install_clean_scroll = getattr(app_cls, "_install_clean_scroll", None)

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
    orig._orig_bind_vlc_runtime = getattr(core, "bind_vlc_runtime", None)

    orig._orig_send_minute_watched_heartbeat = eng_cls.send_minute_watched_heartbeat
    orig._orig_fetch_channel_live_context = eng_cls.fetch_channel_live_context
    orig._orig_fetch_drops_inventory = eng_cls.fetch_drops_inventory_and_campaigns
    orig._orig_bg_drops_worker = app_cls._background_drops_and_points_worker
    orig._orig_is_current_stream_drop_eligible = app_cls._is_current_stream_drop_eligible
    orig._orig_fetch_category_streams = eng_cls.fetch_category_streams
    orig._orig_load_categories_data = app_cls._load_categories_data
    orig._orig_cat_matches_filter = app_cls._cat_matches_filter
    orig._orig_open_category_streams = app_cls._open_category_streams
    orig._orig_poll_mouse_and_pip_interaction = app_cls._poll_mouse_and_pip_interaction
    orig._orig_refresh_favorites = getattr(app_cls, "refresh_favorites", None)
    orig._orig_refresh_followed = getattr(app_cls, "refresh_followed", None)
    orig._orig_refresh_all_lists = getattr(app_cls, "refresh_all_lists", None)
    orig._orig_flush_chat_queue = getattr(app_cls, "_flush_chat_queue", None)
    orig._orig_toggle_chat_in_fullscreen = getattr(app_cls, "toggle_chat_in_fullscreen", None)
    orig._orig_apply_theme = getattr(app_cls, "apply_theme", None)
    orig._orig_set_win_titlebar_theme = getattr(core, "_set_win_titlebar_theme", None)
    orig._orig_windows_set_titlebar_color = getattr(app_cls, "_windows_set_titlebar_color", None)
    orig._orig_setup_cat_marquee = getattr(app_cls, "_setup_cat_marquee", None)
    orig._orig_update_points_and_poll_ui = getattr(app_cls, "_update_points_and_poll_ui", None)
    orig._orig_gql_post = getattr(eng_cls, "gql_post", None)
    orig._orig_node_to_channel_card = getattr(eng_cls, "_node_to_channel_card", None)
    orig._orig_fetch_polls_preds = getattr(eng_cls, "fetch_channel_polls_and_predictions", None)


def apply_ui_redesign(core):
    """Applica il redesign completo UI e il motore Live DVR su `xtra_gui_core`."""
    if getattr(core, "_ui_redesign_applied", False):
        return
    core._ui_redesign_applied = True

    _apply_theme_constants(core)
    _state.core = core
    _state.App = core.TwixyDesktopApp
    _state.tk_color = core._tk_color
    _capture_originals(core)

    atexit.register(_kill_child_mpv_processes, None)

    app_cls = core.TwixyDesktopApp
    ad_cls = core.AdStripperHLSServer
    eng_cls = core.TwixyEngine

    if hasattr(core, "_set_win_titlebar_theme"):
        core._set_win_titlebar_theme = _redesigned_set_win_titlebar_theme
    if hasattr(app_cls, "_windows_set_titlebar_color"):
        app_cls._windows_set_titlebar_color = _redesigned_windows_set_titlebar_color
    app_cls._setup_cat_marquee = _redesigned_setup_cat_slot
    app_cls._build_enterprise_ui = _redesigned_build_enterprise_ui
    app_cls._startup_phase_build_ui = _redesigned_startup_phase_build_ui
    app_cls._install_clean_scroll = _redesigned_install_clean_scroll
    if getattr(_state.orig, "_orig_build_splash_overlay", None) is not None:
        app_cls._build_splash_overlay = _redesigned_build_splash_overlay
    from .splash_anim import (
        _anim_dismiss_splash_overlay,
        _anim_draw_splash_progress_fill,
        _anim_render_splash_frame,
    )
    app_cls._compose_splash_artwork = _redesigned_compose_splash_artwork
    app_cls._render_splash_frame = _anim_render_splash_frame
    app_cls._draw_splash_progress_fill = _anim_draw_splash_progress_fill
    app_cls._tick_splash_animation = _redesigned_tick_splash_animation
    app_cls._dismiss_splash_overlay = _anim_dismiss_splash_overlay
    app_cls._build_chat_sidebar = _redesigned_build_chat_sidebar
    app_cls._build_shadow_toolkit = _redesigned_build_shadow_toolkit
    app_cls._set_center_stage_scene = _redesigned_set_center_stage_scene
    app_cls._render_categories_grid = _cat_render_categories_grid
    app_cls._load_categories_data = _cat_load_categories_data
    app_cls._open_categories_mode = _cat_open_categories_mode
    app_cls._cat_matches_filter = staticmethod(_cat_matches_filter)
    app_cls._open_category_streams = _cat_open_category_streams
    app_cls._on_categories_frame_configure = _cat_on_categories_frame_configure
    app_cls._on_search_frame_configure = _cat_on_search_frame_configure
    app_cls._render_search_grid = _redesigned_render_search_grid
    app_cls._render_vods_grid = _redesigned_render_vods_grid
    app_cls._render_channel_cards_locked = _redesigned_render_channel_cards_locked
    app_cls._render_vod_cards_locked = _redesigned_render_vod_cards_locked
    app_cls._build_inapp_menu_drawer = _redesigned_build_inapp_menu_drawer
    app_cls._render_inapp_drops_tab = _tdm_render_inapp_drops_tab
    app_cls._render_inapp_notif_tab = _redesigned_render_inapp_notif_tab
    app_cls._render_inapp_settings_tab = _redesigned_render_inapp_settings_tab
    app_cls._drain_ui_call_queue = _redesigned_drain_ui_call_queue
    app_cls._position_inapp_drawer = _position_inapp_drawer
    app_cls.open_inapp_menu = _redesigned_open_inapp_menu
    app_cls.close_inapp_menu = _redesigned_close_inapp_menu
    app_cls._open_account_bubble = _redesigned_open_account_bubble
    app_cls._close_account_bubble = _redesigned_close_account_bubble
    app_cls._on_root_click_bubble = _redesigned_on_root_click_bubble
    app_cls.open_emote_picker = _redesigned_open_emote_picker
    app_cls.close_emote_picker = _redesigned_close_emote_picker
    app_cls._open_sort_menu = _redesigned_open_sort_menu
    app_cls._open_tags_popover = _redesigned_open_tags_popover
    app_cls._open_card_context_menu = _redesigned_open_card_context_menu
    app_cls._close_sidebar_popover = _redesigned_close_sidebar_popover
    app_cls.open_channel_points_dialog = _redesigned_open_channel_points_dialog
    app_cls._show_unlocked_emote_dialog = _redesigned_show_unlocked_emote_dialog
    app_cls.open_clip_dialog = _redesigned_open_clip_dialog
    app_cls.apply_theme = _redesigned_apply_theme
    app_cls._dismiss_all_tooltips = _dismiss_all_tooltips
    app_cls.open_info_sheet = open_info_sheet
    app_cls.close_info_sheet = close_info_sheet
    app_cls.toggle_info_sheet = toggle_info_sheet
    app_cls._bind_tooltip = _redesigned_bind_tooltip
    app_cls._build_single_row_controls = _build_single_row_controls
    app_cls._build_info_bar_widgets = _build_info_bar_widgets
    app_cls._info_open_vods_archive = _info_open_vods_archive
    app_cls._info_toggle_fav = _info_toggle_fav
    app_cls._info_share_channel = _info_share_channel
    app_cls._sync_info_bar_from_state = _sync_info_bar_from_state
    app_cls._toggle_player_extra_menu = _toggle_player_extra_menu
    app_cls._on_redesign_resize = _on_redesign_resize
    app_cls._create_single_channel_card = _redesigned_create_single_channel_card
    app_cls._create_single_cat_grid_card = _redesigned_create_single_cat_grid_card
    app_cls._create_central_media_card = _redesigned_create_central_media_card
    app_cls._create_central_channel_card = _redesigned_create_central_channel_card
    app_cls._switch_inapp_tab = _redesigned_switch_inapp_tab
    app_cls._is_channel_followed = _is_channel_followed
    app_cls._refresh_follow_state_async = _refresh_follow_state_async
    app_cls._apply_follow_btn_state = _apply_follow_btn_state
    app_cls._info_toggle_follow = _info_toggle_follow
    app_cls._attach_title_hover = _attach_title_hover
    app_cls._refit_info_title = _refit_info_title
    app_cls._restore_stage_layout = _restore_stage_layout
    app_cls._video_only_layout = _video_only_layout
    app_cls.toggle_fullscreen = _redesigned_toggle_fullscreen
    app_cls._perform_follow_toggle = _perform_follow_toggle
    app_cls._open_redesign_card_dots_menu = _open_redesign_card_dots_menu

    app_cls.start_live_stream = _redesigned_start_live_stream
    app_cls.start_vod_stream = _redesigned_start_vod_stream
    app_cls._fetch_live_archive_sync = _fetch_live_archive_sync
    app_cls._enter_live_archive_at = _enter_live_archive_at
    app_cls._enter_live_dvr_behind = _enter_live_dvr_behind
    app_cls._fallback_seek_earliest_local_dvr = _fallback_seek_earliest_local_dvr
    app_cls._start_vod_chat_replay = _start_vod_chat_replay
    app_cls._live_dvr_reset_state = _live_dvr_reset_state
    app_cls._get_live_dvr_timing = _get_live_dvr_timing
    app_cls._update_live_badge_state = _update_live_badge_state
    app_cls._show_behind_live_tooltip = _show_behind_live_tooltip
    app_cls._hide_behind_live_tooltip = _hide_behind_live_tooltip
    app_cls._on_live_badge_click = _on_live_badge_click
    app_cls._open_current_live_vod = _open_current_live_vod
    app_cls._jump_to_live_edge = _jump_to_live_edge
    app_cls._set_vod_seek_controls_visible = _redesigned_set_vod_seek
    app_cls._sync_live_time_widgets = _redesigned_sync_live_time
    app_cls._sync_vod_time_widgets = _redesigned_sync_vod_time
    app_cls._get_effective_vod_total_seconds = _redesigned_get_effective_vod_total_seconds
    app_cls._refresh_wallpaper_surfaces = _refresh_wallpaper_surfaces
    app_cls._refresh_nav_tab_styles = _redesigned_refresh_nav_tab_styles
    app_cls._cancel_seek_accum = _cancel_seek_accum
    app_cls._preview_seek_relative = _preview_seek_relative
    app_cls._flush_seek_relative = _flush_seek_relative
    app_cls._apply_seek_relative_now = _apply_seek_relative_now
    app_cls.seek_relative = _redesigned_seek_relative
    app_cls.toggle_pause = _redesigned_toggle_pause
    app_cls._on_seek_press = _redesigned_on_seek_press
    app_cls.on_seek_drag = _redesigned_on_seek_drag
    app_cls.on_seek_release = _redesigned_on_seek_release
    app_cls._build_vod_hover_hud = _redesigned_build_vod_hover_hud
    app_cls._show_vod_hover_hud = _redesigned_show_vod_hover_hud
    if getattr(_state.orig, "_orig_hide_vod_hover_hud", None) is not None:
        app_cls._hide_vod_hover_hud = _redesigned_hide_vod_hover_hud
    app_cls._is_vod_overlay_allowed = _redesigned_is_vod_overlay_allowed
    app_cls._build_fullscreen_hud = _redesigned_build_fullscreen_hud
    app_cls._show_fullscreen_hud = _redesigned_show_fullscreen_hud
    app_cls._recover_live_soft = _recover_live_soft
    app_cls._get_live_delay_ms = _redesigned_get_live_delay_ms
    app_cls._background_player_telemetry_worker = _redesigned_background_player_telemetry_worker
    app_cls._play_url = _redesigned_play_url
    app_cls.on_engine_changed = _redesigned_on_engine_changed
    app_cls.on_quality_changed = _redesigned_on_quality_changed
    app_cls.toggle_pip_mode = _redesigned_toggle_pip
    app_cls._apply_stream_ready = _redesigned_apply_stream_ready
    app_cls.toggle_chat = _redesigned_toggle_chat
    app_cls.toggle_theater_mode = _redesigned_toggle_theater_mode
    app_cls.toggle_gaming_mode = toggle_gaming_mode
    app_cls._apply_gaming_mode_layout = _apply_gaming_mode_layout
    app_cls.toggle_watch_party = toggle_watch_party_panel
    if getattr(_state.orig, "_orig_refresh_favorites", None) is not None:
        app_cls.refresh_favorites = _gm_guard_noop(_state.orig._orig_refresh_favorites)
    if getattr(_state.orig, "_orig_refresh_followed", None) is not None:
        app_cls.refresh_followed = _gm_guard_noop(_state.orig._orig_refresh_followed)
    if getattr(_state.orig, "_orig_refresh_all_lists", None) is not None:
        app_cls.refresh_all_lists = _gm_guard_noop(_state.orig._orig_refresh_all_lists)
    if getattr(_state.orig, "_orig_toggle_chat_in_fullscreen", None) is not None:
        app_cls.toggle_chat_in_fullscreen = _gm_guard_noop(_redesigned_toggle_chat_in_fullscreen)
    if getattr(_state.orig, "_orig_flush_chat_queue", None) is not None:
        app_cls._flush_chat_queue = _gm_flush_chat_queue
    app_cls._update_bottom_top4_categories = _redesigned_update_top4
    app_cls._refresh_viewers_30s = _refresh_viewers_30s
    app_cls._send_mpv_ipc = _redesigned_send_mpv_ipc
    app_cls._sync_active_player_volume = _sync_active_player_volume
    app_cls._stop_all_engines = _redesigned_stop_all_engines
    app_cls._layout_video_canvas = _redesigned_layout_video_canvas
    app_cls.on_close = _redesigned_on_close
    app_cls._get_mpv_delay_args = _redesigned_get_mpv_delay_args
    app_cls._apply_vlc_media_delay_opts = _redesigned_apply_vlc_media_delay_opts
    app_cls._poll_mouse_and_pip_interaction = _redesigned_poll_mouse_and_pip_interaction
    app_cls._background_drops_and_points_worker = _drops_background_worker
    app_cls._is_current_stream_drop_eligible = _drops_is_current_stream_drop_eligible
    app_cls._update_drops_badge_ui = _redesigned_update_drops_badge_ui
    app_cls._update_points_and_poll_ui = _redesigned_update_points_and_poll_ui

    app_cls._get_multiview_live_candidates = _get_multiview_live_candidates
    app_cls._show_multiview_sidebar_menu = _show_multiview_sidebar_menu
    app_cls._hide_multiview_sidebar_menu = _hide_multiview_sidebar_menu
    app_cls._toggle_staged_multiview_channel = _toggle_staged_multiview_channel
    app_cls._launch_staged_multiview = _launch_staged_multiview
    app_cls._render_multiview_sidebar_menu = _render_multiview_sidebar_menu
    app_cls._build_multiview_container = _redesigned_build_multiview_container
    app_cls._open_add_multiview_dialog = _redesigned_open_add_multiview_dialog
    app_cls._enter_multiview_mode = _redesigned_enter_multiview_mode
    app_cls.add_channel_to_multiview = _redesigned_add_channel_to_multiview
    app_cls._exit_multiview_mode = _redesigned_exit_multiview_mode
    app_cls.toggle_multiview_mode = _redesigned_toggle_multiview_mode
    app_cls._on_nav_tab_click = _redesigned_on_nav_tab_click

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

    eng_cls._fetch_via_xtra_stream_proxy = _xtra_fetch_via_stream_proxy
    eng_cls._fetch_via_xtra_gql_usher = _xtra_fetch_via_gql_usher
    eng_cls.refresh_slot_urls = _xtra_refresh_slot_urls
    if hasattr(core, "bind_vlc_runtime"):
        core.bind_vlc_runtime = _redesigned_bind_vlc_runtime
    eng_cls.get_live_stream_qualities = _xtra_get_live_stream_qualities
    eng_cls.claim_drop_reward = _redesigned_claim_drop_reward
    eng_cls.send_minute_watched_heartbeat = _drops_send_minute_watched_heartbeat
    eng_cls.fetch_channel_live_context = _drops_fetch_channel_live_context
    eng_cls.fetch_drops_inventory_and_campaigns = _drops_fetch_inventory_and_campaigns
    eng_cls.fetch_category_streams = _cat_fetch_category_streams
    eng_cls.fetch_channel_polls_and_predictions = fetch_channel_polls_and_predictions_fast
    if getattr(_state.orig, "_orig_gql_post", None) is not None:
        eng_cls.gql_post = _redesigned_gql_post_with_uptime
    if getattr(_state.orig, "_orig_node_to_channel_card", None) is not None:
        eng_cls._node_to_channel_card = staticmethod(_redesigned_node_to_channel_card)
    if hasattr(core, "TwitchIRCChat"):
        core.TwitchIRCChat._run = _irc_run_resilient
    install_global_ctk_smooth_scroll()
