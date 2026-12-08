"""Entrypoint modulo Store SCENA per Manga — delega a backend.manga_service."""

from __future__ import annotations

from backend.manga_service import MangaService


def create_module(ctx=None):
    return MangaService()
