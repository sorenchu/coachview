// Touch/pencil drawing tools (ported from core/drawing_tools.py, adapted to fingers:
// there is no hover, so multi-step shapes are built with taps and a hint bar with buttons).

import { BOX_KINDS, TRACK_KINDS, apply, dist, invert, normalizedBox } from "./geometry.js";
import { uid } from "./util.js";

export const TOOLS = [
  { id: "select", label: "Seleccionar", icon: "select" },
  { id: "pen", label: "Lápiz", icon: "pen" },
  { id: "arrow", label: "Flecha", icon: "arrow" },
  { id: "curve_arrow", label: "Flecha curva", icon: "curve_arrow" },
  { id: "line", label: "Línea", icon: "line" },
  { id: "curve", label: "Curva", icon: "curve" },
  { id: "rect", label: "Rectángulo", icon: "rect" },
  { id: "ellipse", label: "Elipse", icon: "ellipse" },
  { id: "polygon", label: "Polígono", icon: "polygon" },
  { id: "spotlight", label: "Foco", icon: "spotlight" },
  { id: "spotlight_polygon", label: "Foco libre", icon: "spotlight_polygon" },
  { id: "text", label: "Texto", icon: "text" },
  { id: "distance", label: "Distancia", icon: "distance" },
  { id: "angle", label: "Ángulo", icon: "angle" },
  { id: "area", label: "Área", icon: "area" },
  { id: "calibrate", label: "Calibrar", icon: "calibrate" },
];

const MIN_SIZE = 6;       // in units: smaller drags are accidental taps
const CLOSE_DISTANCE = 28; // screen pixels to the first vertex that closes a polygon

const CALIBRATION_STYLE = { color: "#ffcc00", width: 3, dashed: true, filled: false, font_size: 28, hold_ms: 0 };

function snapAngle(start, end, step = 15) {
  const length = dist(start, end);
  const angle = Math.round(Math.atan2(end[1] - start[1], end[0] - start[0]) / (step * Math.PI / 180)) * step * Math.PI / 180;
  return [start[0] + length * Math.cos(angle), start[1] + length * Math.sin(angle)];
}

function squareCorner(start, end) {
  const side = Math.max(Math.abs(end[0] - start[0]), Math.abs(end[1] - start[1]));
  return [start[0] + Math.sign(end[0] - start[0] || 1) * side, start[1] + Math.sign(end[1] - start[1] || 1) * side];
}

/**
 * `ctx` (the analysis view) provides: overlay, unit(), style(), frame(), frameTime(frame), annotations(),
 * selectedDrawing, selectDrawing(id), commitNew(ann), setCalibration(mpp), editText(ann, text),
 * askText(initial), askMeters(px), snapshot(), pushUndo(snapshot, label), changed(), render(), hint(text, buttons).
 */
export class ToolController {
  constructor(ctx) {
    this.ctx = ctx;
    this.tool = "select";
    this.preview = null;   // annotation being drawn
    this.state = null;     // per-tool progress
    this.drag = null;      // select tool: {kind: "move"|"point", ...}
  }

  setTool(tool) {
    this.cancel();
    this.tool = tool;
    this.updateHint();
  }

  newAnnotation(kind, points, style) {
    const frame = this.ctx.frame();
    return {
      id: uid(32), timestamp_ms: this.ctx.frameTime(frame), frame, type: kind, points,
      transform: { position: [0, 0], origin: [0, 0], rotation: 0, scale: 1 },
      scene_points: [], style: { ...(style || this.ctx.style()) }, attributes: {},
    };
  }

  busy() { return this.preview !== null || this.state !== null; }

  cancel() {
    this.preview = null;
    this.state = null;
    this.drag = null;
    this.updateHint();
    this.ctx.render();
  }

  tooSmall(a, b) {
    const limit = MIN_SIZE * this.ctx.unit();
    return Math.abs(b[0] - a[0]) < limit && Math.abs(b[1] - a[1]) < limit;
  }

  commit(ann) {
    this.preview = null;
    this.state = null;
    this.ctx.commitNew(ann);
    this.updateHint();
  }

  // --- pointer input (scene coordinates) ------------------------------------------------

  down(p, event) {
    const t = this.tool;
    if (t === "select") return this.selectDown(p, event);
    if (t === "pen") {
      this.preview = this.newAnnotation("freehand", [p]);
    } else if (["line", "arrow", "distance", "calibrate"].includes(t)) {
      this.state = { origin: p };
      this.preview = this.newAnnotation(t === "calibrate" ? "line" : t, [p, p], t === "calibrate" ? CALIBRATION_STYLE : null);
    } else if (t === "curve" || t === "curve_arrow") {
      if (this.state?.bending) {
        this.bend(p);
      } else {
        this.state = { p0: p, p2: p, bending: false };
        this.preview = this.newAnnotation(t, [p, p]);
      }
    } else if (BOX_KINDS.has(t)) {
      this.state = { origin: p };
      this.preview = this.newAnnotation(t, [p, p]);
    } else if (["polygon", "spotlight_polygon", "area", "angle"].includes(t)) {
      this.clickPoint(p);
    } else if (t === "text") {
      this.textAt(p);
      return;
    }
    this.ctx.render();
  }

  move(p, event) {
    const t = this.tool;
    if (t === "select") return this.selectMove(p, event);
    if (!this.preview) return;
    if (t === "pen") {
      const pts = this.preview.points;
      if (dist(pts[pts.length - 1], p) >= 1.5 * this.ctx.unit()) pts.push(p);
    } else if (["line", "arrow", "distance", "calibrate"].includes(t)) {
      const end = event.shiftKey ? snapAngle(this.state.origin, p) : p;
      this.preview.points = [this.state.origin, end];
    } else if (t === "curve" || t === "curve_arrow") {
      if (this.state.bending) this.bend(p);
      else {
        this.state.p2 = event.shiftKey ? snapAngle(this.state.p0, p) : p;
        this.preview.points = [this.state.p0, this.state.p2];
      }
    } else if (BOX_KINDS.has(t)) {
      const end = event.shiftKey ? squareCorner(this.state.origin, p) : p;
      this.preview.points = [this.state.origin, end];
    } else if (this.state?.points) {
      this.rubberBand(p);
    }
    this.ctx.render();
  }

  up(p, event) {
    const t = this.tool;
    if (t === "select") return this.selectUp(p, event);
    if (!this.preview) return;
    if (t === "pen") {
      const pts = this.preview.points;
      if (pts.length < 2) pts.push([p[0] + 0.01, p[1]]); // a tap leaves a dot
      this.commit(this.preview);
    } else if (["line", "arrow", "distance", "calibrate"].includes(t)) {
      const [a, b] = this.preview.points;
      if (this.tooSmall(a, b)) this.cancel();
      else if (t === "calibrate") {
        this.cancel();
        this.ctx.askMeters(dist(a, b));
      } else this.commit(this.preview);
    } else if (t === "curve" || t === "curve_arrow") {
      if (this.state.bending) {
        this.commit(this.preview);
      } else if (this.tooSmall(this.state.p0, this.state.p2)) {
        this.cancel();
      } else {
        this.state.bending = true;
        this.updateHint();
      }
    } else if (BOX_KINDS.has(t)) {
      const [a, b] = this.preview.points;
      if (this.tooSmall(a, b)) this.cancel();
      else {
        const [x, y, w, h] = normalizedBox(a, b);
        this.preview.points = [[x, y], [x + w, y + h]];
        this.commit(this.preview);
      }
    } else if (this.state?.points) {
      // Touch has no hover: the vertex goes where the finger is lifted.
      this.state.points[this.state.points.length - 1] = p;
      this.afterPoint();
    }
    this.ctx.render();
  }

  // --- curves -------------------------------------------------------------------------------

  bend(through) {
    const { p0, p2 } = this.state;
    // Control point chosen so the curve passes through the finger at t = 0.5.
    const control = [2 * through[0] - (p0[0] + p2[0]) / 2, 2 * through[1] - (p0[1] + p2[1]) / 2];
    this.preview.points = [p0, control, p2];
  }

  // --- click-built shapes: polygon, area, spotlight polygon, angle -------------------------------

  clickPoint(p) {
    const t = this.tool;
    if (!this.state) {
      this.state = { points: [p] };
      this.preview = this.newAnnotation(t, [p], null);
      this.preview.attributes.closed = false;
    } else {
      const pts = this.state.points;
      if (t !== "angle" && pts.length >= 3 && this.nearFirst(p)) {
        this.finishPolygon();
        return;
      }
      pts.push(p);
    }
    this.rubberBand(p);
  }

  rubberBand(p) {
    const pts = this.state.points;
    pts[pts.length - 1] = p;
    this.preview.points = pts.map((q) => [...q]);
  }

  afterPoint() {
    const pts = this.state.points;
    if (this.tool === "angle" && pts.length === 3) {
      this.preview.points = pts;
      this.commit(this.preview);
      return;
    }
    this.updateHint(); // the next tap adds a new vertex
  }

  nearFirst(p) {
    const scale = this.ctx.overlay.sceneScale();
    return dist(this.state.points[0], p) / scale <= CLOSE_DISTANCE;
  }

  finishPolygon() {
    const pts = [];
    for (const p of this.state.points) {
      if (!pts.length || dist(pts[pts.length - 1], p) > 0.5) pts.push(p);
    }
    if (pts.length < 3) {
      this.cancel();
      return;
    }
    this.preview.points = pts;
    this.preview.attributes.closed = true;
    this.commit(this.preview);
    this.ctx.render();
  }

  removeLastPoint() {
    if (!this.state?.points) return;
    if (this.state.points.length > 1) {
      this.state.points.pop();
      this.preview.points = this.state.points.map((q) => [...q]);
      this.updateHint();
      this.ctx.render();
    } else this.cancel();
  }

  // --- text --------------------------------------------------------------------------------------

  async textAt(p) {
    const hit = this.hitTest(p);
    if (hit && hit.type === "text") {
      this.ctx.selectDrawing(hit.id);
      await this.ctx.editText(hit);
      return;
    }
    const text = await this.ctx.askText("");
    if (!text) return;
    const ann = this.newAnnotation("text", []);
    ann.transform.position = p;
    ann.attributes.text = text;
    this.ctx.commitNew(ann);
  }

  // --- selection, moving and point editing ----------------------------------------------------------

  hitTest(p, event) {
    if (event) {
      const handle = event.target.closest?.("[data-handle]");
      if (handle) return { handle: Number(handle.dataset.handle) };
    }
    const [x, y] = event ? [event.clientX, event.clientY] : [null, null];
    if (x === null) {
      // Programmatic: use the drawing whose bounds contain the point.
      return this.ctx.visibleAnnotations().reverse().find((a) => {
        const b = this.ctx.boundsOf(a);
        return b && p[0] >= b[0] && p[0] <= b[2] && p[1] >= b[1] && p[1] <= b[3];
      }) || null;
    }
    for (const node of document.elementsFromPoint(x, y)) {
      const group = node.closest?.("[data-ann]");
      if (group) return this.ctx.annotationById(group.dataset.ann);
    }
    return null;
  }

  selectDown(p, event) {
    const hit = this.hitTest(p, event);
    const selected = this.ctx.selectedDrawing();
    if (hit && hit.handle !== undefined && selected) {
      this.drag = { kind: "point", index: hit.handle, ann: selected, snapshot: this.ctx.snapshot(), moved: false };
      return;
    }
    if (hit && hit.id) {
      this.ctx.selectDrawing(hit.id);
      if (TRACK_KINDS.has(hit.type)) return; // tracks move with the player
      this.drag = { kind: "move", ann: hit, last: p, snapshot: this.ctx.snapshot(), moved: false };
    } else {
      this.ctx.selectDrawing(null);
    }
  }

  selectMove(p) {
    const drag = this.drag;
    if (!drag) return;
    if (drag.kind === "move") {
      const dx = p[0] - drag.last[0], dy = p[1] - drag.last[1];
      if (!drag.moved && Math.hypot(dx, dy) < 2 * this.ctx.overlay.sceneScale()) return;
      const pos = drag.ann.transform.position || [0, 0];
      drag.ann.transform.position = [pos[0] + dx, pos[1] + dy];
      drag.last = p;
    } else {
      const matrix = this.ctx.overlay.matrixAt(drag.ann, this.ctx.frame());
      if (!matrix) return;
      drag.ann.points[drag.index] = apply(invert(matrix), p);
    }
    drag.moved = true;
    this.ctx.render();
  }

  selectUp() {
    const drag = this.drag;
    this.drag = null;
    if (drag?.moved) {
      if (drag.kind === "point" && BOX_KINDS.has(drag.ann.type)) {
        const [a, b] = drag.ann.points;
        const [x, y, w, h] = normalizedBox(a, b);
        drag.ann.points = [[x, y], [x + w, y + h]];
      }
      this.ctx.pushUndo(drag.snapshot, drag.kind === "move" ? "Mover dibujo" : "Editar puntos");
      this.ctx.changed();
    }
  }

  // --- hints ---------------------------------------------------------------------------------------------

  updateHint() {
    const t = this.tool;
    const n = this.state?.points?.length ?? 0;
    const buttons = [];
    let text = "";
    if (t === "select") text = "Toca un dibujo para seleccionarlo · arrástralo para moverlo · los círculos mueven sus puntos";
    else if (t === "pen") text = "Dibuja a mano alzada";
    else if (t === "line" || t === "arrow") text = "Arrastra desde el inicio hasta el final";
    else if (t === "distance") text = "Arrastra de un punto a otro para medir la distancia";
    else if (t === "calibrate") text = "Arrastra a lo largo de una distancia conocida (p. ej. de la línea de 22 a la de 10)";
    else if (t === "curve" || t === "curve_arrow") {
      text = this.state?.bending ? "Arrastra para curvar; al soltar se termina" : "Arrastra desde el inicio hasta el final de la curva";
    } else if (t === "rect" || t === "ellipse") text = "Arrastra para dibujar";
    else if (t === "spotlight") text = "Arrastra sobre la zona a iluminar; el resto se oscurece";
    else if (t === "text") text = "Toca donde quieras escribir · toca un texto para editarlo";
    else if (t === "angle") {
      const steps = ["el extremo de la primera línea", "el vértice del ángulo", "el extremo de la segunda línea"];
      text = `Paso ${Math.min(n + 1, 3)} de 3: toca ${steps[Math.min(n, 2)]}`;
    } else {
      text = n === 0 ? "Toca para colocar el primer vértice"
        : n < 3 ? `Vértice ${n + 1}: toca donde va`
          : "Toca para otro vértice, o toca el primero para cerrar";
      if (n >= 3) buttons.push({ label: "✓ Cerrar", action: () => this.finishPolygon() });
    }
    if (n > 0) buttons.push({ label: "Quitar punto", action: () => this.removeLastPoint() });
    if (this.busy()) buttons.push({ label: "Cancelar", action: () => this.cancel() });
    this.ctx.hint(text, buttons);
  }
}
