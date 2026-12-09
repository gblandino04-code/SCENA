"""Entrypoint modulo Store SCENA per Manga — delega a backend.manga_service."""

from __future__ import annotations

from backend.manga_service import MangaService


def create_adapter(ctx=None):
    return MangaService()


create_module = create_adapter
