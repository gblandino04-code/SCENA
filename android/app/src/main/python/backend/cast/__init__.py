"""Pacchetto provider di trasmissione SCENA (Chromecast, Firestick, TV DLNA).

Chromecast e Firestick restano implementati in `backend/cast_manager.py` / `backend/firestick_cast.py`
(non modificati nel comportamento) e qui sono esposti tramite adapter sottili (`adapters.py`).
"""

from .provider import CastError, CastProvider, Capabilities, NotSupported, make_state

__all__ = ["CastError", "CastProvider", "Capabilities", "NotSupported", "make_state"]
