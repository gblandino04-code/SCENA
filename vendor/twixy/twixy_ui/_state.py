"""Stato condiviso e riferimenti originali di xtra_gui_core per i moduli twixy_ui."""

import threading
from types import SimpleNamespace

core = None
App = None
tk_color = None
orig = SimpleNamespace()

OVERLAY_HIT_SQ = 104
ACTIVE_TURBO_LEVEL = 0
DVR_PREFETCH_LOCK = threading.Lock()
DVR_ACTIVE_PREFETCH_URLS = set()
