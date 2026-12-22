"""Typed application settings stored with QSettings."""

from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QObject, QSettings, QStandardPaths, Signal


def default_data_dir() -> str:
    # GenericDataLocation + fixed folder name, so the location does not depend on how the app was launched.
    base = QStandardPaths.writableLocation(QStandardPaths.GenericDataLocation) or str(Path.home() / ".local" / "share")
    return str(Path(base) / "CoachView")


@dataclass(frozen=True)
class Option:
    key: str
    default: object
    type: type


OPTIONS = {
    # General
    "data_dir": Option("app/data_dir", "", str),                 # "" = default location
    "reopen_last_video": Option("app/reopen_last_video", False, bool),
    "last_video": Option("app/last_video", "", str),
    "autosave_minutes": Option("app/autosave_minutes", 0, int),  # 0 = off
    "prefer_x11": Option("app/prefer_x11", True, bool),          # XWayland on Wayland desktops
    # Playback
    "default_speed": Option("playback/default_speed", 1.0, float),
    "volume": Option("playback/volume", 1.0, float),
    "muted": Option("playback/muted", False, bool),
    "window_geometry": Option("window/geometry", "", str),
    "window_state": Option("window/state", "", str),
    "video_detached": Option("window/video_detached", False, bool),
    "dashboard_fit": Option("window/dashboard_fit", True, bool),
    "video_window_geometry": Option("window/video_geometry", "", str),
    "freeze_drawings": Option("playback/freeze_drawings", False, bool),
    "seek_step_s": Option("playback/seek_step_s", 5.0, float),
    "mode_key": Option("window/mode_key", "Tab", str),             # switches Estadísticas / Dibujo
    # Drawing
    "draw_color": Option("drawing/color", "#ff3b30", str),
    "draw_width": Option("drawing/width", 4.0, float),
    "draw_font_size": Option("drawing/font_size", 28, int),
    "draw_hold_ms": Option("drawing/hold_ms", 3000, int),
    "tool_styles": Option("drawing/tool_styles", "", str),        # JSON: tool -> style
    "drawing_presets": Option("drawing/presets", "", str),        # JSON: quick styles
    "tracking_algorithm": Option("drawing/tracking_algorithm", "csrt", str),   # "csrt" | "kcf"
    "tracking_run_s": Option("drawing/tracking_run_s", 10.0, float),
    # Tagging
    "default_dashboard": Option("tagging/default_dashboard", "", str),  # library file name
    "point_before_ms": Option("tagging/point_before_ms", 3000, int),
    "point_after_ms": Option("tagging/point_after_ms", 3000, int),
    "pause_on_tag": Option("tagging/pause_on_tag", True, bool),
    "ask_descriptors": Option("tagging/ask_descriptors", True, bool),
    "descriptor_autoclose": Option("tagging/descriptor_autoclose", False, bool),
    # With the video in its own window, the descriptor dialog opens over it and the video
    # stays in front afterwards (instead of bringing up the main window).
    "keep_video_front": Option("tagging/keep_video_front", True, bool),
    "voice_key": Option("tagging/voice_key", "F2", str),          # dictate descriptors in their dialog
    # Export
    "ffmpeg_path": Option("export/ffmpeg_path", "", str),             # "" = search PATH
    "video_crf": Option("export/video_crf", 20, int),
    "video_preset": Option("export/video_preset", "veryfast", str),
    "merge_overlaps": Option("export/merge_overlaps", True, bool),
    "export_drawings": Option("export/drawings", True, bool),
    "drawing_mode": Option("export/drawing_mode", "freeze", str),   # "freeze" | "overlay"
    "drawing_hold_s": Option("export/drawing_hold_s", 3.0, float),
}

PRESETS = ["ultrafast", "superfast", "veryfast", "faster", "fast", "medium", "slow", "slower"]


class AppSettings(QObject):
    """`settings.get("name")` / `settings.set("name", value)` over QSettings."""

    changed = Signal()

    def __init__(self, qsettings: QSettings | None = None, parent=None):
        super().__init__(parent)
        self.qsettings = qsettings if qsettings is not None else QSettings("CoachView", "CoachView")

    def get(self, name):
        option = OPTIONS[name]
        value = self.qsettings.value(option.key, option.default)
        if option.type is bool:
            # INI files store booleans as text.
            return value if isinstance(value, bool) else str(value).lower() in ("true", "1", "yes")
        try:
            return option.type(value)
        except (TypeError, ValueError):
            return option.default

    def set(self, name, value):
        self.qsettings.setValue(OPTIONS[name].key, value)

    def update(self, values: dict):
        for name, value in values.items():
            self.set(name, value)
        self.qsettings.sync()
        self.changed.emit()

    def reset(self):
        for name, option in OPTIONS.items():
            if name != "last_video":
                self.qsettings.remove(option.key)
        self.qsettings.sync()
        self.changed.emit()

    def defaults(self) -> dict:
        return {name: option.default for name, option in OPTIONS.items()}

    @property
    def data_dir(self) -> Path:
        return Path(self.get("data_dir") or default_data_dir())
