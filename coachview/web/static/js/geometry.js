// Annotation geometry, ported from core/annotations.py. Everything is in video pixels
// ("scene" coordinates); `unit` = video height / 720 scales widths and fonts.

export const ARROW_KINDS = new Set(["arrow", "curve_arrow"]);
export const CURVE_KINDS = new Set(["curve", "curve_arrow"]);
export const BOX_KINDS = new Set(["rect", "ellipse", "spotlight"]);
export const CLOSED_KINDS = new Set(["rect", "ellipse", "polygon", "spotlight", "spotlight_polygon", "area"]);
export const SPOTLIGHT_KINDS = new Set(["spotlight", "spotlight_polygon", "track_spotlight"]);
export const MEASUREMENT_KINDS = new Set(["distance", "angle", "area"]);
export const TRACK_KINDS = new Set(["track", "track_spotlight"]);
export const SHAPE_KINDS = new Set(["freehand", "line", "arrow", "curve", "curve_arrow", "rect", "ellipse",
  "polygon", "spotlight", "spotlight_polygon", "distance", "angle", "area"]);

export const HOLD_FRAME = 0;
export const HOLD_ALWAYS = -1;
export const HOLD_EVENT = -2;

export const FILL_ALPHA = 70 / 255;
export const LABEL_SCALE = 0.6;
export const LINE_HEIGHT = 1.17; // font height / pixel size, close to Qt's metrics for sans fonts

export const KIND_NAMES = {
  freehand: "Trazo a mano", line: "Línea", arrow: "Flecha", curve: "Curva", curve_arrow: "Flecha curva",
  rect: "Rectángulo", ellipse: "Elipse", polygon: "Polígono", spotlight: "Foco", spotlight_polygon: "Foco libre",
  text: "Texto", distance: "Distancia", angle: "Ángulo", area: "Área", track: "Jugador seguido",
  track_spotlight: "Foco que sigue",
};

// --- affine matrices: [a, b, c, d, e, f] like SVG (x' = a x + c y + e, y' = b x + d y + f) ---

export const IDENTITY = [1, 0, 0, 1, 0, 0];

export function multiply(m, n) {
  return [
    m[0] * n[0] + m[2] * n[1], m[1] * n[0] + m[3] * n[1],
    m[0] * n[2] + m[2] * n[3], m[1] * n[2] + m[3] * n[3],
    m[0] * n[4] + m[2] * n[5] + m[4], m[1] * n[4] + m[3] * n[5] + m[5],
  ];
}

export function invert(m) {
  const det = m[0] * m[3] - m[1] * m[2] || 1e-12;
  return [m[3] / det, -m[1] / det, -m[2] / det, m[0] / det,
    (m[2] * m[5] - m[3] * m[4]) / det, (m[1] * m[4] - m[0] * m[5]) / det];
}

export const apply = (m, [x, y]) => [m[0] * x + m[2] * y + m[4], m[1] * x + m[3] * y + m[5]];

export const matrixAttr = (m) => `matrix(${m.map((v) => +v.toFixed(5)).join(" ")})`;

/** QGraphicsItem scene transform: T(pos) · T(origin) · R(rotation) · S(scale) · T(-origin). */
export function itemMatrix(transform, position) {
  const t = transform || {};
  const [px, py] = position || t.position || [0, 0];
  const [ox, oy] = t.origin || [0, 0];
  const s = t.scale ?? 1;
  const r = ((t.rotation ?? 0) * Math.PI) / 180;
  const a = s * Math.cos(r), b = s * Math.sin(r), c = -s * Math.sin(r), d = s * Math.cos(r);
  return [a, b, c, d, px + ox - (a * ox + c * oy), py + oy - (b * ox + d * oy)];
}

// --- helpers -----------------------------------------------------------------------------

export const dist = (p, q) => Math.hypot(q[0] - p[0], q[1] - p[1]);

export function polygonArea(points) {
  let total = 0;
  for (let i = 0; i < points.length; i++) {
    const [ax, ay] = points[i];
    const [bx, by] = points[(i + 1) % points.length];
    total += ax * by - bx * ay;
  }
  return Math.abs(total) / 2;
}

export function normalizedBox(p, q) {
  return [Math.min(p[0], q[0]), Math.min(p[1], q[1]), Math.abs(q[0] - p[0]), Math.abs(q[1] - p[1])];
}

/** Whether a shape annotation is closed (explicit attribute, else by kind). */
export function isClosed(ann) {
  const closed = ann.attributes?.closed;
  return typeof closed === "boolean" ? closed : CLOSED_KINDS.has(ann.type);
}

export const penWidth = (ann, unit) => (ann.style?.width ?? 4) * unit;

function quadPoint(p0, p1, p2, t) {
  const u = 1 - t;
  return [u * u * p0[0] + 2 * u * t * p1[0] + t * t * p2[0], u * u * p0[1] + 2 * u * t * p1[1] + t * t * p2[1]];
}

/** The shape's outline as a polyline (curves flattened); used by arrows and measurements. */
export function flatten(kind, points) {
  if (CURVE_KINDS.has(kind) && points.length === 3) {
    const out = [];
    for (let i = 0; i <= 32; i++) out.push(quadPoint(points[0], points[1], points[2], i / 32));
    return out;
  }
  return points;
}

const f = (v) => +v.toFixed(2);
const P = ([x, y]) => `${f(x)} ${f(y)}`;

/** SVG path data for `build_path(kind, points, closed)`. */
export function buildPath(kind, points, closed) {
  if (!points.length) return "";
  if ((BOX_KINDS.has(kind) || TRACK_KINDS.has(kind)) && points.length >= 2) {
    const [x, y, w, h] = normalizedBox(points[0], points[1]);
    if (kind === "rect") return `M${f(x)} ${f(y)}h${f(w)}v${f(h)}h${f(-w)}Z`;
    const rx = w / 2, ry = h / 2, cx = x + rx;
    return `M${f(cx)} ${f(y)}A${f(rx)} ${f(ry)} 0 1 1 ${f(cx)} ${f(y + h)}A${f(rx)} ${f(ry)} 0 1 1 ${f(cx)} ${f(y)}Z`;
  }
  if (CURVE_KINDS.has(kind) && points.length === 3) return `M${P(points[0])}Q${P(points[1])} ${P(points[2])}`;
  return `M${points.map(P).join("L")}${closed ? "Z" : ""}`;
}

export const polylinePath = (points) => (points.length ? `M${points.map(P).join("L")}` : "");

/** Body path and arrow head polygon (ShapeAnnotation._compute_parts). */
export function arrowParts(kind, points, unit, width) {
  const pts = flatten(kind, points);
  if (pts.length < 2) return { body: buildPath(kind, points, false), head: null };
  const pw = width * unit;
  const headLen = 3 * pw + 6 * unit;
  const tip = pts[pts.length - 1];
  let remaining = headLen;
  let i = pts.length - 1;
  let base = pts[0];
  while (i > 0) {
    const a = pts[i - 1], b = pts[i];
    const seg = dist(a, b);
    if (seg >= remaining && seg > 0) {
      base = [b[0] + (a[0] - b[0]) * (remaining / seg), b[1] + (a[1] - b[1]) * (remaining / seg)];
      break;
    }
    remaining -= seg;
    i -= 1;
  }
  const body = polylinePath([...pts.slice(0, Math.max(1, i)), base]);
  const dx = tip[0] - base[0], dy = tip[1] - base[1];
  const length = Math.hypot(dx, dy);
  if (!length) return { body, head: null };
  const ux = dx / length, uy = dy / length;
  const nx = -uy * headLen * 0.55, ny = ux * headLen * 0.55;
  const hb = [tip[0] - ux * headLen, tip[1] - uy * headLen];
  return { body, head: [tip, [hb[0] + nx, hb[1] + ny], [hb[0] - nx, hb[1] - ny]] };
}

/** Distance line with end ticks (DistanceItem._build_path). */
export function distancePath(points, unit, width) {
  let d = buildPath("line", points, false);
  if (points.length === 2) {
    const [a, b] = points;
    const dx = b[0] - a[0], dy = b[1] - a[1];
    const length = Math.hypot(dx, dy);
    if (length > 0) {
      const k = (1.5 * width * unit + 6 * unit) / length;
      const tx = -dy * k, ty = dx * k;
      for (const p of [a, b]) d += `M${P([p[0] - tx, p[1] - ty])}L${P([p[0] + tx, p[1] + ty])}`;
    }
  }
  return d;
}

// --- angles (QLineF.angle: counter-clockwise degrees on screen) -------------------------------

function lineAngle(p, q) {
  const deg = (Math.atan2(-(q[1] - p[1]), q[0] - p[0]) * 180) / Math.PI;
  return (deg + 360) % 360;
}

/** [start angle, span] with span in [0, 180] (AngleItem._angles). */
export function angleSpan(points) {
  const [a, v, c] = points;
  const start = lineAngle(v, a), end = lineAngle(v, c);
  const span = (((end - start) % 360) + 360) % 360;
  return span > 180 ? [end, 360 - span] : [start, span];
}

export function arcRadius(points, unit) {
  const [a, v, c] = points;
  return Math.max(1, Math.min(40 * unit, 0.4 * Math.min(dist(v, a), dist(v, c))));
}

const polar = (v, r, deg) => [v[0] + r * Math.cos((deg * Math.PI) / 180), v[1] - r * Math.sin((deg * Math.PI) / 180)];

export function arcPath(points, unit) {
  const [start, span] = angleSpan(points);
  const r = arcRadius(points, unit);
  const v = points[1];
  const p = polar(v, r, start), q = polar(v, r, start + span);
  return `M${P(v)}L${P(p)}A${f(r)} ${f(r)} 0 0 0 ${P(q)}Z`;
}

// --- measurements -------------------------------------------------------------------------------

export function formatLength(px, calibration) {
  const mpp = calibration?.meters_per_pixel;
  return mpp ? `${(px * mpp).toFixed(2)} m` : `${px.toFixed(0)} px`;
}

export function formatArea(px2, calibration) {
  const mpp = calibration?.meters_per_pixel;
  return mpp ? `${(px2 * mpp * mpp).toFixed(1)} m²` : `${px2.toFixed(0)} px²`;
}

/** {value, unit, text, anchor (item coords)} of a measurement, or null while incomplete. */
export function measurement(ann, matrix, unit, calibration) {
  const pts = ann.points || [];
  const mpp = calibration?.meters_per_pixel;
  if (ann.type === "distance" && pts.length === 2) {
    const px = dist(apply(matrix, pts[0]), apply(matrix, pts[1]));
    return {
      value: mpp ? px * mpp : px, unit: mpp ? "m" : "px", text: formatLength(px, calibration),
      anchor: [(pts[0][0] + pts[1][0]) / 2, (pts[0][1] + pts[1][1]) / 2],
    };
  }
  if (ann.type === "angle" && pts.length === 3) {
    const [start, span] = angleSpan(pts);
    const theta = start + span / 2;
    const r = arcRadius(pts, unit) + 14 * unit + 0.6 * (ann.style?.font_size ?? 28) * unit;
    return { value: span, unit: "°", text: `${span.toFixed(1)}°`, anchor: polar(pts[1], r, theta) };
  }
  if (ann.type === "area" && pts.length >= 3) {
    const px2 = polygonArea(pts.map((p) => apply(matrix, p)));
    const cx = pts.reduce((s, p) => s + p[0], 0) / pts.length;
    const cy = pts.reduce((s, p) => s + p[1], 0) / pts.length;
    return { value: mpp ? px2 * mpp * mpp : px2, unit: mpp ? "m²" : "px²", text: formatArea(px2, calibration), anchor: [cx, cy] };
  }
  return null;
}

// --- text metrics ----------------------------------------------------------------------------------

const measureCanvas = document.createElement("canvas").getContext("2d");
export const FONT_FAMILY = '-apple-system, "Helvetica Neue", Helvetica, Arial, sans-serif';

export function textWidth(text, px) {
  measureCanvas.font = `bold ${px}px ${FONT_FAMILY}`;
  return measureCanvas.measureText(text).width;
}

/** Layout of a text annotation in item coordinates (TextAnnotation). */
export function textLayout(ann, unit) {
  const px = Math.max(6, Math.round((ann.style?.font_size ?? 28) * unit));
  const margin = 6 * unit;
  const lines = String(ann.attributes?.text ?? "").split("\n");
  const lineHeight = px * LINE_HEIGHT;
  const width = Math.max(px * 0.5, ...lines.map((l) => textWidth(l, px))) + 2 * margin;
  const height = lines.length * lineHeight + 2 * margin;
  return { px, margin, lines, lineHeight, width, height };
}

// --- tracks -------------------------------------------------------------------------------------------

/** Frame-indexed view of a track's stored positions (core/project_io._track_from_dict). */
export function trackState(ann, frameMs) {
  const a = ann.attributes || {};
  const frame = (ms) => Math.round(Number(ms) / frameMs);
  const positions = new Map();
  for (const [t, x, y] of a.positions || []) positions.set(frame(t), [x, y]);
  const keys = [...positions.keys()].sort((p, q) => p - q);
  const start = frame(a.start_ms ?? (a.positions?.[0]?.[0] ?? 0));
  const end = a.end_ms !== null && a.end_ms !== undefined ? frame(a.end_ms) : null;
  const lastKnown = keys.length ? keys[keys.length - 1] : start;
  return { positions, keys, start, last: end !== null ? Math.min(lastKnown, end) : lastKnown };
}

export function trackPositionAt(state, frame) {
  if (!state.keys.length || frame < state.start || frame > state.last) return null;
  const exact = state.positions.get(frame);
  if (exact) return exact;
  const keys = state.keys;
  let lo = 0, hi = keys.length;
  while (lo < hi) { const mid = (lo + hi) >> 1; if (keys[mid] < frame) lo = mid + 1; else hi = mid; }
  if (lo === 0 || lo >= keys.length) return null;
  const a = keys[lo - 1], b = keys[lo];
  const t = (frame - a) / (b - a);
  const pa = state.positions.get(a), pb = state.positions.get(b);
  return [pa[0] + (pb[0] - pa[0]) * t, pa[1] + (pb[1] - pa[1]) * t];
}

// --- visibility ------------------------------------------------------------------------------------

export const annotationFrame = (ann, frameMs) => Math.round(ann.timestamp_ms / frameMs);

/** Whether a (non-track) drawing is shown at `frame` (annotations.visible_at). */
export function visibleAt(ann, frame, frameMs) {
  const own = annotationFrame(ann, frameMs);
  if (frame < own) return false;
  const hold = ann.style?.hold_ms ?? 0;
  if (hold === HOLD_ALWAYS) return true;
  return frame <= own + Math.max(0, Math.round(hold / frameMs));
}

/** Control points of a drawing in scene coordinates (for handles, bounds and saving). */
export function scenePoints(ann, matrix) {
  return (ann.points || []).map((p) => apply(matrix, p));
}

/** Axis-aligned scene bounds of a drawing, padded by its stroke. */
export function sceneBounds(ann, matrix, unit) {
  let pts;
  if (ann.type === "text") {
    const { width, height } = textLayout(ann, unit);
    pts = [[0, 0], [width, 0], [width, height], [0, height]].map((p) => apply(matrix, p));
  } else {
    let local = ann.points || [];
    if ((BOX_KINDS.has(ann.type) || TRACK_KINDS.has(ann.type)) && local.length >= 2) {
      const [x, y, w, h] = normalizedBox(local[0], local[1]);
      local = [[x, y], [x + w, y], [x + w, y + h], [x, y + h]];
    }
    pts = local.map((p) => apply(matrix, p));
  }
  if (!pts.length) return null;
  const pad = penWidth(ann, unit) / 2 + 4 * unit;
  const xs = pts.map((p) => p[0]), ys = pts.map((p) => p[1]);
  return [Math.min(...xs) - pad, Math.min(...ys) - pad, Math.max(...xs) + pad, Math.max(...ys) + pad];
}
