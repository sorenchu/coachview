// Domain rules ported from the Python models (models/event.py, models/dashboard.py,
// models/pitch.py, core/event_manager.py) so files stay interchangeable with the desktop app.

import { uid } from "./util.js";

export const FORMAT = "coachview-annotations";
export const VERSION = 2;
export const REFERENCE_HEIGHT = 720;

export const POINT = "point";
export const DURATION = "duration";
export const DEFAULT_POINT_BEFORE_MS = 3000;
export const DEFAULT_POINT_AFTER_MS = 3000;

export const EVENT_POINT = "event_point";
export const EVENT_DURATION = "event_duration";
export const EVENT_TOGGLE = "event_toggle";
export const DESCRIPTOR = "descriptor";
export const PITCH = "pitch";
export const LABEL = "label";
export const EVENT_TYPES = [EVENT_POINT, EVENT_DURATION, EVENT_TOGGLE];
export const NUMBER = "number";

// --- events ------------------------------------------------------------------------

export function clipRange(event, settings, durationMs) {
  let start, end;
  if (event.kind === POINT) {
    start = event.timestamp_ms - (settings.point_before_ms ?? DEFAULT_POINT_BEFORE_MS);
    end = event.timestamp_ms + (settings.point_after_ms ?? DEFAULT_POINT_AFTER_MS);
  } else {
    start = event.start_ms;
    end = event.end_ms;
  }
  start = Math.max(0, start);
  if (durationMs) end = Math.min(end, durationMs);
  return [start, Math.max(start, end)];
}

export function sortEvents(events) {
  return events.sort((a, b) => a.start_ms - b.start_ms || a.timestamp_ms - b.timestamp_ms
    || a.category.localeCompare(b.category));
}

export function newEvent(element, kind, timestamp, start, end) {
  return {
    id: uid(32), category_id: element.id, category: element.label, kind,
    timestamp_ms: timestamp, start_ms: start, end_ms: end, color: element.color || "#0a84ff",
    qualifiers: {}, location: null, drawings: [],
  };
}

/** Event for a point/duration button pressed at `positionMs` (EventManager.tag). */
export function tagEvent(element, positionMs, durationMs) {
  const position = Math.max(0, Math.round(positionMs));
  if (element.type === EVENT_DURATION) {
    let end = position + (element.lag_ms ?? 5000);
    if (durationMs) end = Math.min(end, durationMs);
    return newEvent(element, DURATION, position, Math.max(0, position - (element.lead_ms ?? 5000)), end);
  }
  return newEvent(element, POINT, position, position, position);
}

/** Event closing an interactive recording (EventManager.stop_recording). */
export function recordingEvent(element, startMs, positionMs, durationMs) {
  let start = Math.min(startMs, positionMs);
  let end = Math.max(startMs, positionMs);
  start = Math.max(0, start - (element.lead_ms ?? 0));
  end += element.lag_ms ?? 0;
  if (durationMs) end = Math.min(end, durationMs);
  return newEvent(element, DURATION, start, start, end);
}

/** Ids of the drawings shown during an event's clip (EventManager._drawings_for). */
export function drawingsFor(event, annotations, settings, durationMs) {
  const [start, end] = clipRange(event, settings, durationMs);
  return annotations.filter((a) => a.timestamp_ms >= start && a.timestamp_ms <= end).map((a) => a.id);
}

// --- dashboards ------------------------------------------------------------------------

export const isEventElement = (element) => EVENT_TYPES.includes(element.type);

export function eventButtons(dashboard) {
  return (dashboard?.elements || []).filter(isEventElement);
}

export function descriptors(dashboard) {
  return (dashboard?.elements || []).filter((e) => e.type === DESCRIPTOR);
}

export function pitchElement(dashboard) {
  return (dashboard?.elements || []).find((e) => e.type === PITCH) || null;
}

/** The button that created `event` (by id, or by name if the dashboard was rebuilt). */
export function eventElement(dashboard, event) {
  const elements = dashboard?.elements || [];
  let element = elements.find((e) => e.id === event.category_id);
  if (!element || !isEventElement(element)) {
    element = eventButtons(dashboard).find((e) => e.label === event.category) || null;
  }
  return element;
}

/** Whether a descriptor/pitch is asked for events of `source` (unknown events get everything). */
export function applies(element, source) {
  const list = element.applies_to || [];
  return list.length === 0 || !source || list.includes(source.id);
}

export function descriptorsFor(dashboard, event) {
  const source = eventElement(dashboard, event);
  return descriptors(dashboard).filter((d) => applies(d, source));
}

export function numberValues(element) {
  const values = [];
  for (let n = element.min_value ?? 0; n <= (element.max_value ?? 15); n++) values.push(String(n));
  return values;
}

// --- pitch (models/pitch.py) -----------------------------------------------------------

export const RUGBY = "rugby";
export const FOOTBALL = "football";
const PITCH_DEFAULTS = { [RUGBY]: [100, 70, 10], [FOOTBALL]: [105, 68, 0] };

export function pitchSpec(element) {
  const sport = element?.sport || RUGBY;
  const [length, width, inGoal] = PITCH_DEFAULTS[sport] || PITCH_DEFAULTS[RUGBY];
  const spec = {
    sport,
    length_m: element?.length_m ?? length,
    width_m: element?.width_m ?? width,
    in_goal_m: element?.in_goal_m ?? inGoal,
  };
  spec.in_goal = sport === RUGBY ? spec.in_goal_m : 0;
  spec.total_length = spec.length_m + 2 * spec.in_goal;
  return spec;
}

export function pitchPrimitives(spec) {
  return spec.sport === FOOTBALL ? football(spec) : rugby(spec);
}

function rugby(spec) {
  const g = spec.in_goal, L = spec.length_m, W = spec.width_m, T = spec.total_length;
  const leftTry = g, rightTry = g + L, mid = g + L / 2;
  const out = [];
  if (g) out.push(["rect", 0, 0, g, W, "fill"], ["rect", T - g, 0, g, W, "fill"]);
  out.push(["rect", 0, 0, T, W, "solid"]);
  for (const x of [leftTry, rightTry, leftTry + 22, rightTry - 22, mid]) out.push(["line", x, 0, x, W, "solid"]);
  for (const x of [mid - 10, mid + 10, leftTry + 5, rightTry - 5]) out.push(["line", x, 0, x, W, "dashed"]);
  for (const y of [5, 15, W - 15, W - 5]) out.push(["line", leftTry + 5, y, rightTry - 5, y, "dashed"]);
  for (const x of [leftTry, rightTry]) out.push(["line", x, W / 2 - 2.8, x, W / 2 + 2.8, "post"]);
  out.push(["dot", mid, W / 2, "solid"]);
  return out;
}

function football(spec) {
  const L = spec.length_m, W = spec.width_m, cy = W / 2;
  const out = [
    ["rect", 0, 0, L, W, "solid"],
    ["line", L / 2, 0, L / 2, W, "solid"],
    ["circle", L / 2, cy, 9.15, "solid"],
    ["dot", L / 2, cy, "solid"],
  ];
  for (const left of [true, false]) {
    out.push(["rect", left ? 0 : L - 16.5, cy - 20.16, 16.5, 40.32, "solid"]);
    out.push(["rect", left ? 0 : L - 5.5, cy - 9.16, 5.5, 18.32, "solid"]);
    out.push(["dot", left ? 11 : L - 11, cy, "solid"]);
  }
  return out;
}

// --- analysis documents ------------------------------------------------------------------

export function newDocument(video, dashboard) {
  return {
    format: FORMAT,
    version: VERSION,
    created: new Date().toISOString(),
    video: videoInfo(video),
    calibration: null,
    annotations: [],
    events: [],
    dashboard: dashboard || null,
    settings: { point_before_ms: DEFAULT_POINT_BEFORE_MS, point_after_ms: DEFAULT_POINT_AFTER_MS },
  };
}

export function videoInfo(video) {
  return {
    file: video.file,
    width: video.width,
    height: video.height,
    fps: Math.round(video.fps * 10000) / 10000,
    duration_ms: video.duration_ms,
  };
}
