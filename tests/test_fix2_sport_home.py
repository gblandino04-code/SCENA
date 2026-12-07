"""Test automatico Punto 2 — Sport Home: equivalenza esatta filtro client Tutti/Italia vs italy_only=1, cache SWR su disco, refresh live prioritario e cache loghi negative-hit."""

from __future__ import annotations

import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "modules_src" / "sport") not in sys.path:
    sys.path.insert(0, str(ROOT / "modules_src" / "sport"))


class FakeFctvEngine:
    def __init__(self, catalog_matches, live_matches=None):
        self.catalog_matches = list(catalog_matches)
        self.live_matches = list(live_matches or [])
        self.catalog_calls = 0
        self.live_calls = 0
        self.site_origins = ["https://fctv33.live"]

    def fetch_all_catalog_matches(self, lang_id=8, include_schedule=True, force=False):
        self.catalog_calls += 1
        return {"1": len(self.catalog_matches)}, list(self.catalog_matches)

    def fetch_live_matches(self, sport_type=0, lang_id=8):
        self.live_calls += 1
        return list(self.live_matches)


class TestFix2SportHome(unittest.TestCase):
    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._tmpdir.name)

    def tearDown(self):
        self._tmpdir.cleanup()

    def _build_synthetic_catalog(self, total: int = 460):
        rows = [
            {
                "match_id": 1001,
                "sport_type": 1,
                "sport_name": "Calcio",
                "country_name": "Italy",
                "league_name": "Serie A Enilive",
                "home": {"name": "Inter", "country": "Italy"},
                "away": {"name": "Milan", "country": "Italy"},
                "home_score": 1,
                "away_score": 1,
                "is_live": True,
                "is_finished": False,
                "minute_str": "54'",
                "match_date_ms": 1765120000000,
                "streams": [{"id": 1}],
            },
            {
                "match_id": 1002,
                "sport_type": 1,
                "sport_name": "Calcio",
                "country_name": "Brazil",
                "league_name": "Serie C",
                "home": {"name": "Remo", "country": "Brazil"},
                "away": {"name": "Paysandu", "country": "Brazil"},
                "is_live": True,
                "is_finished": False,
                "minute_str": "20'",
                "match_date_ms": 1765120100000,
                "streams": [{"id": 2}],
            },
            {
                "match_id": 1003,
                "sport_type": 3,
                "sport_name": "Tennis",
                "country_name": "Europe",
                "league_name": "ATP Masters",
                "home": {"name": "Jannik Sinner (ITA)"},
                "away": {"name": "Carlos Alcaraz (ESP)"},
                "is_live": False,
                "is_finished": False,
                "match_date_ms": 1765130000000,
                "streams": [],
            },
            {
                "match_id": 1004,
                "sport_type": 1,
                "sport_name": "Calcio",
                "country_name": "Italy",
                "league_name": "Serie C Girone B",
                "home": {"name": "Pescara", "country": "Italy"},
                "away": {"name": "Ternana", "country": "Italy"},
                "is_live": False,
                "is_finished": False,
                "match_date_ms": 1765140000000,
                "streams": [],
            },
        ]
        # Aggiunge oltre 450 match internazionali/italiani per verificare anche assenza di troncamento a 400
        for i in range(5, total + 1):
            is_ita_extra = (i % 19 == 0)
            rows.append({
                "match_id": 2000 + i,
                "sport_type": 1 if i % 2 == 0 else 2,
                "sport_name": "Calcio" if i % 2 == 0 else "Basket",
                "country_name": "Italy" if is_ita_extra else "England",
                "league_name": "Serie BKT" if is_ita_extra else "Premier League",
                "home": {"name": f"Bologna {i}" if is_ita_extra else f"Arsenal {i}", "country": "Italy" if is_ita_extra else "England"},
                "away": {"name": f"Parma {i}" if is_ita_extra else f"Chelsea {i}", "country": "Italy" if is_ita_extra else "England"},
                "is_live": (i % 25 == 0),
                "is_finished": False,
                "match_date_ms": 1765150000000 + i * 1000,
                "streams": [],
            })
        return rows

    def test_exact_equivalence_client_italy_filter_vs_backend_italy_only(self):
        """Il filtro Italia lato client (m.is_italian) deve produrre ESATTAMENTE la stessa lista ordinata di italy_only=True (anche oltre 400 match)."""
        import sport_adapter

        ad = sport_adapter.SportAdapter(cache_dir=self.tmp_path)
        fake_eng = FakeFctvEngine(self._build_synthetic_catalog(total=460))
        with patch.object(ad, "_ensure_engine", return_value=fake_eng):
            res_all = ad.get_matches(italy_only=False, force=True)
            res_italy = ad.get_matches(italy_only=True, force=False)

        client_filtered_italy = [m for m in res_all["matches"] if m.get("is_italian")]
        backend_italy = res_italy["matches"]

        self.assertGreater(len(res_all["matches"]), 450)
        self.assertGreater(len(backend_italy), 20)
        self.assertEqual(res_all["italian_count"], len(backend_italy))
        self.assertEqual(
            [m["match_id"] for m in client_filtered_italy],
            [m["match_id"] for m in backend_italy],
            "L'ordine e gli ID del filtro Italia client devono coincidere al 100% con italy_only=1",
        )
        self.assertEqual(client_filtered_italy, backend_italy)
        # Verifica anti-falso-positivo: Serie C Brasile (1002) NON deve essere in Italia, mentre Serie A (1001), Sinner (1003), Serie C Girone B (1004) sì
        ita_ids = {m["match_id"] for m in client_filtered_italy}
        self.assertIn(1001, ita_ids)
        self.assertIn(1003, ita_ids)
        self.assertIn(1004, ita_ids)
        self.assertNotIn(1002, ita_ids)

    def test_disk_swr_instant_open_priority_live_refresh_and_negative_logo_cache(self):
        """Cache SWR su disco + refresh prioritario punteggi live + persistenza negative-hit cache loghi."""
        import sport_adapter

        catalog = self._build_synthetic_catalog(total=30)
        # Aggiunge una squadra inesistente per generare un negative-hit ("") nella cache loghi
        catalog[0]["away"]["name"] = "Squadra Inesistente ZZZ 9999"

        ad1 = sport_adapter.SportAdapter(cache_dir=self.tmp_path)
        eng1 = FakeFctvEngine(catalog)
        with patch.object(ad1, "_ensure_engine", return_value=eng1):
            first = ad1.get_matches(italy_only=False)
        self.assertFalse(first["from_cache"])
        self.assertTrue((self.tmp_path / "sport_matches_swr.json").is_file())
        self.assertTrue((self.tmp_path / "sport_logo_lookup_cache.json").is_file())

        # Verifica che almeno un negative-hit ("") sia stato persistito su disco nella cache loghi
        stats1 = ad1.get_cache_stats()
        self.assertGreater(stats1["logos_lookup_entries"], 0)
        self.assertIn("", ad1._logo_rel_cache.values(), "I negative-hit ('') devono essere salvati nella cache loghi")

        # Nuova istanza (simula riavvio app): apertura istantanea da cache SWR senza chiamare fetch_all_catalog_matches!
        ad2 = sport_adapter.SportAdapter(cache_dir=self.tmp_path)
        eng2 = FakeFctvEngine(
            catalog,
            live_matches=[{
                **catalog[0],
                "home_score": 3,
                "away_score": 2,
                "minute_str": "88'",
            }],
        )
        with patch.object(ad2, "_ensure_engine", return_value=eng2):
            cached_open = ad2.get_matches(italy_only=False)
            self.assertTrue(cached_open["from_cache"])
            self.assertEqual(eng2.catalog_calls, 0, "Apertura da cache SWR non deve bloccare sulla rete")

            # Ora esegue il refresh live prioritario: punteggio 1-1 (54') -> 3-2 (88') senza scaricare tutto il catalogo!
            live_refreshed = ad2.get_matches(italy_only=False, live_refresh=True)
            self.assertEqual(eng2.live_calls, 1)
            self.assertEqual(eng2.catalog_calls, 0)
            m1001 = next(m for m in live_refreshed["matches"] if m["match_id"] == 1001)
            self.assertEqual(m1001["home_score"], 3)
            self.assertEqual(m1001["away_score"], 2)
            self.assertEqual(m1001["minute_str"], "88'")

        # Svuota cache dati e loghi
        cleared = ad2.clear_cache("all")
        self.assertEqual(cleared["data_bytes"], 0)
        self.assertEqual(cleared["logos_lookup_bytes"], 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
