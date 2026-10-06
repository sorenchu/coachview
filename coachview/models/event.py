"""Tagged events and the clips derived from them."""

import uuid
from dataclasses import dataclass, field

POINT = "point"
DURATION = "duration"

# Point events have no duration of their own; their clip uses these margins.
DEFAULT_POINT_BEFORE_MS = 3000
DEFAULT_POINT_AFTER_MS = 3000


@dataclass
class Event:
    category_id: str            # id of the dashboard button that created it
    category: str               # button label at tagging time
    kind: str                   # POINT | DURATION
    timestamp_ms: int           # moment the button was pressed
    start_ms: int
    end_ms: int
    color: str = "#0a84ff"
    qualifiers: dict[str, str] = field(default_factory=dict)   # descriptor name -> option
    location: tuple[float, float] | None = None                 # normalized pitch coords (0..1)
    drawings: list[str] = field(default_factory=list)           # ids of attached annotations
    id: str = field(default_factory=lambda: uuid.uuid4().hex)

    @property
    def duration_ms(self) -> int:
        return self.end_ms - self.start_ms

    def clip_range(self, point_before_ms=DEFAULT_POINT_BEFORE_MS,
                   point_after_ms=DEFAULT_POINT_AFTER_MS, duration_ms=None) -> tuple[int, int]:
        """Video range to show for this event."""
        if self.kind == POINT:
            start = self.timestamp_ms - point_before_ms
            end = self.timestamp_ms + point_after_ms
        else:
            start, end = self.start_ms, self.end_ms
        start = max(0, start)
        if duration_ms:
            end = min(end, duration_ms)
        return start, max(start, end)

    def copy(self) -> "Event":
        return Event.from_dict(self.to_dict())

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "category_id": self.category_id,
            "category": self.category,
            "kind": self.kind,
            "timestamp_ms": self.timestamp_ms,
            "start_ms": self.start_ms,
            "end_ms": self.end_ms,
            "color": self.color,
            "qualifiers": dict(self.qualifiers),
            "location": list(self.location) if self.location else None,
            "drawings": list(self.drawings),
        }

    @classmethod
    def from_dict(cls, data: dict) -> "Event":
        location = data.get("location")
        return cls(
            id=str(data.get("id") or uuid.uuid4().hex),
            category_id=str(data.get("category_id", "")),
            category=str(data["category"]),
            kind=data.get("kind", POINT) if data.get("kind") in (POINT, DURATION) else POINT,
            timestamp_ms=int(data["timestamp_ms"]),
            start_ms=int(data.get("start_ms", data["timestamp_ms"])),
            end_ms=int(data.get("end_ms", data["timestamp_ms"])),
            color=str(data.get("color", "#0a84ff")),
            qualifiers={str(k): str(v) for k, v in (data.get("qualifiers") or {}).items()},
            location=(float(location[0]), float(location[1])) if location else None,
            drawings=[str(d) for d in data.get("drawings", [])],
        )


def format_time(ms: int) -> str:
    sign = "-" if ms < 0 else ""
    s, ms = divmod(abs(int(ms)), 1000)
    m, s = divmod(s, 60)
    h, m = divmod(m, 60)
    if h:
        return f"{sign}{h}:{m:02}:{s:02}.{ms // 100}"
    return f"{sign}{m:02}:{s:02}.{ms // 100}"
