"""Contratto comune dei provider di trasmissione."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass
from typing import Any, Dict, List, Optional

STATUSES = ("idle", "loading", "playing", "paused", "error")


class CastError(RuntimeError):
    def __init__(self, message: str, code: str = "CAST_ERROR", retryable: bool = True) -> None:
        super().__init__(message)
        self.code = code
        self.retryable = retryable


class NotSupported(CastError):
    def __init__(self, message: str = "Operazione non supportata da questo dispositivo.") -> None:
        super().__init__(message, code="CAST_NOT_SUPPORTED", retryable=False)


@dataclass(frozen=True)
class Capabilities:
    supportsPlay: bool = False
    supportsPause: bool = False
    supportsSeek: bool = False
    supportsVolume: bool = False
    supportsMute: bool = False
    supportsStop: bool = True
    supportsState: bool = False

    def to_dict(self) -> Dict[str, bool]:
        return asdict(self)


def make_state(status: str = "idle", message: str = "", **extra: Any) -> Dict[str, Any]:
    st = status if status in STATUSES else "idle"
    out: Dict[str, Any] = {"status": st, "message": message}
    out.update(extra)
    return out


class CastProvider(ABC):
    id: str = ""
    name: str = ""
    subtitle: str = ""
    capabilities: Capabilities = Capabilities()

    def is_enabled(self) -> bool:
        from ..config import load_local_config

        try:
            flag = load_local_config().get(f"cast_provider_{self.id}_enabled")
        except Exception:
            flag = None
        return True if flag is None else bool(flag)

    def describe(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "subtitle": self.subtitle,
            "enabled": self.is_enabled(),
            "capabilities": self.capabilities.to_dict(),
        }

    @abstractmethod
    def discover_devices(self, timeout: float = 2.5) -> List[Dict[str, Any]]: ...

    @abstractmethod
    def connect(self, device: Dict[str, Any]) -> None: ...

    @abstractmethod
    def load(self, media: Dict[str, Any]) -> Dict[str, Any]: ...

    def play(self) -> None:
        raise NotSupported()

    def pause(self) -> None:
        raise NotSupported()

    def seek(self, position_sec: float) -> None:
        raise NotSupported()

    def set_volume(self, volume_pct: int) -> None:
        raise NotSupported()

    def set_mute(self, muted: bool) -> None:
        raise NotSupported()

    @abstractmethod
    def stop(self) -> None: ...

    @abstractmethod
    def get_state(self) -> Dict[str, Any]: ...

    def disconnect(self) -> None:
        self.stop()

    def current_device(self) -> Optional[Dict[str, Any]]:
        return None
