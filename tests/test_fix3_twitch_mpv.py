"""Test automatico Punto 3 — Twitch/MPV: Adatta/Riempi (verifica 4 angoli 16:9 a fullscreen+chat), profili Stabile anti-ad e Bassa latenza, nessun --untimed, fix reconnect 404 locali."""

from __future__ import annotations

import sys
import tempfile
import time
import subprocess
import unittest
from pathlib import Path
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "modules_src" / "twitch") not in sys.path:
    sys.path.insert(0, str(ROOT / "modules_src" / "twitch"))


class TestFix3TwitchMpv(unittest.TestCase):
    def test_profiles_flags_no_untimed_and_local_404_reconnect_fix(self):
        import twitch_adapter

        ad = twitch_adapter.TwitchAdapter()

        # 1) Default profile: Stabile anti-ad + Adatta (panscan=0.0) + local 127.0.0.1 proxy
        cfg_stable = {
            "twitch_video_fit": "fit",
            "twitch_playback_profile": "stable_anti_ad",
            "twitch_mpv_cache_secs": 12,
            "twitch_mpv_demuxer_max_mb": 48,
        }
        args_stable = ad.build_mpv_live_args(
            cfg=cfg_stable,
            mpv_bin="mpv.exe",
            title="Test",
            pipe_name=r"\\.\pipe\test",
            volume=80,
            muted=False,
            paused=False,
            stream_url="http://127.0.0.1:54321/stream/main.m3u8",
            embedded=True,
            child_hwnd=12345,
        )
        joined_stable = " ".join(args_stable)
        self.assertIn("--panscan=0.0", args_stable)
        self.assertIn("--cache-secs=12", args_stable)
        self.assertNotIn("--untimed", joined_stable)
        self.assertIn("live_start_index=-3", joined_stable)
        self.assertIn("reconnect_on_http_error=5xx", joined_stable)
        self.assertNotIn("reconnect_on_http_error=4xx", joined_stable, "Non deve mai ritentare i 404 locali del proxy!")

        # 2) Low latency profile + Riempi (panscan=1.0)
        cfg_ll = {
            "twitch_video_fit": "fill",
            "twitch_playback_profile": "low_latency",
            "twitch_mpv_cache_secs": 12,
            "twitch_mpv_demuxer_max_mb": 48,
        }
        args_ll = ad.build_mpv_live_args(
            cfg=cfg_ll,
            mpv_bin="mpv.exe",
            title="TestLL",
            pipe_name=r"\\.\pipe\test2",
            volume=100,
            muted=False,
            paused=False,
            stream_url="http://127.0.0.1:54321/stream/main.m3u8",
        )
        joined_ll = " ".join(args_ll)
        self.assertIn("--panscan=1.0", args_ll)
        self.assertIn("--cache-secs=5", args_ll)
        self.assertIn("live_start_index=-1", joined_ll)
        self.assertNotIn("--untimed", joined_ll)
        self.assertNotIn("reconnect_on_http_error=4xx", joined_ll)

    def test_preferred_quality_matching_and_adblock_diagnostics(self):
        import twitch_adapter

        ad = twitch_adapter.TwitchAdapter()
        pmap = {
            "1080p60 (Source)": "https://cdn/1080.m3u8",
            "720p60": "https://cdn/720.m3u8",
            "480p": "https://cdn/480.m3u8",
        }
        quals = list(pmap.keys())
        self.assertEqual(ad._match_preferred_quality(pmap, quals, ""), "1080p60 (Source)")
        self.assertEqual(ad._match_preferred_quality(pmap, quals, "source"), "1080p60 (Source)")
        self.assertEqual(ad._match_preferred_quality(pmap, quals, "720p"), "720p60")
        self.assertEqual(ad._match_preferred_quality(pmap, quals, "480p"), "480p")

        diag = ad.get_adblock_diagnostics()
        self.assertTrue(diag["ok"])
        self.assertIn(diag["status"], ("active", "disabled", "error"))

    def test_four_corners_of_16x9_visible_in_fullscreen_with_chat_open_ratio(self):
        """Verifica hardware MPV: con rapporto 1580:1080 (fullscreen 1920x1080 + chat 340px aperta), Adatta mostra tutti e 4 gli angoli del 16:9."""
        import twitch_adapter

        ad = twitch_adapter.TwitchAdapter()
        mpv_bin = ad.ensure_mpv_binary()
        if not mpv_bin:
            self.skipTest("mpv.exe non presente")

        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            frame = tdir / "test_16x9.png"
            img = Image.new("RGB", (1920, 1080), (36, 36, 36))
            for y in range(40):
                for x in range(40):
                    img.putpixel((x, y), (255, 0, 0))
                    img.putpixel((1919 - x, y), (0, 255, 0))
                    img.putpixel((x, 1079 - y), (0, 0, 255))
                    img.putpixel((1919 - x, 1079 - y), (255, 255, 0))
            img.save(frame)

            out_shot = tdir / "shot_adatta.png"
            pipe = rf"\\.\pipe\scena_t3_{int(time.time()*1000)}"
            args = ad.build_mpv_live_args(
                cfg={"twitch_video_fit": "fit", "twitch_playback_profile": "stable_anti_ad"},
                mpv_bin=mpv_bin,
                title="Test4Corners",
                pipe_name=pipe,
                volume=0,
                muted=True,
                paused=False,
                stream_url=str(frame),
                embedded=False,
            )
            # Inietta geometria 790x540 (stesso identico aspect ratio 1580:1080 di fullscreen + chat aperta)
            extra = ["--no-config", "--no-border", "--osc=no", "--osd-level=0", "--geometry=790x540+40+40", "--autofit=790x540", "--keep-open=yes", "--image-display-duration=inf"]
            cmd = [args[0], *extra, *args[1:]]
            proc = subprocess.Popen(cmd)
            ad._mpv_ipc_pipe = pipe
            try:
                for _ in range(40):
                    w = ad._query_mpv_ipc(["get_property", "osd-width"])
                    if isinstance(w, int) and w > 100:
                        break
                    time.sleep(0.1)
                time.sleep(0.3)
                ad._query_mpv_ipc(["screenshot-to-file", str(out_shot), "window"])
                for _ in range(20):
                    if out_shot.is_file() and out_shot.stat().st_size > 0:
                        break
                    time.sleep(0.1)
            finally:
                proc.terminate()
                try:
                    proc.wait(timeout=1.5)
                except Exception:
                    proc.kill()

            shot = Image.open(out_shot).convert("RGB")
            sw, sh = shot.size
            tl = tr = bl = br = False
            for y in range(sh):
                for x in range(min(30, sw)):
                    r, g, b = shot.getpixel((x, y))
                    if r > 200 and g < 60 and b < 60:
                        tl = True
                    if b > 200 and r < 60 and g < 60:
                        bl = True
                for x in range(max(0, sw - 30), sw):
                    r, g, b = shot.getpixel((x, y))
                    if g > 200 and r < 60 and b < 60:
                        tr = True
                    if r > 200 and g > 200 and b < 60:
                        br = True
            self.assertTrue(all([tl, tr, bl, br]), f"Tutti e 4 gli angoli 16:9 devono essere visibili: {(tl, tr, bl, br)}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
