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

    # 4) PIL / Pillow (importato a top-level da emote_engine / vazn_gui / xtra_gui_core, ma non usato da SCENA headless/mobile)
    if "PIL" not in sys.modules:
        try:
            import PIL  # type: ignore  # noqa: F401
        except Exception:
            pil_pkg = _make_stub_module("PIL", is_pkg=True)
            sys.modules["PIL"] = pil_pkg
            for sub in ("Image", "ImageTk", "ImageDraw", "ImageFilter", "ImageSequence"):
                full = f"PIL.{sub}"
                sub_mod = _make_stub_module(full)
                setattr(pil_pkg, sub, sub_mod)
                sys.modules[full] = sub_mod

    if "PIL.ImageTk" not in sys.modules:
        try:
            import PIL.ImageTk  # type: ignore  # noqa: F401
        except Exception:
            imgtk_mod = _make_stub_module("PIL.ImageTk")
            sys.modules["PIL.ImageTk"] = imgtk_mod
            if "PIL" in sys.modules:
                try:
                    setattr(sys.modules["PIL"], "ImageTk", imgtk_mod)
                except Exception:
                    pass

    # 5) winreg (importato da moduli Windows legacy su Linux/Android)
    if "winreg" not in sys.modules:
        try:
            import winreg  # type: ignore  # noqa: F401
        except Exception:
            sys.modules["winreg"] = _make_stub_module("winreg")

    # 6) Cryptodome / Crypto AES shim su cryptography (usato da Sport/VAZN su Android senza wheel pycryptodomex)
    if "Cryptodome.Cipher.AES" not in sys.modules:
        try:
            import Cryptodome.Cipher.AES  # type: ignore  # noqa: F401
        except Exception:
            _install_cryptodome_aes_shim()


def _install_cryptodome_aes_shim() -> None:
    """Espone Cryptodome.Cipher.AES e Crypto.Cipher.AES usando cryptography oppure fallback Python puro (iOS)."""
    _has_crypto_c = False
    try:
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
        _has_crypto_c = True
    except Exception:
        from .pure_crypto import PureAESCipher

    class _AESCipherWrapper:
        def __init__(self, key: bytes, mode: int, iv: bytes | None = None) -> None:
            if _has_crypto_c:
                if mode == 2:  # MODE_CBC
                    if iv is None:
                        raise ValueError("AES MODE_CBC richiede iv")
                    m = modes.CBC(bytes(iv))
                elif mode == 1:  # MODE_ECB
                    m = modes.ECB()
                else:
                    raise NotImplementedError(f"Modalità AES shim non supportata: {mode}")
                self._cipher = Cipher(algorithms.AES(bytes(key)), m)
                self._pure = None
            else:
                self._cipher = None
                self._pure = PureAESCipher(bytes(key), mode, iv=bytes(iv) if iv is not None else None)

        def encrypt(self, data: bytes) -> bytes:
            if self._pure is not None:
                return self._pure.encrypt(data)
            enc = self._cipher.encryptor()
            return enc.update(bytes(data)) + enc.finalize()

        def decrypt(self, data: bytes) -> bytes:
            if self._pure is not None:
                return self._pure.decrypt(data)
            dec = self._cipher.decryptor()
            return dec.update(bytes(data)) + dec.finalize()

    def _aes_new(key: bytes, mode: int, *args: Any, **kwargs: Any) -> _AESCipherWrapper:
        iv = kwargs.get("iv", kwargs.get("IV"))
        if iv is None and args:
            iv = args[0]
        return _AESCipherWrapper(key, mode, iv=iv)

    for root_name in ("Cryptodome", "Crypto"):
        root_mod = sys.modules.get(root_name) or types.ModuleType(root_name)
        root_mod.__path__ = []  # type: ignore[attr-defined]
        cipher_name = f"{root_name}.Cipher"
        cipher_mod = sys.modules.get(cipher_name) or types.ModuleType(cipher_name)
        cipher_mod.__path__ = []  # type: ignore[attr-defined]
        aes_name = f"{root_name}.Cipher.AES"
        aes_mod = types.ModuleType(aes_name)
        aes_mod.MODE_ECB = 1  # type: ignore[attr-defined]
        aes_mod.MODE_CBC = 2  # type: ignore[attr-defined]
        aes_mod.block_size = 16  # type: ignore[attr-defined]
        aes_mod.new = _aes_new  # type: ignore[attr-defined]
        setattr(cipher_mod, "AES", aes_mod)
        setattr(root_mod, "Cipher", cipher_mod)
        sys.modules[root_name] = root_mod
        sys.modules[cipher_name] = cipher_mod
        sys.modules[aes_name] = aes_mod
