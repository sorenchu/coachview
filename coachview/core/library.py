"""On-disk libraries in the data folder:

    <data>/dashboards/*.json   one dashboard template per file
    <data>/videos.json         catalogue of videos with match metadata
    <data>/thumbnails/<id>.jpg video thumbnails
"""

import json
import os
import re
import shutil
import uuid
from dataclasses import asdict, dataclass, field, fields
from datetime import datetime
from pathlib import Path

from ..exporter.ffmpeg_wrapper import find_ffmpeg, make_thumbnail, probe
from ..models import analysis
from ..models.dashboard import Dashboard, DashboardError, default_dashboard


class LibraryError(ValueError):
    pass


def _write_atomic(path: Path, text: str):
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def _slug(name: str) -> str:
    slug = re.sub(r"[^\w\- ]+", "", name, flags=re.UNICODE).strip()
    return re.sub(r"\s+", " ", slug) or "tablero"


# --- dashboards -------------------------------------------------------------

@dataclass
class DashboardEntry:
    path: Path
    name: str
    elements: int
    events: int
    modified: datetime
    error: str = ""


class DashboardLibrary:
    def __init__(self, directory):
        self.directory = Path(directory)

    def ensure(self):
        """Create the folder and seed it with the default rugby dashboard on first use."""
        self.directory.mkdir(parents=True, exist_ok=True)
        if not any(self.directory.glob("*.json")):
            self.save(default_dashboard())

    def entries(self) -> list[DashboardEntry]:
        self.ensure()
        result = []
        for path in sorted(self.directory.glob("*.json")):
            modified = datetime.fromtimestamp(path.stat().st_mtime)
            try:
                d = Dashboard.load(path)
                result.append(DashboardEntry(path, d.name, len(d.elements), len(d.event_buttons()), modified))
            except (OSError, DashboardError, ValueError, TypeError) as exc:
                result.append(DashboardEntry(path, path.stem, 0, 0, modified, str(exc)))
        return sorted(result, key=lambda e: e.name.lower())

    def names(self) -> set[str]:
        return {e.name for e in self.entries() if not e.error}

    def path_for(self, file_name: str) -> Path | None:
        path = self.directory / file_name if file_name else None
        return path if path and path.exists() else None

    def find(self, name: str) -> Path | None:
        return next((e.path for e in self.entries() if e.name == name and not e.error), None)

    def load(self, path) -> Dashboard:
        return Dashboard.load(path)

    def unique_name(self, name: str) -> str:
        taken = self.names()
        candidate, n = name, 2
        while candidate in taken:
            candidate = f"{name} ({n})"
            n += 1
        return candidate

    def _new_path(self, name: str) -> Path:
        base = _slug(name)
        path, n = self.directory / f"{base}.json", 2
        while path.exists():
            path = self.directory / f"{base}-{n}.json"
            n += 1
        return path

    # CRUD
    def create(self, name: str, base: Dashboard | None = None) -> Path:
        name = name.strip()
        if not name:
            raise LibraryError("El nombre no puede estar vacío")
        if name in self.names():
            raise LibraryError(f"Ya existe un tablero llamado «{name}»")
        dashboard = base.copy() if base is not None else Dashboard()
        dashboard.name = name
        return self.save(dashboard)

    def save(self, dashboard: Dashboard, path=None) -> Path:
        self.directory.mkdir(parents=True, exist_ok=True)
        path = Path(path) if path else self._new_path(dashboard.name)
        _write_atomic(path, json.dumps(dashboard.to_dict(), ensure_ascii=False, indent=2))
        return path

    def rename(self, path, new_name: str) -> Path:
        new_name = new_name.strip()
        dashboard = self.load(path)
        if not new_name:
            raise LibraryError("El nombre no puede estar vacío")
        if new_name != dashboard.name and new_name in self.names():
            raise LibraryError(f"Ya existe un tablero llamado «{new_name}»")
        dashboard.name = new_name
        new_path = self._new_path(new_name) if _slug(new_name) != Path(path).stem else Path(path)
        self.save(dashboard, new_path)
        if new_path != Path(path):
            Path(path).unlink()
        return new_path

    def duplicate(self, path) -> Path:
        dashboard = self.load(path)
        return self.create(self.unique_name(f"{dashboard.name} (copia)"), dashboard)

    def delete(self, path):
        Path(path).unlink(missing_ok=True)

    def import_file(self, source) -> Path:
        dashboard = Dashboard.load(source)  # validates the file
        dashboard.name = self.unique_name(dashboard.name)
        return self.save(dashboard)

    def export(self, path, destination):
        shutil.copyfile(path, destination)


# --- videos -----------------------------------------------------------------

@dataclass
class VideoEntry:
    path: str
    title: str = ""
    date: str = ""            # match date, YYYY-MM-DD
    home: str = ""            # home team
    away: str = ""            # away team
    competition: str = ""
    notes: str = ""
    duration_ms: int = 0
    width: int = 0
    height: int = 0
    fps: float = 0.0
    added: str = ""
    last_opened: str = ""
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])

    @property
    def exists(self) -> bool:
        return Path(self.path).exists()

    @property
    def match(self) -> str:
        if self.home and self.away:
            return f"{self.home} – {self.away}"
        return self.home or self.away

    @property
    def analysis_path(self) -> Path:
        return analysis.sidecar_path(self.path)


EDITABLE_FIELDS = ("title", "date", "home", "away", "competition", "notes")


class VideoLibrary:
    FORMAT = "coachview-videos"

    def __init__(self, data_dir, ffmpeg_path=""):
        self.data_dir = Path(data_dir)
        self.file = self.data_dir / "videos.json"
        self.thumbnails = self.data_dir / "thumbnails"
        self.ffmpeg_path = ffmpeg_path
        self._entries: dict[str, VideoEntry] = {}
        self.reload()

    def reload(self):
        self._entries = {}
        if not self.file.exists():
            return
        try:
            data = json.loads(self.file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise LibraryError(f"No se pudo leer {self.file}: {exc}") from exc
        known = {f.name for f in fields(VideoEntry)}
        for item in data.get("videos", []):
            entry = VideoEntry(**{k: v for k, v in item.items() if k in known})
            self._entries[entry.id] = entry

    def _save(self):
        self.data_dir.mkdir(parents=True, exist_ok=True)
        data = {"format": self.FORMAT, "version": 1, "videos": [asdict(e) for e in self._entries.values()]}
        _write_atomic(self.file, json.dumps(data, ensure_ascii=False, indent=2))

    # queries
    def entries(self) -> list[VideoEntry]:
        return sorted(self._entries.values(), key=lambda e: (e.date or "", e.added), reverse=True)

    def get(self, video_id) -> VideoEntry | None:
        return self._entries.get(video_id)

    def find_by_path(self, path) -> VideoEntry | None:
        target = str(Path(path).resolve())
        return next((e for e in self._entries.values() if e.path == target), None)

    def thumbnail(self, entry) -> Path | None:
        path = self.thumbnails / f"{entry.id}.jpg"
        return path if path.exists() else None

    @staticmethod
    def analysis_summary(entry) -> tuple[int, int] | None:
        """(events, drawings) saved for the video, or None without an analysis file."""
        path = entry.analysis_path
        if not path.exists():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return len(data.get("events") or []), len(data.get("annotations") or [])
        except (OSError, json.JSONDecodeError, AttributeError):
            return None

    # CRUD
    def add(self, path) -> VideoEntry:
        """Add a video (or return the existing entry for that file)."""
        path = Path(path).resolve()
        existing = self.find_by_path(path)
        if existing:
            return existing
        if not path.exists():
            raise LibraryError(f"No existe el archivo {path}")
        stamp = datetime.fromtimestamp(path.stat().st_mtime)
        entry = VideoEntry(path=str(path), title=path.stem, date=stamp.date().isoformat(),
                           added=datetime.now().isoformat(timespec="seconds"))
        self._probe(entry)
        self._entries[entry.id] = entry
        self._save()
        return entry

    def _probe(self, entry):
        ffmpeg, ffprobe = find_ffmpeg(self.ffmpeg_path)
        if ffprobe:
            info = probe(entry.path, ffprobe)
            entry.duration_ms = info.get("duration_ms", 0)
            entry.width, entry.height = info.get("width", 0), info.get("height", 0)
            entry.fps = info.get("fps", 0.0)
        if ffmpeg:
            self.thumbnails.mkdir(parents=True, exist_ok=True)
            at = min(2.0, entry.duration_ms / 2000) if entry.duration_ms else 0
            make_thumbnail(entry.path, self.thumbnails / f"{entry.id}.jpg", ffmpeg, at)

    def update(self, video_id, **values) -> VideoEntry:
        entry = self._entries[video_id]
        for name, value in values.items():
            if name not in EDITABLE_FIELDS:
                raise LibraryError(f"Campo no editable: {name}")
            setattr(entry, name, str(value).strip())
        if not entry.title:
            entry.title = Path(entry.path).stem
        self._save()
        return entry

    def relink(self, video_id, new_path) -> VideoEntry:
        """Point an entry at a moved/renamed file (its analysis file is moved along if possible)."""
        entry = self._entries[video_id]
        new_path = Path(new_path).resolve()
        other = self.find_by_path(new_path)
        if other and other.id != video_id:
            raise LibraryError(f"Ese archivo ya está en la biblioteca como «{other.title}»")
        old_analysis = entry.analysis_path
        entry.path = str(new_path)
        new_analysis = entry.analysis_path
        if old_analysis.exists() and not new_analysis.exists():
            shutil.move(old_analysis, new_analysis)
        self._probe(entry)
        self._save()
        return entry

    def touch(self, video_id):
        entry = self._entries.get(video_id)
        if entry:
            entry.last_opened = datetime.now().isoformat(timespec="seconds")
            self._save()

    def remove(self, video_id, delete_analysis=False):
        """Remove from the catalogue. The video file itself is never deleted."""
        entry = self._entries.pop(video_id, None)
        if entry is None:
            return
        (self.thumbnails / f"{entry.id}.jpg").unlink(missing_ok=True)
        if delete_analysis:
            entry.analysis_path.unlink(missing_ok=True)
        self._save()

