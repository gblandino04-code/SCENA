"""Test del provider DLNA con una finta TV UPnP e un finto server HLS (serve un IPv4 privato non loopback)."""

from __future__ import annotations

import os
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from xml.sax.saxutils import unescape

_TMP = tempfile.mkdtemp(prefix="scena_cast_")
os.environ["SCENA_CONFIG_PATH"] = str(Path(_TMP) / "config.local.json")
os.environ["SCENA_DATA_DIR"] = str(Path(_TMP) / "data")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import requests  # noqa: E402

from backend import cast_manager as cm  # noqa: E402
from backend.cast import netutil  # noqa: E402
from backend.cast.dlna import DlnaProvider, build_didl  # noqa: E402
from backend.cast.provider import CastError  # noqa: E402

LOCAL = next((i for i in netutil.get_interfaces() if netutil.is_candidate(i)), None)


def serve(handler, ip, port=0):
    srv = ThreadingHTTPServer((ip, port), handler)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


class Origin(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        if self.path.endswith(".m3u8"):
            body = b"#EXTM3U\n#EXT-X-TARGETDURATION:2\n#EXTINF:2,\nseg0.ts\n#EXT-X-ENDLIST\n"
            ct = "application/vnd.apple.mpegurl"
        else:
            body, ct = b"\x47" + b"\x00" * 187, "video/mp2t"
        self.send_response(200)
        self.send_header("Content-Type", ct)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class TV:
    accept = None  # None = accetta tutti i MIME
    state, url, started, volume = "STOPPED", "", 0.0, 20
    actions: list = []
    fetched: list = []


class Renderer(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, body):
        data = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", "text/xml")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path != "/description.xml":
            return self._send(404, "")
        self._send(200, """<root xmlns="urn:schemas-upnp-org:device-1-0"><device>
<deviceType>urn:schemas-upnp-org:device:MediaRenderer:1</deviceType><friendlyName>Finta TV</friendlyName>
<manufacturer>Test</manufacturer><modelName>X1</modelName><UDN>uuid:finta-1</UDN><serviceList>
<service><serviceType>urn:schemas-upnp-org:service:AVTransport:1</serviceType><controlURL>/avt</controlURL></service>
<service><serviceType>urn:schemas-upnp-org:service:RenderingControl:1</serviceType><controlURL>/rcs</controlURL></service>
</serviceList></device></root>""")

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"])).decode()
        action = self.headers["SOAPAction"].strip('"').split("#")[1]
        TV.actions.append(action)
        out = ""
        if action == "SetAVTransportURI":
            url = unescape(body.split("<CurrentURI>")[1].split("</CurrentURI>")[0])
            meta = unescape(body.split("<CurrentURIMetaData>")[1])
            if TV.accept is not None and not any(f":{m}:" in meta for m in TV.accept):
                return self._send(500, "<e><errorCode>714</errorCode></e>")
            TV.url = url
        elif action == "Play":
            r = requests.get(TV.url, timeout=5)
            TV.fetched.append((TV.url, r.status_code, dict(r.headers), r.content))
            TV.state, TV.started = "PLAYING", time.time()
        elif action == "Pause":
            TV.state = "PAUSED_PLAYBACK"
        elif action == "Stop":
            TV.state = "STOPPED"
        elif action == "GetTransportInfo":
            out = f"<CurrentTransportState>{TV.state}</CurrentTransportState><CurrentTransportStatus>OK</CurrentTransportStatus>"
        elif action == "GetPositionInfo":
            s = int(time.time() - TV.started) if TV.state == "PLAYING" else 0
            out = f"<TrackDuration>0:10:00</TrackDuration><RelTime>0:00:{min(s, 59):02d}</RelTime>"
        elif action == "GetVolume":
            out = f"<CurrentVolume>{TV.volume}</CurrentVolume>"
        elif action == "SetVolume":
            TV.volume = int(body.split("<DesiredVolume>")[1].split("<")[0])
        self._send(200, f"<s:Envelope xmlns:s='http://schemas.xmlsoap.org/soap/envelope/'><s:Body><r>{out}</r></s:Body></s:Envelope>")


def wait_status(provider, wanted, secs=15):
    end = time.time() + secs
    while time.time() < end:
        if provider.get_state()["status"] == wanted:
            return True
        time.sleep(0.2)
    return False


class NetutilTests(unittest.TestCase):
    IFS = [
        {"name": "rmnet_data0", "ip": "10.20.0.2", "prefix": 30, "role": "mobile"},
        {"name": "wlan0", "ip": "192.168.1.5", "prefix": 24, "role": "wifi"},
        {"name": "nome_strano7", "ip": "192.168.43.1", "prefix": 24, "role": "hotspot"},
    ]

    def test_subnet_of_tv_wins_whatever_the_name(self):
        self.assertEqual(netutil.choose_local_ip("192.168.43.20", self.IFS)["ip"], "192.168.43.1")
        self.assertIsNone(netutil.choose_local_ip("172.16.9.9", self.IFS))

    def test_mobile_excluded_and_preference(self):
        self.assertEqual(len(netutil.candidate_interfaces(self.IFS, pref="auto")), 2)
        self.assertEqual([i["role"] for i in netutil.candidate_interfaces(self.IFS, pref="hotspot")], ["hotspot"])


class DidlTests(unittest.TestCase):
    def test_didl(self):
        d = build_didl("A & B", "http://h/x?a=1&b=2", "video/mp4", True, False)
        for part in ('id="0" parentID="0" restricted="1"', "object.item.videoItem", "DLNA.ORG_OP=01",
                     "DLNA.ORG_FLAGS=", "A &amp; B", "a=1&amp;b=2"):
            self.assertIn(part, d)


@unittest.skipIf(LOCAL is None, "nessun IPv4 privato disponibile")
class EndToEndTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ip = LOCAL["ip"]
        cls.origin = serve(Origin, cls.ip)
        cls.tv = serve(Renderer, cls.ip, 49152)
        cls.base = f"http://{cls.ip}:{cls.origin.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.origin.shutdown()
        cls.tv.shutdown()

    def setUp(self):
        TV.accept, TV.state, TV.url = None, "STOPPED", ""
        TV.actions.clear()
        TV.fetched.clear()
        cfg = Path(os.environ["SCENA_CONFIG_PATH"])
        cfg.unlink(missing_ok=True)
        (Path(os.environ["SCENA_DATA_DIR"]) / "cast_dlna_prefs.json").unlink(missing_ok=True)
        self.p = DlnaProvider()
        self.dev = self.p.add_manual(self.ip, "Salotto")

    def tearDown(self):
        self.p.shutdown()

    def media(self, **kw):
        return {"source": "anime", "title": "Prova", "stream_type": "hls", "playback_url": self.base + "/a.m3u8", **kw}

    def test_manual_device_saved_separately(self):
        self.assertEqual(self.dev["name"], "Salotto")
        self.assertEqual(self.p._saved_manual()[0]["udn"], "uuid:finta-1")
        self.assertEqual(self.p.test_device(self.ip)["transport_state"], "STOPPED")
        self.assertEqual(self.p.remove_manual(self.ip), [])

    def test_play_controls_stop(self):
        self.p.connect(self.dev)
        self.p.load(self.media())
        self.assertTrue(wait_status(self.p, "playing"), self.p.get_state())
        self.p.control("pause")
        self.assertEqual(TV.state, "PAUSED_PLAYBACK")
        self.p.control("play")  # subito dopo la pausa: non deve essere scartato
        self.assertEqual(TV.state, "PLAYING")
        self.p.control("seek", 120)
        self.p.control("volume", 55)
        self.assertIn("Seek", TV.actions)
        self.assertEqual(TV.volume, 55)
        self.p.stop()
        self.assertEqual(TV.state, "STOPPED")
        self.assertEqual(self.p.get_state()["status"], "idle")

    def test_mime_fallback_is_remembered(self):
        TV.accept = ["application/x-mpegurl"]
        self.p.connect(self.dev)
        self.p.load(self.media())
        self.assertTrue(wait_status(self.p, "playing"), self.p.get_state())
        self.assertEqual(self.p.get_state()["mime"], "application/x-mpegurl")

    def test_rejected_everywhere_gives_readable_error(self):
        TV.accept = []
        self.p.connect(self.dev)
        with self.assertRaises(CastError) as ctx:
            self.p.load(self.media())
        self.assertIn("714", str(ctx.exception))
        self.assertEqual(self.p.get_state()["status"], "error")

    def test_ts_live_relay_headers(self):
        TV.accept = ["video/mp2t"]
        self.p.connect(self.dev)
        self.p.load(self.media(is_live=True))
        self.assertTrue(wait_status(self.p, "playing"), self.p.get_state())
        _url, status, headers, body = TV.fetched[-1]
        self.assertEqual((status, body[:1]), (200, b"\x47"))
        self.assertNotIn("Content-Length", headers)
        self.assertEqual(headers["Transfer-Encoding"], "chunked")
        self.assertEqual(headers["transferMode.dlna.org"], "Streaming")
        head = requests.head(TV.url, timeout=5)
        self.assertIn("contentFeatures.dlna.org", head.headers)
        self.assertNotIn("Content-Length", head.headers)

    def test_split_audio_refused(self):
        self.p.connect(self.dev)
        with self.assertRaises(CastError):
            self.p.load(self.media(stream_type="split", audio_url=self.base + "/audio"))

    def test_manager_routes_by_provider(self):
        mgr = cm.CastManager(lambda: "http://127.0.0.1:1", "x" * 32)
        try:
            res = mgr.start_cast(self.dev, self.media())
            self.assertEqual(res["session"]["provider"], "dlna")
            self.assertTrue(res["session"]["capabilities"]["supportsSeek"])
            self.assertTrue(wait_status(mgr.providers.dlna, "playing"))
            self.assertTrue(mgr.control_cast("pause")["handled"])
            with patch.object(cm, "_chromecast_cast", return_value={}), patch.object(cm, "_chromecast_stop"):
                cc = mgr.start_cast({"kind": "chromecast", "ip": self.ip, "name": "CC"}, self.media())
                self.assertEqual(TV.state, "STOPPED")  # la TV DLNA precedente viene fermata
                self.assertEqual(cc["session"]["kind"], "chromecast")
                self.assertFalse(mgr.control_cast("pause")["handled"])
                self.assertEqual(mgr.providers.describe_all()["last"], "chromecast")
                mgr.stop_cast()
        finally:
            mgr.shutdown()


if __name__ == "__main__":
    unittest.main()
