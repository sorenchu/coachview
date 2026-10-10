"""Plan an MP4 export of clips, optionally with the drawings burned in."""

from ..exporter.ffmpeg_wrapper import Segment

NONE = "none"
FREEZE = "freeze"     # hold the annotated frame with the drawings, then continue
OVERLAY = "overlay"   # show the drawings on top of the running video
MODES = {FREEZE: "Congelar la imagen con el dibujo", OVERLAY: "Superponer el dibujo sobre el vídeo"}

MIN_SEGMENT_MS = 40  # shorter pieces (about one frame) are dropped


def drawings_in(clips, drawing_times):
    """Timestamps from `drawing_times` that fall inside any clip."""
    return sorted({t for t in drawing_times if any(s <= t <= e for s, e in clips)})


def _until(t, duration, clip_end, single_frame_ms):
    """Absolute end of a drawing's on-screen time inside a clip."""
    if duration < 0:
        return clip_end
    return min(clip_end, t + (duration if duration > 0 else single_frame_ms))


def plan(clips, drawings, mode=FREEZE, hold_ms=3000, freezes=None) -> list[Segment]:
    """Build the export segments.

    `clips`: [(start_ms, end_ms)].
    `drawings`: [(timestamp_ms, png, duration_ms)] — one transparent image per group of drawings
    made on the same frame with the same on-screen duration (0 = that frame only, -1 = until hidden).
    `freezes`: {timestamp_ms: png} with everything visible at that frame (freeze mode).
    `hold_ms`: length of each freeze; in overlay mode, also how long single-frame drawings show.
    """
    freezes = freezes or {}
    segments = []
    drawings = sorted(drawings, key=lambda d: d[0])
    for start, end in clips:
        if mode == NONE or not drawings:
            segments.append(Segment(start, end))
            continue
        # Drawings made before the clip that are still on screen when it starts.
        carried = [(png, _until(t, d, end, 0)) for t, png, d in drawings
                   if t < start and (d < 0 or t + d > start)]
        inside = [(t, png, d) for t, png, d in drawings if start <= t <= end]
        if mode == OVERLAY:
            overlays = [(png, 0, until - start) for png, until in carried]
            overlays += [(png, t - start, _until(t, d, end, hold_ms) - start) for t, png, d in inside]
            segments.append(Segment(start, end, overlays=overlays))
            continue
        cursor = start
        for t in sorted({t for t, _png, _d in inside}):
            if t - cursor >= MIN_SEGMENT_MS:
                segments.append(_running(cursor, t, carried))
            segments.append(Segment(t, t, freeze_ms=hold_ms, image=freezes.get(t)))
            carried = [(png, until) for png, until in carried if until > t]
            carried += [(png, _until(t, d, end, 0)) for tt, png, d in inside if tt == t and d != 0]
            cursor = t
        if end - cursor >= MIN_SEGMENT_MS:
            segments.append(_running(cursor, end, carried))
    return [seg for seg in segments if seg.duration_ms >= MIN_SEGMENT_MS]


def _running(start, end, carried) -> Segment:
    """Plain video between start and end with the still-visible drawings on top."""
    overlays = [(png, 0, min(end, until) - start) for png, until in carried if until > start]
    return Segment(start, end, overlays=overlays)
