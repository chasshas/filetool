// 화면 조각 만들기, 서버 호출, 값 해석.
export function h(tag, props = {}, ...children) {
  const el = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (value == null || value === false) continue;
    if (key.startsWith("on")) el.addEventListener(key.slice(2), value);
    else if (key === "style") Object.assign(el.style, value);
    else if (key in el && typeof value !== "string") el[key] = value;
    else el.setAttribute(key, value === true ? "" : value);
  }
  el.append(...children.flat().filter((c) => c != null && c !== false));
  return el;
}

export async function api(name, body = {}) {
  const response = await fetch(`/api/${name}`, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  });
  const data = await response.json();
  if (!response.ok) throw new Error(data.error);
  return data;
}

let timer;
export function toast(text) {
  const el = document.getElementById("toast");
  el.textContent = text;
  el.classList.add("show");
  clearTimeout(timer);
  timer = setTimeout(() => el.classList.remove("show"), 4200);
}

const query = (path, params) => new URLSearchParams({ path, ...params });
export const thumb = (file, params) => `/thumb?${query(file.path, { v: file.modified, ...params })}`;
export const source = (file, proxy) => `/${proxy ? "proxy" : "media"}?${query(file.path, { v: file.modified })}`;

export function size(bytes) {
  for (const unit of ["B", "KB", "MB"]) {
    if (bytes < 1000) return `${unit === "B" ? bytes : bytes.toFixed(1)}${unit}`;
    bytes /= 1000;
  }
  return `${bytes.toFixed(1)}GB`;
}

export function time(value) {
  const cs = Math.round(value * 100);
  const hour = Math.floor(cs / 360000), min = Math.floor(cs / 6000) % 60, sec = Math.floor(cs / 100) % 60, rest = cs % 100;
  const pad = (n) => String(n).padStart(2, "0");
  const tail = rest ? `.${pad(rest).replace(/0$/, "")}` : "";
  return hour ? `${hour}:${pad(min)}:${pad(sec)}${tail}` : `${min}:${pad(sec)}${tail}`;
}

export function seconds(text) {
  if (!/^\d+(:\d{1,2}){0,2}(\.\d+)?$/.test(String(text).trim())) return null;
  return String(text).trim().split(":").reduce((total, part) => total * 60 + Number(part), 0);
}

// [1,2,3,5] → "1-3,5"
export function ranges(pages) {
  const parts = [];
  for (const page of pages) {
    const last = parts.at(-1);
    if (last && page === last[1] + 1) last[1] = page;
    else parts.push([page, page]);
  }
  return parts.map(([a, b]) => (a === b ? a : `${a}-${b}`)).join(",");
}

export function unranges(text, count) {
  const pages = new Set();
  for (const part of String(text || "").split(",")) {
    const m = part.trim().match(/^(\d+)?(-)?(\d+)?$/);
    if (!m || !(m[1] || m[3])) continue;
    const from = Number(m[1] || 1), to = m[2] ? Number(m[3] || count) : from;
    for (let p = Math.min(from, to); p <= Math.min(Math.max(from, to), count); p++) pages.add(p);
  }
  return pages;
}

// 목록 순서를 끌어서 바꾼다. move(from, to)를 부른다.
export function sortable(el, index, move) {
  el.draggable = true;
  el.addEventListener("dragstart", (e) => {
    e.dataTransfer.setData("text/x-order", String(index));
    e.dataTransfer.effectAllowed = "move";
  });
  el.addEventListener("dragover", (e) => {
    if (!e.dataTransfer.types.includes("text/x-order")) return;
    e.preventDefault();
    el.classList.add("over");
  });
  el.addEventListener("dragleave", () => el.classList.remove("over"));
  el.addEventListener("drop", (e) => {
    el.classList.remove("over");
    const from = e.dataTransfer.getData("text/x-order");
    if (from !== "" && Number(from) !== index) move(Number(from), index);
  });
}

export function reorder(list, from, to) {
  list.splice(to, 0, ...list.splice(from, 1));
}
