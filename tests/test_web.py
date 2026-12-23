"""Web server tests: `python -m unittest discover tests` (needs httpx and ffmpeg)."""

import base64
import json
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

from starlette.testclient import TestClient

from coachview.models import analysis
from coachview.web.app import create_app
from coachview.web.jobs import REMUX, TRANSCODE, playback_need

HAS_FFMPEG = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))


def make_video(path, codec="libx264", seconds=2):
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc=size=320x180:rate=25:duration={seconds}",
                    "-c:v", codec, "-pix_fmt", "yuv420p", str(path)], check=True)


class PlaybackNeedTest(unittest.TestCase):
    def test_safari_formats(self):
        self.assertIsNone(playback_need({"codec": "h264", "container": "mov,mp4,m4a,3gp,3g2,mj2"}))
        self.assertIsNone(playback_need({"codec": "hevc", "container": "mov,mp4,m4a,3gp,3g2,mj2"}))
        self.assertEqual(playback_need({"codec": "h264", "container": "matroska,webm"}), REMUX)
        self.assertEqual(playback_need({"codec": "mpeg4", "container": "avi"}), TRANSCODE)


@unittest.skipUnless(HAS_FFMPEG, "ffmpeg no está instalado")
class WebServerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.media = self.tmp / "videos"
        self.media.mkdir()
        self.client = TestClient(create_app(self.tmp / "data", self.media))

    def tearDown(self):
        self.client.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def upload(self, name, codec="libx264"):
        source = self.tmp / name
        make_video(source, codec)
        response = self.client.put(f"/api/upload?name={name}", content=source.read_bytes())
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def wait_jobs(self, timeout=60):
        deadline = time.time() + timeout
        while time.time() < deadline:
            if all(j["status"] in ("done", "failed") for j in self.client.get("/api/jobs").json()):
                return
            time.sleep(0.2)
        self.fail("la conversión no terminó")

    def test_upload_and_serve_ranges(self):
        video = self.upload("partido.mp4")
        self.assertTrue(video["playable"])
        self.assertEqual(video["fps"], 25.0)
        self.assertIsNotNone(video["thumbnail"])
        response = self.client.get(f"/media/{video['id']}", headers={"Range": "bytes=0-99"})
        self.assertEqual(response.status_code, 206)
        self.assertEqual(len(response.content), 100)
        self.assertEqual(self.client.get(video["thumbnail"]).status_code, 200)

    def test_rejects_unknown_extensions(self):
        response = self.client.put("/api/upload?name=notas.txt", content=b"hola")
        self.assertEqual(response.status_code, 400)

    def test_incompatible_video_is_converted(self):
        video = self.upload("viejo.avi", codec="mpeg4")
        self.assertFalse(video["playable"])
        self.wait_jobs()
        video = self.client.get(f"/api/videos/{video['id']}").json()
        self.assertTrue(video["playable"])
        self.assertTrue(video["file"].endswith(".mp4"))
        self.assertFalse((self.media / "viejo.avi").exists())  # the uploaded original is replaced

    def test_analysis_save_and_conflict(self):
        video = self.upload("partido.mp4")
        url = f"/api/videos/{video['id']}/analysis"
        self.assertEqual(self.client.get(url).json(), {"document": None, "revision": None})
        document = {"format": analysis.FORMAT, "version": 2, "annotations": [], "events": [
            {"id": "e1", "category_id": "x", "category": "Placaje", "kind": "point", "timestamp_ms": 1000,
             "start_ms": 1000, "end_ms": 1000, "qualifiers": {"Equipo": "Propio"}, "location": [0.5, 0.5],
             "drawings": []}]}
        first = self.client.put(url, json={"document": document, "revision": None})
        self.assertEqual(first.status_code, 200)
        revision = first.json()["revision"]
        # A second device still holding the old revision gets a conflict instead of overwriting.
        stale = self.client.put(url, json={"document": document, "revision": None})
        self.assertEqual(stale.status_code, 409)
        self.assertEqual(stale.json()["revision"], revision)
        forced = self.client.put(url, json={"document": document, "revision": None, "force": True})
        self.assertEqual(forced.status_code, 200)
        # Stored next to the video, readable by the desktop app's loader.
        stored = analysis.load(self.media / "partido.mp4.coachview.json")
        events, skipped = analysis.events_from_document(stored)
        self.assertEqual((len(events), skipped), (1, 0))
        listed = self.client.get("/api/videos").json()[0]
        self.assertEqual((listed["events"], listed["has_analysis"]), (1, True))
        csv = self.client.get(f"/api/videos/{video['id']}/export.csv")
        self.assertEqual(csv.status_code, 200)
        self.assertIn("Placaje", csv.text)

    def test_rejects_foreign_documents(self):
        video = self.upload("partido.mp4")
        response = self.client.put(f"/api/videos/{video['id']}/analysis",
                                   json={"document": {"format": "otro"}, "revision": None})
        self.assertEqual(response.status_code, 422)

    def test_scan_and_metadata(self):
        make_video(self.media / "copiado.mp4")
        added = self.client.post("/api/videos/scan").json()["added"]
        self.assertEqual(len(added), 1)
        self.assertEqual(self.client.post("/api/videos/scan").json()["added"], [])
        updated = self.client.patch(f"/api/videos/{added[0]}", json={"home": "Local", "away": "Visitante", "path": "/etc"})
        self.assertEqual(updated.json()["home"], "Local")
        data = json.loads((self.tmp / "data" / "videos.json").read_text())
        self.assertNotEqual(data["videos"][0]["path"], "/etc")  # only match details are editable

    def test_delete_only_removes_uploaded_files(self):
        outside = self.tmp / "fuera.mp4"
        make_video(outside)
        app_video = self.upload("partido.mp4")
        external = self.client.app.state.server.register(outside)  # a video kept outside the media folder
        self.client.delete(f"/api/videos/{external.id}?file=1")
        self.assertTrue(outside.exists())
        self.client.delete(f"/api/videos/{app_video['id']}?file=1")
        self.assertFalse((self.media / "partido.mp4").exists())

    def test_dashboards_seeded(self):
        dashboards = self.client.get("/api/dashboards").json()
        self.assertEqual(dashboards[0]["name"], "Rugby XV")
        dashboard = self.client.get(f"/api/dashboards/{dashboards[0]['file']}").json()
        self.assertEqual(dashboard["format"], "coachview-dashboard")
        self.assertEqual(self.client.get("/api/dashboards/..%2Fvideos.json").status_code, 404)


class PasswordTest(unittest.TestCase):
    def test_basic_auth(self):
        with tempfile.TemporaryDirectory() as tmp:
            client = TestClient(create_app(Path(tmp), password="secreto"))
            self.assertEqual(client.get("/api/videos").status_code, 401)
            token = base64.b64encode(b"entrenador:secreto").decode()
            self.assertEqual(client.get("/api/videos", headers={"Authorization": f"Basic {token}"}).status_code, 200)
            wrong = base64.b64encode(b"entrenador:otra").decode()
            self.assertEqual(client.get("/", headers={"Authorization": f"Basic {wrong}"}).status_code, 401)


class VoiceAndCertificateTest(unittest.TestCase):
    """Dictation from the iPad is interpreted on the server with the desktop's rules."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def interpret(self, client, text, **context):
        response = client.post("/api/voice/interpret", json={"text": text, **context})
        self.assertEqual(response.status_code, 200, response.text)
        return [(a["kind"], a["name"], a["value"]) for a in response.json()["actions"]]

    def test_events_commands_and_descriptors(self):
        client = TestClient(create_app(self.tmp, password="x"), headers={
            "Authorization": "Basic " + base64.b64encode(b"a:x").decode()})
        events = ["Placaje", "Placaje fallado", "Golpe de castigo", "Posesión propia"]
        # Safari writes the full word (no substitutes needed) and may write numbers in figures.
        self.assertEqual(self.interpret(client, "Placaje", events=events), [("event", "Evento", "Placaje")])
        self.assertEqual(self.interpret(client, "pausa", events=events), [("pause", None, None)])
        self.assertEqual(self.interpret(client, "fin posesión propia", events=events),
                         [("stop", None, None), ("event", "Evento", "Posesión propia")])
        # "listo" only means something while an event's descriptors are being dictated.
        self.assertEqual(self.interpret(client, "listo", events=events), [])
        descriptors = [{"name": "Equipo", "options": ["Propio", "Rival"]},
                       {"name": "Zona", "options": ["22 propia", "Medio campo", "22 rival"]},
                       {"name": "Jugadores en touche", "options": [], "kind": "number", "min": 2, "max": 7}]
        actions = self.interpret(client, "rival 22 rival jugadores en touche 5 listo", events=events,
                                 descriptors=descriptors)
        self.assertEqual(actions, [("choose", "Equipo", "Rival"), ("choose", "Zona", "22 rival"),
                                   ("choose", "Jugadores en touche", "5"), ("accept", None, None)])

    def test_certificate_is_public_and_only_with_https(self):
        client = TestClient(create_app(self.tmp, password="x"))
        self.assertEqual(client.get("/ca.crt").status_code, 404)   # no --https: nothing to install
        self.assertEqual(client.get("/api/videos").status_code, 401)
        if not shutil.which("openssl"):
            self.skipTest("openssl no está instalado")
        from coachview.web.tls import ensure_certificates
        ca, cert, _key = ensure_certificates(self.tmp / "tls", ["localhost", "192.168.1.10"])
        client = TestClient(create_app(self.tmp, password="x", ca_path=ca))
        response = client.get("/ca.crt")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"BEGIN CERTIFICATE", response.content)
        check = subprocess.run(["openssl", "verify", "-CAfile", str(ca), str(cert)], capture_output=True, text=True)
        self.assertIn("OK", check.stdout)


class FrontDoorTest(unittest.TestCase):
    def test_http_is_redirected_to_https(self):
        from coachview.web.frontdoor import redirect_response
        response = redirect_response(b"GET /#/video/1?x=2 HTTP/1.1\r\nHost: 192.168.1.5:8000\r\n\r\n", "fallback:8000")
        self.assertTrue(response.startswith(b"HTTP/1.1 301"))
        self.assertIn(b"Location: https://192.168.1.5:8000/#/video/1?x=2\r\n", response)
        # Without a Host header (or with a broken one) it goes to the server's own address.
        self.assertIn(b"Location: https://fallback:8000/\r\n", redirect_response(b"GET / HTTP/1.0\r\n\r\n", "fallback:8000"))


if __name__ == "__main__":
    unittest.main()
