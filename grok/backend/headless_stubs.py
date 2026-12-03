"""Stub headless sicuri per moduli vendor legacy che importano vlc/tkinter/customtkinter a top-level.

SCENA usa Electron (<video> + hls.js) per UI e riproduzione: VLC e Tkinter non sono mai usati a runtime.
"""

from __future__ import annotations

import importlib.util
import sys
import types
from typing import Any


class _DummyAttr:
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        pass

    def __call__(self, *args: Any, **kwargs: Any) -> "_DummyAttr":
        return _DummyAttr()

    def __getattr__(self, name: str) -> "_DummyAttr":
        if name.startswith("__") and name.endswith("__"):
            raise AttributeError(name)
        return _DummyAttr()

    def __bool__(self) -> bool:
        return False


def _make_stub_module(name: str, is_pkg: bool = False) -> types.ModuleType:
    mod = types.ModuleType(name)
    if is_pkg:
        mod.__path__ = []  # type: ignore[attr-defined]
    mod.__getattr__ = lambda attr: _DummyAttr()  # type: ignore[attr-defined]
    return mod


def install_headless_stubs() -> None:
    """Installa stub sicuri per vlc, tkinter e customtkinter se assenti o se manca libvlc.dll."""
    # 1) vlc: può esistere il pacchetto python-vlc ma fallire con OSError su PC senza libvlc.dll
    if "vlc" not in sys.modules:
        try:
            import vlc  # type: ignore  # noqa: F401
        except Exception:
            sys.modules["vlc"] = _make_stub_module("vlc")

    # 2) tkinter & sotto-moduli (esclusi dal Core PyInstaller in Fase 1)
    for tk_name in (
        "tkinter",
        "tkinter.font",
        "tkinter.messagebox",
        "tkinter.filedialog",
        "tkinter.colorchooser",
        "tkinter.ttk",
    ):
        if tk_name not in sys.modules:
            try:
                if importlib.util.find_spec(tk_name) is None:
                    sys.modules[tk_name] = _make_stub_module(tk_name, is_pkg=(tk_name == "tkinter"))
            except Exception:
                sys.modules[tk_name] = _make_stub_module(tk_name, is_pkg=(tk_name == "tkinter"))

    # 3) customtkinter (escluso dal Core PyInstaller in Fase 1)
    if "customtkinter" not in sys.modules:
        try:
            if importlib.util.find_spec("customtkinter") is None:
                ctk_mod = _make_stub_module("customtkinter", is_pkg=True)
                for cls_name in ("CTk", "CTkFrame", "CTkToplevel", "CTkLabel", "CTkButton", "CTkScrollableFrame"):
                    # Sottoclasse distinta per evitare che monkey-patch di un widget muti _DummyAttr.__init__
                    sub_cls = type(cls_name, (_DummyAttr,), {})
                    setattr(ctk_mod, cls_name, sub_cls)
                sys.modules["customtkinter"] = ctk_mod
        except Exception:
            sys.modules["customtkinter"] = _make_stub_module("customtkinter", is_pkg=True)

    # 4) PIL.ImageTk (importato a top-level da emote_engine / vazn_gui, ma non usato da SCENA)
    if "PIL.ImageTk" not in sys.modules:
        try:
            import PIL.ImageTk  # type: ignore  # noqa: F401
        except Exception:
            sys.modules["PIL.ImageTk"] = _make_stub_module("PIL.ImageTk")
