"""HTTP API and static files for the web client (iPad / Safari).

The server only stores and serves: the browser plays the video and draws the
annotations, so a Raspberry Pi is enough. Everything is kept in the same files
as the desktop app — `videos.json`, `dashboards/*.json` and the
`<video>.coachview.json` analysis next to each video — so both can share a
data folder.
"""

import base64
import hmac
import mimetypes
import os
import re
import tempfile
import threading
from pathlib import Path

import anyio
from starlette.applications import Starlette
from starlette.background import BackgroundTask
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException
from starlette.middleware import Middleware
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, Response
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from ..core.library import EDITABLE_FIELDS, DashboardLibrary, LibraryError, VideoLibrary
from ..core.voice import DIALOG_COMMANDS, PLAYER_COMMANDS, Interpreter, Target
from ..exporter.ffmpeg_wrapper import find_ffmpeg, probe
from ..models import analysis
from ..models.dashboard import Dashboard, DashboardError
from . import jobs as jobs_module
from .jobs import JobQueue, playback_need

STATIC_DIR = Path(__file__).with_name("static")
VIDEO_SUFFIXES = {".mp4", ".m4v", ".mov", ".mkv", ".avi", ".mts", ".m2ts", ".ts", ".webm", ".wmv", ".mpg", ".mpeg"}


class Server:
    """Shared state behind the request handlers (the libraries are not thread-safe: use `lock`)."""

    def __init__(self, data_dir, media_dir=None, ffmpeg_path=""):
        self.data_dir = Path(data_dir)
        self.media_dir = Path(media_dir) if media_dir else self.data_dir / "videos"
        self.media_dir.mkdir(parents=True, exist_ok=True)
        self.ffmpeg_path = ffmpeg_path
        self.ca_path = None   # local certificate authority to install on the iPad (--https)
        self.lock = threading.RLock()
        self.videos = VideoLibrary(self.data_dir, ffmpeg_path)
        self.dashboards = DashboardLibrary(self.data_dir / "dashboards")
        self.jobs = JobQueue(ffmpeg_path, on_done=self._job_done)
        self._probe_cache: dict[tuple[str, int], dict] = {}

    # --- helpers --------------------------------------------------------------

    def entry(self, video_id):
        with self.lock:
            entry = self.videos.get(video_id)
        if entry is None:
            raise HTTPException(404, "Vídeo no encontrado")
        return entry

    def probe(self, path) -> dict:
        """ffprobe info, cached while the file does not change."""
        path = Path(path)
        try:
            key = (str(path), path.stat().st_mtime_ns)
        except OSError:
            return {}
        if key not in self._probe_cache:
            _ffmpeg, ffprobe = find_ffmpeg(self.ffmpeg_path)
            self._probe_cache[key] = probe(path, ffprobe) if ffprobe else {}
        return self._probe_cache[key]

    def ensure_fps(self, entry):
        """Entries added before the fps was stored get it on first use."""
        if entry.fps or not entry.exists:
            return
        fps = self.probe(entry.path).get("fps")
        if fps:
            with self.lock:
                entry.fps = fps
                self.videos._save()

    def video_dict(self, entry) -> dict:
        exists = entry.exists
        summary = self.videos.analysis_summary(entry) if exists else None
        job = self.jobs.active_for(entry.id)
        need = playback_need(self.probe(entry.path)) if exists else None
        return {
            "id": entry.id,
            "title": entry.title,
            "file": Path(entry.path).name,
            "date": entry.date,
            "home": entry.home,
            "away": entry.away,
            "competition": entry.competition,
            "notes": entry.notes,
            "duration_ms": entry.duration_ms,
            "width": entry.width,
            "height": entry.height,
            "fps": entry.fps,
            "added": entry.added,
            "last_opened": entry.last_opened,
            "exists": exists,
            "playable": exists and need is None and job is None,
            "needs": need,
            "job": job.to_dict() if job else None,
            "thumbnail": f"/api/videos/{entry.id}/thumbnail" if self.videos.thumbnail(entry) else None,
            "events": summary[0] if summary else 0,
            "drawings": summary[1] if summary else 0,
            "has_analysis": summary is not None,
        }

    def register(self, path):
        """Add a file to the library and queue its conversion if Safari cannot play it."""
        with self.lock:
            entry = self.videos.add(path)
        need = playback_need(self.probe(entry.path))
        if need and self.jobs.active_for(entry.id) is None:
            src = Path(entry.path)
            output = src.with_suffix(".mp4")
            if output == src:
                output = src.with_name(src.stem + " (ipad).mp4")
            self.jobs.submit(entry.id, need, src, output, entry.duration_ms)
        return entry

    def _job_done(self, job):
        if job.status != jobs_module.DONE:
            return
        with self.lock:
            entry = self.videos.get(job.video_id)
            if entry is None:
                return
            self.videos.relink(entry.id, job.output)
        # Uploaded originals are replaced by the converted copy; files the user keeps elsewhere are not touched.
        if job.src.resolve().parent == self.media_dir.resolve() and job.src != job.output:
            job.src.unlink(missing_ok=True)

    def unique_media_path(self, name: str) -> Path:
        name = Path(name).name
        stem = re.sub(r"[^\w\- .()]+", "", Path(name).stem, flags=re.UNICODE).strip() or "video"
        suffix = Path(name).suffix.lower()
        if suffix not in VIDEO_SUFFIXES:
            raise HTTPException(400, f"Formato de archivo no admitido: {suffix or 'sin extensión'}")
        path, n = self.media_dir / f"{stem}{suffix}", 2
        while path.exists() or path.with_name(path.name + ".part").exists():
            path = self.media_dir / f"{stem} ({n}){suffix}"
            n += 1
        return path


def _revision(path: Path):
    try:
        return str(path.stat().st_mtime_ns)
    except OSError:
        return None


# --- handlers ---------------------------------------------------------------

def build_routes(server: Server):
    async def info(request):
        ffmpeg, _ = find_ffmpeg(server.ffmpeg_path)
        return JSONResponse({"ffmpeg": bool(ffmpeg), "media_dir": str(server.media_dir)})

    async def list_videos(request):
        def work():
            with server.lock:
                entries = server.videos.entries()
            return [server.video_dict(e) for e in entries]
        return JSONResponse(await run_in_threadpool(work))

    async def get_video(request):
        entry = server.entry(request.path_params["id"])
        await run_in_threadpool(server.ensure_fps, entry)
        return JSONResponse(await run_in_threadpool(server.video_dict, entry))

    async def update_video(request):
        entry = server.entry(request.path_params["id"])
        values = await request.json()
        values = {k: v for k, v in values.items() if k in EDITABLE_FIELDS}
        with server.lock:
            server.videos.update(entry.id, **values)
        return JSONResponse(await run_in_threadpool(server.video_dict, entry))

    async def delete_video(request):
        entry = server.entry(request.path_params["id"])
        # Only uploaded files are ever deleted; videos the user keeps elsewhere are just forgotten.
        uploaded = Path(entry.path).resolve().parent == server.media_dir.resolve()
        delete_file = request.query_params.get("file") == "1" and uploaded
        with server.lock:
            server.videos.remove(entry.id, delete_analysis=delete_file)
        if delete_file:
            Path(entry.path).unlink(missing_ok=True)
        return JSONResponse({"ok": True})

    async def touch_video(request):
        entry = server.entry(request.path_params["id"])
        with server.lock:
            server.videos.touch(entry.id)
        return JSONResponse({"ok": True})

    async def upload(request):
        name = request.query_params.get("name", "")
        target = server.unique_media_path(name)
        part = target.with_name(target.name + ".part")
        try:
            async with await anyio.open_file(part, "wb") as f:
                async for chunk in request.stream():
                    await f.write(chunk)
            part.replace(target)
        except BaseException:
            part.unlink(missing_ok=True)
            raise
        entry = await run_in_threadpool(server.register, target)
        return JSONResponse(await run_in_threadpool(server.video_dict, entry), status_code=201)

    async def scan(request):
        """Register video files copied into the media folder by other means (USB, Samba…)."""
        def work():
            added = []
            for path in sorted(server.media_dir.iterdir()):
                if path.is_file() and path.suffix.lower() in VIDEO_SUFFIXES and ".part" not in path.suffixes:
                    with server.lock:
                        known = server.videos.find_by_path(path)
                    if known is None:
                        added.append(server.register(path).id)
            return added
        return JSONResponse({"added": await run_in_threadpool(work)})

    async def thumbnail(request):
        entry = server.entry(request.path_params["id"])
        path = server.videos.thumbnail(entry)
        if path is None:
            raise HTTPException(404)
        return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "no-cache"})

    async def media(request):
        entry = server.entry(request.path_params["id"])
        path = Path(entry.path)
        if not path.exists():
            raise HTTPException(404, "El archivo de vídeo no existe")
        media_type = mimetypes.guess_type(path.name)[0] or "video/mp4"
        if path.suffix.lower() in (".mov", ".m4v"):
            media_type = "video/mp4"  # Safari plays QuickTime/M4V files served as MP4
        return FileResponse(path, media_type=media_type)

    async def get_analysis(request):
        entry = server.entry(request.path_params["id"])
        path = entry.analysis_path
        if not path.exists():
            return JSONResponse({"document": None, "revision": None})
        try:
            document = await run_in_threadpool(analysis.load, path)
        except (OSError, analysis.FormatError) as exc:
            raise HTTPException(422, f"No se pudo leer el análisis: {exc}")
        return JSONResponse({"document": document, "revision": _revision(path)})

    async def put_analysis(request):
        entry = server.entry(request.path_params["id"])
        body = await request.json()
        document = body.get("document")
        try:
            analysis.check(document)
        except analysis.FormatError as exc:
            raise HTTPException(422, str(exc))
        path = entry.analysis_path

        def work():
            with server.lock:
                current = _revision(path)
                if not body.get("force") and current != body.get("revision"):
                    return current, False  # someone else (another iPad, the desktop app) saved in between
                analysis.save(path, document)
                return _revision(path), True

        revision, saved = await run_in_threadpool(work)
        if not saved:
            return JSONResponse({"error": "conflict", "revision": revision}, status_code=409)
        return JSONResponse({"revision": revision})

    async def export_table(request):
        entry = server.entry(request.path_params["id"])
        fmt = request.path_params["fmt"]
        if fmt not in ("csv", "xlsx"):
            raise HTTPException(404)
        path = entry.analysis_path
        if not path.exists():
            raise HTTPException(404, "Este vídeo todavía no tiene análisis")
        try:
            from ..exporter import tabular
        except ImportError as exc:
            raise HTTPException(501, f"Falta una dependencia en el servidor: {exc.name}")

        def work():
            document = analysis.load(path)
            events, _ = analysis.events_from_document(document)
            events.sort(key=lambda e: (e.start_ms, e.timestamp_ms, e.category))
            dashboard = analysis.dashboard_from_document(document)
            fd, out = tempfile.mkstemp(suffix=f".{fmt}")
            os.close(fd)
            if fmt == "csv":
                tabular.export_csv(out, events, dashboard, Path(entry.path).name)
            else:
                tabular.export_excel(out, events, dashboard, Path(entry.path).name)
            return out

        try:
            out = await run_in_threadpool(work)
        except ImportError as exc:
            raise HTTPException(501, f"Falta una dependencia en el servidor: {exc.name}")
        filename = f"{entry.title or Path(entry.path).stem} - eventos.{fmt}"
        media_type = ("text/csv" if fmt == "csv"
                      else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        return FileResponse(out, media_type=media_type, filename=filename,
                            background=BackgroundTask(Path(out).unlink, missing_ok=True))

    async def list_dashboards(request):
        def work():
            with server.lock:
                return [{"file": e.path.name, "name": e.name, "elements": e.elements, "events": e.events,
                         "error": e.error} for e in server.dashboards.entries()]
        return JSONResponse(await run_in_threadpool(work))

    async def get_dashboard(request):
        path = server.dashboards.path_for(Path(request.path_params["file"]).name)
        if path is None:
            raise HTTPException(404, "Tablero no encontrado")
        try:
            return JSONResponse(Dashboard.load(path).to_dict())
        except (OSError, DashboardError) as exc:
            raise HTTPException(422, str(exc))

    async def list_jobs(request):
        return JSONResponse([j.to_dict() for j in server.jobs.jobs()])

    async def interpret_voice(request):
        """Text dictated on the iPad → actions, with the same rules as the desktop (core.voice)."""
        body = await request.json()
        return JSONResponse({"actions": interpret_dictation(body)})

    async def ca_certificate(request):
        if server.ca_path is None or not Path(server.ca_path).exists():
            raise HTTPException(404, "Este servidor no usa un certificado propio")
        return FileResponse(server.ca_path, media_type="application/x-x509-ca-cert",
                            filename="CoachView-autoridad.crt")

    return [
        Route("/api/info", info),
        Route("/api/videos", list_videos),
        Route("/api/videos/scan", scan, methods=["POST"]),
        Route("/api/upload", upload, methods=["PUT", "POST"]),
        Route("/api/videos/{id}", get_video),
        Route("/api/videos/{id}", update_video, methods=["PATCH"]),
        Route("/api/videos/{id}", delete_video, methods=["DELETE"]),
        Route("/api/videos/{id}/opened", touch_video, methods=["POST"]),
        Route("/api/videos/{id}/thumbnail", thumbnail),
        Route("/api/videos/{id}/analysis", get_analysis),
        Route("/api/videos/{id}/analysis", put_analysis, methods=["PUT"]),
        Route("/api/videos/{id}/export.{fmt:str}", export_table),
        Route("/api/dashboards", list_dashboards),
        Route("/api/dashboards/{file}", get_dashboard),
        Route("/api/jobs", list_jobs),
        Route("/api/voice/interpret", interpret_voice, methods=["POST"]),
        Route("/ca.crt", ca_certificate),
        Route("/media/{id}", media),
        Mount("/", StaticFiles(directory=STATIC_DIR, html=True)),
    ]


# --- middleware ---------------------------------------------------------------

class PasswordMiddleware(BaseHTTPMiddleware):
    """HTTP Basic auth with a single shared password (any user name). Safari remembers it."""

    PUBLIC = {"/ca.crt"}   # the certificate to install on the iPad is not secret

    def __init__(self, app, password: str):
        super().__init__(app)
        self.password = password.encode()

    async def dispatch(self, request, call_next):
        if request.url.path in self.PUBLIC:
            return await call_next(request)
        header = request.headers.get("authorization", "")
        if header.lower().startswith("basic "):
            try:
                _user, _, given = base64.b64decode(header[6:]).partition(b":")
            except ValueError:
                given = b""
            if hmac.compare_digest(given, self.password):
                return await call_next(request)
        return Response("Contraseña necesaria", status_code=401,
                        headers={"WWW-Authenticate": 'Basic realm="CoachView", charset="UTF-8"'})


class NoCacheMiddleware(BaseHTTPMiddleware):
    """The app's own files must be revalidated so an update reaches the iPad at once."""

    async def dispatch(self, request, call_next):
        response = await call_next(request)
        path = request.url.path
        if not path.startswith("/media/") and "cache-control" not in response.headers:
            response.headers["Cache-Control"] = "no-cache"
        return response


def _json_errors():
    async def http_error(request: Request, exc: HTTPException):
        return JSONResponse({"error": exc.detail}, status_code=exc.status_code)

    async def library_error(request: Request, exc: LibraryError):
        return JSONResponse({"error": str(exc)}, status_code=400)

    return {HTTPException: http_error, LibraryError: library_error}


EVENT_TARGET = "Evento"


def interpret_dictation(body: dict) -> list[dict]:
    """`body`: {text, events: [labels], descriptors: [{name, options, kind, min, max}], filled: [names]}.

    Events are always listened for; the descriptors are those of the event being edited, if any.
    Each action: {kind: "event" | "choose" | "clear" | "accept" | "cancel" | "pause" | "play" |
    "undo" | "stop", name, value}."""
    targets = [Target(EVENT_TARGET, [str(label) for label in body.get("events", [])])]
    for d in body.get("descriptors", []):
        kind = d.get("kind") or "buttons"
        targets.append(Target(str(d.get("name", "")), [str(o) for o in d.get("options", [])], kind,
                              int(d.get("min") or 0), int(d.get("max") or 0)))
    commands = dict(PLAYER_COMMANDS)
    if len(targets) > 1:
        commands.update(DIALOG_COMMANDS)
    actions = Interpreter(targets, commands=commands).interpret(str(body.get("text", "")), set(body.get("filled", [])))
    result = []
    for action in actions:
        kind = "event" if action.kind == "choose" and action.name == EVENT_TARGET else action.kind
        result.append({"kind": kind, "name": action.name, "value": action.value})
    return result


def create_app(data_dir, media_dir=None, password="", ffmpeg_path="", ca_path=None) -> Starlette:
    server = Server(data_dir, media_dir, ffmpeg_path)
    server.ca_path = ca_path
    middleware = [Middleware(NoCacheMiddleware)]
    if password:
        middleware.insert(0, Middleware(PasswordMiddleware, password=password))
    app = Starlette(routes=build_routes(server), middleware=middleware, exception_handlers=_json_errors())
    app.state.server = server
    return app
