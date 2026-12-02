"""Provider priority registry with automatic fallback, fuzzy linking, and resilience."""

from __future__ import annotations

import os
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from .cache_cb import CircuitBreaker, MatchDataCache, ProviderRateLimiter, call_with_resilience
from .matcher import MatchMappingStore, detect_alt_sport_subtype
from .models import MatchEvent, MatchStats, SportDataProvider
from .providers.api_football import ApiFootballProvider
from .providers.api_sports import ApiSportsProvider
from .providers.cricket import CricketDataProvider, SportmonksCricketProvider
from .providers.darts import DartsProvider
from .providers.espn import EspnProvider
from .providers.fctv_provider import FctvProvider
from .providers.lichess_chess import LichessBroadcastProvider
from .providers.mlb import MlbStatsProvider
from .providers.nhl import NhlProvider
from .providers.openf1 import OpenF1Provider
from .providers.padel import PremierPadelProvider
from .providers.racing import TheRacingApiProvider
from .providers.sofascore import SofascoreProvider
from .providers.stubs import StubSportProvider
from .providers.tennis import SportradarTennisProvider


class ProviderRegistry:
    """Orchestrates providers per sport in strict priority order with server-side caching."""

    def __init__(
        self,
        cache_dir: str,
        fctv_engine: Any = None,
        config: Optional[Dict[str, Any]] = None,
    ) -> None:
        self.cache_dir = cache_dir
        os.makedirs(cache_dir, exist_ok=True)
        self.cache = MatchDataCache(cache_dir)
        self.mapping_store = MatchMappingStore(os.path.join(cache_dir, "match_mappings.json"))
        self.config: Dict[str, Any] = dict(config or {})

        self.providers: Dict[str, SportDataProvider] = {}
        self.limiters: Dict[str, ProviderRateLimiter] = {}
        self.breakers: Dict[str, CircuitBreaker] = {}
        self.chains: Dict[str, List[str]] = {}

        self.register_provider(FctvProvider(engine=fctv_engine), min_interval=0.2, max_per_min=90)
        self.register_provider(ApiFootballProvider(), min_interval=0.8, max_per_min=25)
        self.register_provider(SofascoreProvider(), min_interval=1.0, max_per_min=25)
        self.register_provider(ApiSportsProvider(), min_interval=0.8, max_per_min=25)
        self.register_provider(EspnProvider(), min_interval=0.5, max_per_min=45)
        self.register_provider(NhlProvider(), min_interval=0.4, max_per_min=50)
        self.register_provider(MlbStatsProvider(), min_interval=0.4, max_per_min=50)
        self.register_provider(OpenF1Provider(), min_interval=0.6, max_per_min=40)
        self.register_provider(SportmonksCricketProvider(), min_interval=0.8, max_per_min=30)
        self.register_provider(CricketDataProvider(), min_interval=0.8, max_per_min=30)
        self.register_provider(SportradarTennisProvider(), min_interval=1.0, max_per_min=25)
        self.register_provider(DartsProvider(), min_interval=0.8, max_per_min=25)
        self.register_provider(LichessBroadcastProvider(), min_interval=0.6, max_per_min=35)
        self.register_provider(PremierPadelProvider(), min_interval=0.8, max_per_min=30)
        self.register_provider(TheRacingApiProvider(), min_interval=1.0, max_per_min=20)
        self.register_provider(StubSportProvider(), min_interval=0.0, max_per_min=120)

        # Priority chains for ALL sports (1..19 & 90 subtypes)
        self.chains["sport:1"] = ["fctv33", "api_football", "sofascore"]
        self.chains["sport:2"] = ["api_sports", "espn"]
        self.chains["sport:3"] = ["sportradar_tennis", "sofascore"]
        self.chains["sport:4"] = ["mlb_statsapi", "espn"]
        self.chains["sport:6"] = ["sportmonks_cricket", "cricketdata"]
        self.chains["sport:7"] = ["openf1"]
        self.chains["sport:8"] = ["api_sports", "espn"]
        self.chains["sport:9"] = ["api_sports", "espn"]
        self.chains["sport:10"] = ["api_sports"]
        self.chains["sport:11"] = ["nhl_api", "api_sports", "espn"]
        self.chains["sport:12"] = ["stub_unverified"]
        self.chains["sport:13"] = ["api_sports"]
        self.chains["sport:14"] = ["api_sports"]
        self.chains["sport:15"] = ["stub_unverified"]
        self.chains["sport:16"] = ["api_sports"]
        self.chains["sport:17"] = ["stub_unverified"]
        self.chains["sport:18"] = ["darts_api"]
        self.chains["sport:19"] = ["stub_unverified"]
        self.chains["alt:chess"] = ["lichess_broadcast"]
        self.chains["alt:padel"] = ["premier_padel"]
        self.chains["alt:racing"] = ["theracingapi"]
        for stub_alt in ("ski_alpine", "figure_skating", "speed_skating", "open_water", "table_tennis"):
            self.chains[f"alt:{stub_alt}"] = ["stub_unverified"]
        self.chains["sport:90"] = ["stub_unverified"]
        self.apply_config(self.config)

    def register_provider(
        self,
        provider: SportDataProvider,
        min_interval: float = 0.6,
        max_per_min: int = 35,
    ) -> None:
        self.providers[provider.name] = provider
        self.limiters[provider.name] = ProviderRateLimiter(min_interval_sec=min_interval, max_per_minute=max_per_min)
        self.breakers[provider.name] = CircuitBreaker(failure_threshold=3, recovery_timeout_sec=60.0)

    def set_chain(self, key: str, provider_names: List[str]) -> None:
        self.chains[key] = list(provider_names)

    def apply_config(self, cfg: Optional[Dict[str, Any]]) -> None:
        self.config = dict(cfg or {})
        prov_cfg = self.config.get("providers") or {}
        allow_unofficial = prov_cfg.get("allow_unofficial", True)
        enabled_map = prov_cfg.get("enabled") or {}

        for name, prov in self.providers.items():
            individually_enabled = enabled_map.get(name, True)
            if not prov.official and not allow_unofficial:
                prov.enabled = False
            else:
                prov.enabled = bool(individually_enabled)

    def _chain_for_match(self, match_ref: Dict[str, Any]) -> List[SportDataProvider]:
        st = int(match_ref.get("sport_type", 1) or 1)
        keys = []
        if st == 90:
            sub = match_ref.get("alt_subtype") or detect_alt_sport_subtype(match_ref)
            if sub:
                keys.append(f"alt:{sub}")
        keys.append(f"sport:{st}")

        ordered: List[SportDataProvider] = []
        seen = set()
        for k in keys:
            for pname in self.chains.get(k, []):
                if pname in seen:
                    continue
                prov = self.providers.get(pname)
                if prov and prov.enabled and prov.supports(st):
                    ordered.append(prov)
                    seen.add(pname)
        return ordered

    def _resolve_provider_match_id(
        self,
        prov: SportDataProvider,
        match_ref: Dict[str, Any],
        errors: List[str],
    ) -> Optional[Any]:
        app_mid = match_ref.get("match_id")
        if prov.name == "fctv33":
            return app_mid

        cached_map = self.mapping_store.get_mapping(app_mid, prov.name)
        if cached_map and cached_map.get("provider_match_id"):
            return cached_map["provider_match_id"]

        try:
            resolved = call_with_resilience(
                lambda: prov.getLiveMatch(match_ref),
                limiter=self.limiters.get(prov.name),
                breaker=self.breakers.get(prov.name),
            )
        except Exception as exc:
            errors.append(f"{prov.name}: {exc}")
            return None

        if resolved and resolved.get("provider_match_id"):
            pmid = resolved["provider_match_id"]
            self.mapping_store.set_mapping(
                app_mid,
                prov.name,
                pmid,
                confidence=float(resolved.get("confidence", 0.85)),
                manual_override=False,
            )
            return pmid
        return None

    def fetch_match_snapshot(self, match_ref: Dict[str, Any], force: bool = False) -> Dict[str, Any]:
        app_mid = match_ref.get("match_id")
        st = int(match_ref.get("sport_type", 1) or 1)
        is_finished = bool(match_ref.get("is_finished"))
        ttl = float(match_ref.get("poll_interval_sec") or (8.0 if match_ref.get("is_live") else 15.0))

        if is_finished and not force:
            perm = self.cache.get_finished(app_mid)
            if perm:
                return perm

        cache_key = f"snap:{app_mid}"
        if not force:
            cached = self.cache.get_live(cache_key, ttl_sec=ttl)
            if cached is not None:
                return cached

        chain = self._chain_for_match(match_ref)
        events: List[MatchEvent] = []
        stats: List[MatchStats] = []
        lineups: Dict[str, Any] = {"home": [], "away": []}
        used_sources: List[str] = []
        errors: List[str] = []

        for prov in chain:
            has_lineup_data = bool(lineups.get("home") or lineups.get("away") or lineups.get("tables"))
            if events and stats and has_lineup_data:
                break
            pmid = self._resolve_provider_match_id(prov, match_ref, errors)
            if not pmid:
                continue

            ctx = {
                "sport_type": st,
                "has_data": match_ref.get("has_data") or {},
                "match_ref": match_ref,
                "alt_subtype": match_ref.get("alt_subtype") or detect_alt_sport_subtype(match_ref),
            }

            if not events:
                try:
                    evs = call_with_resilience(
                        lambda: prov.getEvents(pmid, **ctx),
                        limiter=self.limiters.get(prov.name),
                        breaker=self.breakers.get(prov.name),
                    )
                    if evs:
                        events = evs
                        if prov.name not in used_sources:
                            used_sources.append(prov.name)
                except Exception as exc:
                    errors.append(f"{prov.name}.events: {exc}")

            if not stats:
                try:
                    sts = call_with_resilience(
                        lambda: prov.getStats(pmid, **ctx),
                        limiter=self.limiters.get(prov.name),
                        breaker=self.breakers.get(prov.name),
                    )
                    if sts:
                        stats = sts
                        if prov.name not in used_sources:
                            used_sources.append(prov.name)
                except Exception as exc:
                    errors.append(f"{prov.name}.stats: {exc}")

            if not (lineups.get("home") or lineups.get("away") or lineups.get("tables")):
                try:
                    lns = call_with_resilience(
                        lambda: prov.getLineups(pmid, **ctx),
                        limiter=self.limiters.get(prov.name),
                        breaker=self.breakers.get(prov.name),
                    )
                    if lns and (lns.get("home") or lns.get("away") or lns.get("tables") or lns.get("f1_telemetry")):
                        lineups = lns
                        if prov.name not in used_sources:
                            used_sources.append(prov.name)
                except Exception as exc:
                    errors.append(f"{prov.name}.lineups: {exc}")

        home_name = (match_ref.get("home") or {}).get("name") or ""
        away_name = (match_ref.get("away") or {}).get("name") or ""
        snapshot = {
            "matchId": app_mid,
            "sportType": st,
            "altSubtype": match_ref.get("alt_subtype") or detect_alt_sport_subtype(match_ref),
            "match": {
                "sport": st,
                "home": home_name,
                "away": away_name,
                "title": match_ref.get("event_title") or "",
            },
            "events": [e.to_dict() for e in events],
            "stats": [s.to_dict() for s in stats],
            "lineups": lineups,
            "tables": lineups.get("tables") or [],
            "f1_telemetry": lineups.get("f1_telemetry") or {},
            "providerMeta": {
                "sources": used_sources,
                "primarySource": used_sources[0] if used_sources else "none",
                "errors": errors,
                "updatedAtUtc": datetime.now(timezone.utc).isoformat(),
                "emptyReason": (
                    ""
                    if (events or stats or lineups.get("home") or lineups.get("away") or lineups.get("tables"))
                    else ("nessun dato disponibile" if "stub_unverified" in [p.name for p in chain] else ("Nessun dato disponibile dai provider configurati per questa partita." if not errors else errors[-1]))
                ),
            },
        }
        self.cache.set_live(cache_key, snapshot)
        if is_finished and (events or stats):
            self.cache.set_finished(app_mid, snapshot)
        return snapshot

    def health_status(self) -> Dict[str, Any]:
        return {
            "allowUnofficial": (self.config.get("providers") or {}).get("allow_unofficial", True),
            "providers": {
                name: {
                    "enabled": prov.enabled,
                    "official": prov.official,
                    "sports": sorted(list(prov.supported_sports)),
                    "breaker": self.breakers[name].status() if name in self.breakers else {},
                }
                for name, prov in self.providers.items()
            },
        }
