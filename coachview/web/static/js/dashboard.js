// Live tagging panel: renders a dashboard template as touch buttons (ui/dashboard_panel.py).

import { el, svg, textColorFor, clamp, formatTime } from "./util.js";
import {
  DESCRIPTOR, EVENT_DURATION, EVENT_TOGGLE, NUMBER, PITCH, applies, eventElement, isEventElement,
  pitchPrimitives, pitchSpec,
} from "./model.js";

const NO_VALUE = "—";
const MIN_SCALE = 0.6;
const MAX_SCALE = 2.5;
const LONG_PRESS_MS = 600;

function durationCaption(element) {
  if (element.type === EVENT_TOGGLE) return "⏺ inicio / fin";
  return `−${(element.lead_ms ?? 5000) / 1000}s / +${(element.lag_ms ?? 5000) / 1000}s`;
}

export class DashboardPanel {
  /** `callbacks`: {onEvent(element), onCancelRecording(element), onQualifier(name, value), onLocation(x, y)} */
  constructor(container, callbacks) {
    this.container = container;
    this.callbacks = callbacks;
    this.dashboard = null;
    this.event = null;
    this.inner = el("div", { class: "dash-inner" });
    container.append(this.inner);
    this.buttons = new Map();      // element id -> button
    this.descriptorViews = new Map(); // descriptor label -> {element, node, show(value)}
    this.pitch = null;
    this.recording = new Set();
    new ResizeObserver(() => this.fit()).observe(container);
  }

  setDashboard(dashboard) {
    this.dashboard = dashboard;
    this.inner.replaceChildren();
    this.buttons.clear();
    this.descriptorViews.clear();
    this.pitch = null;
    this.recording.clear();
    this.placed = [];
    for (const element of dashboard?.elements || []) {
      const node = this.build(element);
      node.classList.add("dash-el");
      this.inner.append(node);
      this.placed.push({ element, node });
    }
    this.headers = descriptorHeaders(dashboard?.elements || []);
    this.showEvent(this.event, this.others || []);
  }

  /** Size of the visible part (descriptors are hidden while no event is being edited). */
  updateDesign() {
    let width = 0, height = 0;
    for (const { element, node } of this.placed) {
      if (node.classList.contains("hidden")) continue;
      width = Math.max(width, element.x + element.w);
      height = Math.max(height, element.y + element.h);
    }
    this.design = { width: width + 4, height: height + 4 };
    this.fit();
  }

  fit() {
    if (!this.design || !this.design.width) return;
    const available = this.container.clientWidth - 16;
    if (available <= 0) return;
    const scale = clamp(available / this.design.width, MIN_SCALE, MAX_SCALE);
    const font = 13 * clamp(scale, 0.95, 1.6);
    this.inner.style.width = `${this.design.width * scale}px`;
    this.inner.style.height = `${this.design.height * scale}px`;
    this.inner.style.fontSize = `${font}px`;
    for (const { element, node } of this.placed) {
      Object.assign(node.style, {
        left: `${element.x * scale}px`, top: `${element.y * scale}px`,
        width: `${Math.max(1, element.w * scale - 3)}px`, height: `${Math.max(1, element.h * scale - 3)}px`,
      });
    }
  }

  build(element) {
    if (isEventElement(element)) return this.buildEventButton(element);
    if (element.type === DESCRIPTOR) return this.buildDescriptor(element);
    if (element.type === PITCH) return this.buildPitch(element);
    return el("div", { class: "dash-label", style: { color: element.color, borderColor: element.color } }, element.label);
  }

  buildEventButton(element) {
    const color = element.color || "#0a84ff";
    const caption = element.type === EVENT_DURATION || element.type === EVENT_TOGGLE ? durationCaption(element) : "";
    const button = el("button", {
      class: "dash-event", type: "button",
      style: { background: color, color: textColorFor(color) },
    },
    el("span", { class: "dash-event-label" }, element.label),
    caption ? el("span", { class: "dash-event-caption" }, caption) : null,
    element.hotkey ? el("span", { class: "dash-key" }, element.hotkey) : null);
    let timer = null, longPressed = false;
    button.addEventListener("pointerdown", () => {
      longPressed = false;
      if (element.type !== EVENT_TOGGLE) return;
      timer = setTimeout(() => {
        if (this.recording.has(element.id)) {
          longPressed = true;
          this.callbacks.onCancelRecording(element);
        }
      }, LONG_PRESS_MS);
    });
    const clear = () => clearTimeout(timer);
    button.addEventListener("pointerup", clear);
    button.addEventListener("pointerleave", clear);
    button.addEventListener("pointercancel", clear);
    button.addEventListener("contextmenu", (e) => e.preventDefault());
    button.addEventListener("click", () => {
      if (longPressed) return;
      this.callbacks.onEvent(element);
    });
    this.buttons.set(element.id, button);
    return button;
  }

  buildDescriptor(element) {
    const color = element.color || "#5856d6";
    const title = el("div", { class: "dash-desc-title", style: { color } }, element.label);
    const node = el("div", { class: "dash-desc" }, title);
    let show;
    if (element.display === NUMBER) {
      const min = element.min_value ?? 0, max = element.max_value ?? 15;
      let current = null;
      const value = el("button", { type: "button", class: "num-value", onclick: () => emit(null) }, NO_VALUE);
      const emit = (v) => this.callbacks.onQualifier(element.label, v === null ? null : String(v));
      const minus = el("button", {
        type: "button", class: "num-step", onclick: () => emit(current === null ? null : (current - 1 < min ? null : current - 1)),
      }, "−");
      const plus = el("button", {
        type: "button", class: "num-step", onclick: () => emit(current === null ? min : Math.min(max, current + 1)),
      }, "+");
      node.append(el("div", { class: "num-row" }, minus, value, plus));
      show = (v) => {
        const n = v === null || v === undefined || v === "" ? null : Number(v);
        current = Number.isFinite(n) ? n : null;
        value.textContent = current === null ? NO_VALUE : String(current);
      };
    } else if (element.display === "dropdown") {
      const select = el("select", {
        class: "dash-select",
        onchange: () => this.callbacks.onQualifier(element.label, select.value || null),
      }, el("option", { value: "" }, NO_VALUE),
      ...(element.options || []).map((o) => el("option", { value: o.label }, o.hotkey ? `${o.label}  [${o.hotkey}]` : o.label)));
      node.append(select);
      show = (v) => { select.value = v ?? ""; };
    } else {
      const columns = Math.max(1, Math.floor(element.w / 90));
      const grid = el("div", { class: "dash-options", style: { gridTemplateColumns: `repeat(${columns}, 1fr)` } });
      const optionButtons = new Map();
      for (const option of element.options || []) {
        const button = el("button", {
          type: "button", class: "dash-option",
          style: { "--opt-color": color, "--opt-text": textColorFor(color) },
          onclick: () => this.callbacks.onQualifier(element.label,
            button.classList.contains("checked") ? null : option.label),
        }, option.label, option.hotkey ? el("span", { class: "dash-key" }, option.hotkey) : null);
        optionButtons.set(option.label, button);
        grid.append(button);
      }
      node.append(grid);
      show = (v) => {
        for (const [label, button] of optionButtons) button.classList.toggle("checked", label === v);
      };
    }
    this.descriptorViews.set(element.label, { element, node, show });
    return node;
  }

  buildPitch(element) {
    const spec = pitchSpec(element);
    const T = spec.total_length, W = spec.width_m;
    const m = 2;
    const grass = element.color || "#2e7d32";
    const root = svg("svg", {
      class: "dash-pitch", viewBox: `${-m} ${-m} ${T + 2 * m} ${W + 2 * m}`, preserveAspectRatio: "xMidYMid meet",
    });
    root.append(svg("rect", { x: -m, y: -m, width: T + 2 * m, height: W + 2 * m, fill: grass }));
    const lw = Math.max(0.25, T / 320);
    const line = "rgba(255,255,255,0.86)";
    for (const prim of pitchPrimitives(spec)) {
      const [kind] = prim;
      const style = prim[prim.length - 1];
      if (kind === "rect") {
        const [, x, y, w, h] = prim;
        root.append(svg("rect", style === "fill"
          ? { x, y, width: w, height: h, fill: "rgba(0,0,0,0.13)" }
          : { x, y, width: w, height: h, fill: "none", stroke: line, "stroke-width": lw }));
      } else if (kind === "line") {
        const [, x1, y1, x2, y2] = prim;
        root.append(svg("line", {
          x1, y1, x2, y2, stroke: style === "post" ? "#ffffff" : line,
          "stroke-width": style === "post" ? lw * 2.5 : lw, "stroke-linecap": style === "post" ? "round" : "butt",
          "stroke-dasharray": style === "dashed" ? `${lw * 4} ${lw * 2}` : null,
        }));
      } else if (kind === "circle") {
        const [, cx, cy, r] = prim;
        root.append(svg("circle", { cx, cy, r, fill: "none", stroke: line, "stroke-width": lw }));
      } else if (kind === "dot") {
        const [, x, y] = prim;
        root.append(svg("circle", { cx: x, cy: y, r: lw * 1.5, fill: line }));
      }
    }
    const markers = svg("g", { "pointer-events": "none" });
    root.append(markers);
    root.addEventListener("click", (event) => {
      if (!this.event) return;
      const ctm = root.getScreenCTM();
      if (!ctm) return;
      const p = new DOMPoint(event.clientX, event.clientY).matrixTransform(ctm.inverse());
      if (p.x < 0 || p.y < 0 || p.x > T || p.y > W) return;
      this.callbacks.onLocation(+(p.x / T).toFixed(4), +(p.y / W).toFixed(4));
    });
    const node = el("div", { class: "dash-pitch-box" }, root);
    this.pitch = {
      element, node,
      show: (location, others) => {
        markers.replaceChildren(
          ...others.map(([x, y]) => svg("circle", { cx: x * T, cy: y * W, r: 0.9, fill: "rgba(255,255,255,0.35)" })),
          ...(location ? [svg("circle", {
            cx: location[0] * T, cy: location[1] * W, r: 1.8, fill: "#ffcc00", stroke: "#000", "stroke-width": 0.35,
          })] : []));
      },
    };
    return node;
  }

  /** Reflect the selected event. While analysing (nothing selected) only the event buttons
   *  show; selecting an event to edit shows the descriptors it asks for, with its values. */
  showEvent(event, others = [], editing = true) {
    this.event = event;
    this.others = others;
    this.editing = editing;
    const source = event && this.dashboard ? eventElement(this.dashboard, event) : null;
    // A just-tagged event whose descriptors are asked in the popup is selected without editing.
    const shown = editing ? event : null;
    for (const [name, view] of this.descriptorViews) {
      view.node.classList.toggle("hidden", !shown || !applies(view.element, source));
      view.show(event ? event.qualifiers[name] : null);
    }
    if (this.pitch) {
      this.pitch.node.classList.toggle("hidden", !shown || !applies(this.pitch.element, source));
      this.pitch.show(event?.location || null, others);
    }
    for (const { element, node } of this.placed || []) {
      if (this.headers?.has(element.id)) node.classList.toggle("hidden", !shown);
    }
    this.updateDesign();
  }

  /** `recordings`: Map element id -> start ms. Recording buttons show REC and the elapsed time. */
  showRecordings(recordings, positionMs) {
    for (const element of this.dashboard?.elements || []) {
      if (element.type !== EVENT_TOGGLE) continue;
      const button = this.buttons.get(element.id);
      if (!button) continue;
      const label = button.querySelector(".dash-event-caption");
      if (recordings.has(element.id)) {
        button.classList.add("recording");
        if (label) label.textContent = `⏺ REC ${formatTime(Math.max(0, positionMs - recordings.get(element.id)))}`;
      } else if (button.classList.contains("recording")) {
        button.classList.remove("recording");
        if (label) label.textContent = durationCaption(element);
      }
    }
    this.recording = new Set(recordings.keys());
  }

  flash(elementId) {
    const button = this.buttons.get(elementId);
    if (!button) return;
    button.classList.add("flash");
    setTimeout(() => button.classList.remove("flash"), 180);
  }

  /** [{key, element, option}] for keyboard shortcuts (external keyboard). */
  hotkeys() {
    const keys = [];
    for (const element of this.dashboard?.elements || []) {
      if (isEventElement(element) && element.hotkey) keys.push({ key: element.hotkey.toUpperCase(), element });
      if (element.type === DESCRIPTOR) {
        for (const option of element.options || []) {
          if (option.hotkey) keys.push({ key: option.hotkey.toUpperCase(), element, option: option.label });
        }
      }
    }
    return keys;
  }

  appliesToSelected(descriptor) {
    if (!this.event) return false;
    return applies(descriptor, eventElement(this.dashboard, this.event));
  }
}

/** Ids of the section labels whose section holds only descriptors or the pitch: the nearest
 *  elements below the label, across its width, are all of that kind. */
export function descriptorHeaders(elements) {
  const result = new Set();
  for (const label of elements) {
    if (isEventElement(label) || label.type === DESCRIPTOR || label.type === PITCH) continue;
    const below = elements.filter((e) => e !== label && e.y >= label.y + label.h - 2
      && e.x < label.x + label.w && e.x + e.w > label.x);
    if (!below.length) continue;
    const top = Math.min(...below.map((e) => e.y));
    const nearest = below.filter((e) => e.y <= top + 2);
    if (nearest.every((e) => e.type === DESCRIPTOR || e.type === PITCH)) result.add(label.id);
  }
  return result;
}

/**
 * The descriptors (and pitch) of one event, laid out in a column for the popup shown after
 * tagging (like the desktop's descriptor dialog). Uses the dashboard's own builders.
 * callbacks: onQualifier(name, value), onLocation(x, y).
 */
export class DescriptorForm {
  constructor(dashboard, event, callbacks) {
    this.dashboard = dashboard;
    this.event = event;
    this.callbacks = callbacks;
    this.descriptorViews = new Map();
    this.pitch = null;
    const source = eventElement(dashboard, event);
    this.node = el("div", { class: "descriptor-form" });
    for (const element of dashboard.elements || []) {
      if (element.type === DESCRIPTOR && applies(element, source)) this.node.append(this.buildDescriptor(element));
    }
    for (const element of dashboard.elements || []) {
      if (element.type === PITCH && applies(element, source)) this.node.append(this.buildPitch(element));
    }
  }

  get empty() { return !this.descriptorViews.size && !this.pitch; }

  show(qualifiers, location, others = []) {
    for (const [name, view] of this.descriptorViews) view.show(qualifiers[name] ?? null);
    this.pitch?.show(location || null, others);
  }
}
DescriptorForm.prototype.buildDescriptor = DashboardPanel.prototype.buildDescriptor;
DescriptorForm.prototype.buildPitch = DashboardPanel.prototype.buildPitch;
