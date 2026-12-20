// Small DOM and formatting helpers shared by every view.

export function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs || {})) {
    if (value === undefined || value === null || value === false) continue;
    if (key === "class") node.className = value;
    else if (key === "style" && typeof value === "object") Object.assign(node.style, value);
    else if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else if (key === "dataset") Object.assign(node.dataset, value);
    else if (value === true) node.setAttribute(key, "");
    else node.setAttribute(key, value);
  }
  append(node, children);
  return node;
}

/** replaceChildren() that skips null/false (the DOM would insert them as text). */
export function fill(node, ...children) {
  node.replaceChildren();
  append(node, children);
  return node;
}

function append(node, children) {
  for (const child of children.flat()) {
    if (child === undefined || child === null || child === false) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
}

const SVG_NS = "http://www.w3.org/2000/svg";

export function svg(tag, attrs = {}, ...children) {
  const node = document.createElementNS(SVG_NS, tag);
  for (const [key, value] of Object.entries(attrs || {})) {
    if (value === undefined || value === null || value === false) continue;
    if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else node.setAttribute(key, value);
  }
  append(node, children);
  return node;
}

/** Same format as `models.event.format_time`: mm:ss.d or h:mm:ss.d */
export function formatTime(ms) {
  const sign = ms < 0 ? "-" : "";
  let rest = Math.abs(Math.trunc(ms));
  const tenths = Math.floor((rest % 1000) / 100);
  rest = Math.floor(rest / 1000);
  const s = rest % 60;
  const m = Math.floor(rest / 60) % 60;
  const h = Math.floor(rest / 3600);
  const pad = (n) => String(n).padStart(2, "0");
  return h ? `${sign}${h}:${pad(m)}:${pad(s)}.${tenths}` : `${sign}${pad(m)}:${pad(s)}.${tenths}`;
}

export function formatDuration(ms) {
  const minutes = Math.round(ms / 60000);
  if (minutes < 60) return `${minutes} min`;
  return `${Math.floor(minutes / 60)} h ${String(minutes % 60).padStart(2, "0")} min`;
}

export function uid(length = 32) {
  const bytes = new Uint8Array(Math.ceil(length / 2));
  crypto.getRandomValues(bytes);
  return Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("").slice(0, length);
}

export const clamp = (value, lo, hi) => Math.min(hi, Math.max(lo, value));

export function debounce(fn, ms) {
  let timer = null;
  const wrapped = (...args) => {
    clearTimeout(timer);
    timer = setTimeout(() => { timer = null; fn(...args); }, ms);
  };
  wrapped.flush = () => {
    if (timer !== null) { clearTimeout(timer); timer = null; fn(); }
  };
  wrapped.pending = () => timer !== null;
  return wrapped;
}

/** Text color readable on a background (same rule as the desktop dashboard). */
export function textColorFor(hex) {
  const { r, g, b } = parseColor(hex);
  const max = Math.max(r, g, b) / 255, min = Math.min(r, g, b) / 255;
  return (max + min) / 2 > 0.6 ? "#000000" : "#ffffff";
}

export function parseColor(hex) {
  const value = String(hex || "#000000").replace("#", "");
  const full = value.length === 3 ? value.split("").map((c) => c + c).join("") : value.slice(-6);
  const n = parseInt(full, 16) || 0;
  return { r: (n >> 16) & 255, g: (n >> 8) & 255, b: n & 255 };
}

export function rgba(hex, alpha) {
  const { r, g, b } = parseColor(hex);
  return `rgba(${r}, ${g}, ${b}, ${alpha})`;
}

// --- persistent per-device preferences -----------------------------------------

export const prefs = {
  get(key, fallback) {
    try {
      const raw = localStorage.getItem(`coachview.${key}`);
      return raw === null ? fallback : JSON.parse(raw);
    } catch {
      return fallback;
    }
  },
  set(key, value) {
    try { localStorage.setItem(`coachview.${key}`, JSON.stringify(value)); } catch { /* private mode */ }
  },
};

// --- keyboard ---------------------------------------------------------------------

/** Name stored for a key press: letters upper-cased ("D"), others as the browser names them ("Tab", "F2"). */
export function normalizeKey(event) {
  const key = event.key;
  if (!key || key === "Unidentified" || key === "Dead") return "";
  return key.length === 1 ? key.toUpperCase() : key;
}

const KEY_LABELS = { " ": "Espacio", Escape: "Esc", ArrowLeft: "←", ArrowRight: "→", ArrowUp: "↑", ArrowDown: "↓", Backspace: "⌫", Delete: "Supr", Enter: "Intro" };

export function keyLabel(key) {
  return KEY_LABELS[key] || key;
}

// --- feedback -------------------------------------------------------------------

let toastTimer = null;

export function toast(message, { error = false, ms = 2600 } = {}) {
  let box = document.getElementById("toast");
  if (!box) {
    box = el("div", { id: "toast", role: "status" });
    document.body.append(box);
  }
  box.textContent = message;
  box.classList.toggle("error", error);
  box.classList.add("visible");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => box.classList.remove("visible"), ms);
}

/**
 * Modal dialog. `fields`: [{name, label, type, value, options, min, max, step, placeholder}].
 * Resolves with {name: value} or null when cancelled.
 */
export function dialog({ title, message, fields = [], ok = "Aceptar", cancel = "Cancelar", danger = false }) {
  return new Promise((resolve) => {
    const inputs = {};
    const form = el("form", { class: "dialog", method: "dialog" },
      el("h2", {}, title),
      message ? el("p", { class: "dialog-message" }, message) : null,
      ...fields.map((f) => {
        let input;
        if (f.type === "select") {
          input = el("select", { name: f.name },
            ...f.options.map((o) => el("option", { value: o.value, selected: String(o.value) === String(f.value) }, o.label)));
        } else if (f.type === "textarea") {
          input = el("textarea", { name: f.name, rows: 3, placeholder: f.placeholder });
          input.value = f.value ?? "";
        } else if (f.type === "key") {
          return keyField(f, inputs);
        } else if (f.type === "checkbox") {
          input = el("input", { type: "checkbox", name: f.name, checked: !!f.value });
          inputs[f.name] = input;
          return el("label", { class: "field check" }, input, el("span", {}, f.label));
        } else {
          input = el("input", {
            type: f.type || "text", name: f.name, min: f.min, max: f.max, step: f.step,
            placeholder: f.placeholder, inputmode: f.inputmode, autocomplete: "off",
          });
          input.value = f.value ?? "";
        }
        inputs[f.name] = input;
        return el("label", { class: "field" }, el("span", {}, f.label), input);
      }),
      el("div", { class: "dialog-buttons" },
        cancel ? el("button", { type: "button", class: "btn", onclick: () => close(null) }, cancel) : null,
        el("button", { type: "submit", class: danger ? "btn danger" : "btn primary" }, ok)),
    );
    const backdrop = el("div", { class: "backdrop" }, form);
    form.addEventListener("submit", (event) => {
      event.preventDefault();
      const values = {};
      for (const [name, input] of Object.entries(inputs)) {
        values[name] = input.type === "checkbox" ? input.checked : input.value;
      }
      close(values);
    });
    backdrop.addEventListener("keydown", (event) => {
      if (event.key === "Escape") close(null);
      event.stopPropagation(); // keep app shortcuts out of text fields
    });
    function close(value) {
      backdrop.remove();
      resolve(value);
    }
    document.body.append(backdrop);
    const first = Object.values(inputs)[0];
    if (first) setTimeout(() => { first.focus(); if (first.select) first.select(); }, 30);
    else form.querySelector("button[type=submit]").focus();
  });
}

/**
 * Dialog field that captures one key press. Extra field options: `help` (text under it),
 * `reset` (default key) and `validate(key)` returning an error message or null.
 */
function keyField(f, inputs) {
  const button = el("button", { type: "button", class: "key-capture", value: f.value || "" });
  const error = el("div", { class: "field-error hidden" });
  let capturing = false;
  const show = () => {
    button.replaceChildren(
      el("kbd", {}, keyLabel(button.value) || "—"),
      el("span", { class: "muted" }, capturing ? "Pulsa una tecla…" : "Toca y pulsa otra tecla"));
    button.classList.toggle("capturing", capturing);
  };
  const setError = (text) => { error.textContent = text || ""; error.classList.toggle("hidden", !text); };
  button.addEventListener("click", () => { capturing = !capturing; setError(null); show(); });
  button.addEventListener("blur", () => { capturing = false; show(); });
  button.addEventListener("keydown", (event) => {
    if (!capturing) return;
    event.preventDefault();
    event.stopPropagation();
    if (event.key === "Escape") { capturing = false; show(); return; }
    if (event.metaKey || event.ctrlKey || event.altKey) { setError("Usa una tecla sola, sin ⌘, Ctrl ni Alt."); return; }
    const key = normalizeKey(event);
    if (!key || ["Shift", "Control", "Alt", "Meta", "CapsLock"].includes(key)) return;
    const problem = f.validate ? f.validate(key) : null;
    if (problem) { setError(problem); return; }
    button.value = key;
    capturing = false;
    show();
  });
  show();
  inputs[f.name] = button;
  const row = el("div", { class: "key-row" }, button,
    f.reset ? el("button", { type: "button", class: "btn", onclick: () => { button.value = f.reset; setError(null); show(); } }, "Restablecer") : null);
  return el("div", { class: "field key-field" },
    el("span", { class: "key-field-title" }, f.label),
    f.help ? el("span", {}, f.help) : null, row, error);
}

export async function confirmDialog(title, message, ok = "Aceptar", danger = false) {
  return (await dialog({ title, message, ok, danger })) !== null;
}

/** Popover menu anchored to `anchor`; items: [{label, action, disabled, danger}] or "-" separators. */
export function menu(anchor, items) {
  document.querySelectorAll(".menu").forEach((m) => m.remove());
  const box = el("div", { class: "menu", role: "menu" },
    ...items.map((item) => item === "-" ? el("hr") : el("button", {
      class: item.danger ? "danger" : "", disabled: item.disabled, role: "menuitem",
      onclick: () => { close(); item.action(); },
    }, item.label)));
  const backdrop = el("div", { class: "menu-backdrop", onpointerdown: (e) => { e.preventDefault(); close(); } });
  function close() { box.remove(); backdrop.remove(); }
  document.body.append(backdrop, box);
  const r = anchor.getBoundingClientRect();
  const width = box.offsetWidth, height = box.offsetHeight;
  box.style.left = `${clamp(r.right - width, 8, window.innerWidth - width - 8)}px`;
  const below = r.bottom + 4;
  box.style.top = `${below + height < window.innerHeight - 8 ? below : Math.max(8, r.top - height - 4)}px`;
}
