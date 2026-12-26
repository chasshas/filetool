import { editor } from "./editors.js";
import { api, h, reorder, size, sortable, toast } from "./lib.js";

const $ = (id) => document.getElementById(id);
const state = { files: [], off: new Set(), op: null, folder: localStorage.getItem("folder") || "", jobs: [], current: null };
const KIND = { hwp: "한글", pdf: "PDF", image: "이미지", video: "영상", audio: "오디오", office: "오피스", archive: "압축", folder: "폴더", other: "기타" };
const TONE = { files: "archive" };
let catalog;

const attempt = (work) => async (...args) => {
  try {
    return await work(...args);
  } catch (e) {
    toast(e.message);
  }
};
const chosen = () => state.files.filter((f) => !state.off.has(f.path));

// ── 파일 목록 ──────────────────────────────────────
const add = attempt(async (paths) => {
  const { files, errors } = await api("add", { paths });
  for (const file of files) {
    state.off.delete(file.path);
    const i = state.files.findIndex((f) => f.path === file.path);
    if (i >= 0) state.files[i] = file;
    else state.files.push(file);
  }
  if (errors.length) toast(errors.join("\n"));
  refresh();
});
window.addPaths = add;

const pickFiles = attempt(async () => {
  if (!catalog.canPick) return $("path-input").focus();
  const { paths } = await api("pick", { what: "files" });
  if (paths.length) await add(paths);
});

function drawFiles() {
  $("clear").hidden = !state.files.length;
  $("files").replaceChildren(...(state.files.length ? state.files.map((file, i) => {
    const el = h("li", { title: file.path },
      h("input", { type: "checkbox", checked: !state.off.has(file.path), "aria-label": `${file.name} 선택`, onchange: (e) => {
        e.target.checked ? state.off.delete(file.path) : state.off.add(file.path);
        refresh();
      } }),
      h("span", { class: "tag", style: { color: `var(--${file.kind === "folder" ? "other" : file.kind})` } }, file.ext.toUpperCase().slice(0, 4) || "폴더"),
      h("span", { class: "name" }, file.name, h("small", {}, file.kind === "folder" ? "폴더" : size(file.size))),
      h("button", { class: "quiet", "aria-label": `${file.name} 빼기`, onclick: () => { state.files.splice(i, 1); refresh(); } }, "✕"));
    sortable(el, i, (from, to) => { reorder(state.files, from, to); refresh(); });
    return el;
  }) : [h("li", { class: "empty", style: { display: "block" } }, "아직 파일이 없습니다.")]));
  const kinds = [...new Set(state.files.map((f) => f.kind))];
  const on = new Set(chosen().map((f) => f.kind));
  $("kinds").replaceChildren(...(kinds.length < 2 ? [] : kinds.map((kind) => h("button", {
    "aria-pressed": String(on.size === 1 && on.has(kind)),
    onclick: () => {
      const alone = on.size === 1 && on.has(kind);
      state.off = new Set(alone ? [] : state.files.filter((f) => f.kind !== kind).map((f) => f.path));
      refresh();
    },
  }, `${KIND[kind]} ${state.files.filter((f) => f.kind === kind).length}`))));
}

// ── 기능 고르기 ─────────────────────────────────────
const fits = (op, files) => files.length >= op.min && files.every((f) =>
  f.kind === "folder" ? op.id === "files.compress" : !op.accepts.length || op.accepts.includes(f.ext));

function drawHome() {
  const files = chosen();
  const groups = h("div", { style: { display: "grid", gap: "22px" } });
  const search = h("input", { type: "search", placeholder: "기능 찾기", "aria-label": "기능 찾기", oninput: () => list() });
  const list = () => {
    const word = search.value.trim().toLowerCase();
    // 되돌리기는 이름을 바꾼 직후 결과 화면에서 바로 할 수 있다.
    const ops = catalog.operations.filter((op) => op.id !== "files.undo-rename" && (!files.length || fits(op, files))
      && (!word || `${op.title} ${op.summary} ${catalog.categories[op.category]}`.toLowerCase().includes(word)));
    groups.replaceChildren(...Object.entries(catalog.categories).map(([key, title]) => {
      const mine = ops.filter((op) => op.category === key);
      return mine.length ? h("section", { class: "group" }, h("h3", {}, title), h("div", { class: "ops" }, mine.map((op) => {
        const button = h("button", { onclick: () => choose(op) }, h("b", {}, op.title), h("span", {}, op.summary));
        button.style.setProperty("--tone", `var(--${TONE[key] || key})`);
        return button;
      }))) : null;
    }).filter(Boolean));
    if (!ops.length) groups.append(h("p", { class: "empty" }, word ? "맞는 기능이 없습니다." : "고른 파일들에 함께 쓸 수 있는 기능이 없습니다. 왼쪽에서 한 종류만 골라 보세요."));
  };
  list();
  const summary = files.length === 1 ? files[0].name : `파일 ${files.length}개`;
  $("main").replaceChildren(h("div", { class: "home" },
    files.length ? null : h("button", { class: "drop", onclick: pickFiles }, h("strong", {}, "파일을 여기로 끌어다 놓으세요"), h("span", {}, "눌러서 고를 수도 있습니다. 모든 처리는 이 PC 안에서만 합니다.")),
    h("div", { class: "search" }, h("h1", {}, files.length ? `${summary}, 무엇을 할까요?` : "할 수 있는 일"), search), groups));
}

const choose = attempt(async (op) => {
  if (!chosen().length) {
    state.op = op;
    await pickFiles();
    if (!chosen().length) state.op = null;
    return refresh();
  }
  state.op = op;
  state.current = null;
  refresh();
});

// ── 옵션 ──────────────────────────────────────────
function makeForm(op) {
  const values = {}, listeners = {}, any = [];
  for (const p of op.params) values[p.name] = p.default ?? "";
  return {
    get: (name) => values[name],
    set(name, value, from) {
      if (!(name in values) || values[name] === value) return;
      values[name] = value;
      (listeners[name] || []).forEach((f) => f(value, from));
      any.forEach((f) => f());
    },
    on: (name, f) => (listeners[name] ??= []).push(f),
    onAny: (f) => any.push(f),
    values: () => Object.fromEntries(Object.entries(values).filter(([, v]) => v !== "" && v != null)),
  };
}

function field(p, form) {
  const id = `opt-${p.name}`;
  const help = p.help ? h("small", {}, p.help) : null;
  const wrap = (input) => h("div", { class: "field" }, h("label", { for: id }, p.label, p.required ? " *" : ""), input, help);
  if (p.kind === "bool") {
    const input = h("input", { type: "checkbox", id, checked: form.get(p.name) === true, onchange: () => form.set(p.name, input.checked, "field") });
    return h("div", { class: "field" }, h("div", { class: "check" }, input, h("label", { for: id }, p.label)), help);
  }
  if (p.kind === "choice" && p.choices.length <= 4 && p.default) {
    return h("div", { class: "field", role: "radiogroup", "aria-label": p.label }, h("span", { class: "label" }, p.label),
      h("div", { class: "choices" }, p.choices.map(([value, label]) => h("label", {},
        h("input", { type: "radio", name: id, checked: form.get(p.name) === value, onchange: () => form.set(p.name, value, "field") }), label))), help);
  }
  if (p.kind === "choice") {
    const input = h("select", { id, onchange: () => form.set(p.name, input.value, "field") },
      p.default ? null : h("option", { value: "" }, p.required ? "고르세요" : "선택 안 함"),
      p.choices.map(([value, label]) => h("option", { value, selected: value === p.default }, label)));
    return wrap(input);
  }
  const type = { int: "number", float: "number", color: "color", password: "password" }[p.kind] || "text";
  const input = h("input", {
    id, type, value: String(form.get(p.name) ?? ""), autocomplete: "off", spellcheck: "false",
    min: p.min == null ? null : String(p.min), max: p.max == null ? null : String(p.max), step: p.kind === "float" ? "any" : null,
    oninput: () => form.set(p.name, input.value, "field"),
  });
  form.on(p.name, (value, from) => { if (from !== "field") input.value = value; });
  if (p.kind !== "path") return wrap(input);
  return wrap(h("div", { class: "inline" }, input, h("button", { disabled: !catalog.canPick, onclick: attempt(async () => {
    const { paths } = await api("pick", { what: "file" });
    if (paths[0]) form.set(p.name, paths[0], "pick");
  }) }, "고르기")));
}

// 편집 화면에서 직접 다루므로 옵션 칸에는 보이지 않게 하는 것들
const HIDDEN = { "files.rename": ["apply"], "hwp.fill": ["values"], "image.crop": ["ratio"], "video.crop": ["ratio"], "pdf.organize": ["pages", "rotate"] };

function drawWork() {
  const op = state.op, files = chosen(), form = makeForm(op);
  const stage = h("div", { class: "stage" }), result = h("div", { id: "result" });
  const where = h("div", { class: "where" });
  const drawWhere = () => where.replaceChildren(state.folder ? state.folder : "원본 파일 옆", h("div", { class: "links" },
    h("button", { class: "quiet", disabled: !catalog.canPick, onclick: attempt(async () => {
      const { paths } = await api("pick", { what: "folder" });
      if (paths[0]) saveTo(paths[0]);
    }) }, "폴더 고르기"),
    state.folder ? h("button", { class: "quiet", onclick: () => saveTo("") }, "원본 옆으로") : null));
  const saveTo = (folder) => {
    state.folder = folder;
    localStorage.setItem("folder", folder);
    drawWhere();
  };
  drawWhere();
  const start = attempt(async () => {
    const params = form.values();
    if (op.id === "files.rename") params.apply = true;
    const missing = op.params.find((p) => p.required && !(p.name in params));
    if (missing) throw new Error(`${missing.label}을(를) 정해 주세요.`);
    run.disabled = true;
    try {
      const { id } = await api("run", { op: op.id, inputs: files.map((f) => f.path), params, folder: state.folder });
      state.current = id;
      await poll();
    } finally {
      run.disabled = false;
    }
  });
  const run = h("button", { class: "primary", onclick: start }, op.output === "data" && op.id !== "files.rename" ? "확인하기" : "실행");
  $("main").replaceChildren(h("div", { class: "work" },
    h("header", {}, h("button", { onclick: () => { state.op = null; refresh(); }, "aria-label": "기능 목록으로" }, "←"), h("h1", {}, op.title), h("p", {}, op.summary)),
    stage,
    h("div", { class: "panel" }, op.params.filter((p) => !(HIDDEN[op.id] || []).includes(p.name)).map((p) => field(p, form)),
      op.output === "data" ? null : h("div", { class: "save" }, h("b", {}, "저장 위치"), where), run, result)));
  editor(op, files, form, stage);
}

// ── 작업과 결과 ─────────────────────────────────────
const STATE = { waiting: "기다리는 중", running: "처리 중", done: "완료", failed: "실패", cancelled: "취소함" };
const busy = (job) => job.state === "waiting" || job.state === "running";
const base = (path) => path.split(/[\\/]/).pop();

function outcome(job) {
  const items = job.report?.results || [];
  const outputs = items.flatMap((r) => r.outputs || []);
  return { items, outputs, errors: [job.error, ...items.map((r) => r.error && `${base(r.inputs[0])}: ${r.error}`)].filter(Boolean), messages: items.map((r) => r.message).filter(Boolean) };
}

function links(job, outputs) {
  if (!outputs.length) return null;
  const open = (reveal) => attempt(() => api("open", { path: outputs[0], reveal }));
  return h("div", { class: "links" },
    outputs.length === 1 ? h("button", { class: "quiet", onclick: open(false) }, "열기") : null,
    h("button", { class: "quiet", onclick: open(true) }, "폴더 보기"),
    h("button", { class: "quiet", onclick: () => { state.files.forEach((f) => state.off.add(f.path)); state.op = null; add(outputs.slice(0, 500)); } }, "이어서 작업"),
    job.operation === "files.rename" ? h("button", { class: "quiet", onclick: attempt(async () => {
      state.current = (await api("run", { op: "files.undo-rename", inputs: outputs, params: {} })).id;
      await poll();
    }) }, "되돌리기") : null);
}

function drawJobs() {
  $("jobs").replaceChildren(...(state.jobs.length ? state.jobs.slice(0, 30).map((job) => {
    const { items, outputs, errors, messages } = outcome(job);
    const subject = items[0] ? base(items[0].inputs[0]) + (items.length > 1 ? ` 외 ${items.length - 1}개` : "") : job.message;
    return h("li", {}, h("div", { class: "row" }, h("b", {}, job.title), busy(job)
      ? h("button", { class: "quiet", onclick: attempt(() => api("cancel", { id: job.id })) }, "취소") : h("small", { class: job.state === "failed" ? "bad" : "" }, STATE[job.state])),
      busy(job) ? h("progress", { max: 1, value: job.progress }) : null, h("small", {}, subject),
      errors.length ? h("small", { class: "bad" }, errors[0]) : messages.length === 1 ? h("small", {}, messages[0]) : null, links(job, outputs));
  }) : [h("li", { class: "empty" }, "실행한 작업이 여기에 쌓입니다.")]));
}

function drawResult() {
  const el = $("result"), job = state.jobs.find((j) => j.id === state.current);
  if (!el || !job) return el?.replaceChildren();
  if (busy(job)) {
    return el.replaceChildren(h("progress", { max: 1, value: job.progress }), h("div", { class: "note" }, `${Math.round(job.progress * 100)}% ${job.message}`),
      h("button", { onclick: attempt(() => api("cancel", { id: job.id })) }, "취소"));
  }
  const { items, outputs, errors, messages } = outcome(job);
  if (job.state === "cancelled") return el.replaceChildren(h("div", { class: "note" }, "작업을 취소했습니다."));
  const rows = items.flatMap(({ data = {} }) => [
    ...(data.matches || []).map((m) => `${m.page}쪽: ${m.text}`),
    ...(data.fields || []).map((f) => `${f.name}${f.count > 1 ? ` ×${f.count}` : ""}${f.value ? ` = ${f.value}` : ""}`),
  ]);
  el.replaceChildren(h("div", { class: `result ${errors.length ? "failed" : ""}` },
    h("b", {}, errors.length ? (outputs.length ? "일부만 처리했습니다" : "처리하지 못했습니다") : "끝났습니다"),
    ...errors.slice(0, 5).map((e) => h("div", {}, e)), ...messages.slice(0, 5).map((m) => h("div", {}, m)),
    outputs.length ? h("div", {}, outputs.length === 1 ? base(outputs[0]) : `파일 ${outputs.length}개`) : null,
    rows.length ? h("ul", {}, rows.slice(0, 300).map((r) => h("li", {}, r))) : null, links(job, outputs)));
}

let polling = false, seen = new Set();
async function poll() {
  if (polling) return;
  polling = true;
  try {
    do {
      state.jobs = (await api("jobs")).jobs;
      for (const job of state.jobs.filter((j) => !busy(j) && !seen.has(j.id))) {
        seen.add(job.id);
        followRenames(job);
      }
      drawJobs();
      drawResult();
      if (state.jobs.some(busy)) await new Promise((r) => setTimeout(r, 300));
    } while (state.jobs.some(busy));
  } finally {
    polling = false;
  }
}

// 이름을 바꾸면 목록의 파일도 새 이름을 가리켜야 한다.
async function followRenames(job) {
  if (!["files.rename", "files.undo-rename"].includes(job.operation)) return;
  const { items, outputs } = outcome(job);
  if (!outputs.length) return;
  const { files } = await api("add", { paths: outputs });
  items[0].inputs.forEach((old, i) => {
    const at = state.files.findIndex((f) => f.path === old);
    if (at >= 0) state.files[at] = files[i];
  });
  drawFiles();
  const keep = state.current;
  if (state.op?.id === "files.rename") drawWork();
  state.current = keep;
  drawResult();
}

function refresh() {
  drawFiles();
  const files = chosen();
  if (state.op && files.length && !fits(state.op, files)) {
    const need = files.length < state.op.min ? `파일이 ${state.op.min}개 이상 필요합니다.` : `다룰 수 없는 파일이 섞여 있습니다. (가능: ${state.op.accepts.join(", ")})`;
    toast(`${state.op.title}: ${need}`);
    state.op = null;
  }
  if (!files.length) state.op = null;
  state.op ? drawWork() : drawHome();
  drawResult();
}

// ── 시작 ──────────────────────────────────────────
$("add").onclick = pickFiles;
$("clear").onclick = () => { state.files = []; state.off.clear(); refresh(); };
$("path-form").onsubmit = (e) => {
  e.preventDefault();
  const text = $("path-input").value.trim();
  if (text) add([text]);
  $("path-input").value = "";
};
const outside = (e) => e.dataTransfer?.types.includes("Files");
document.addEventListener("dragover", (e) => { if (outside(e)) { e.preventDefault(); document.body.classList.add("dragging"); } });
document.addEventListener("dragleave", (e) => { if (!e.relatedTarget) document.body.classList.remove("dragging"); });
document.addEventListener("drop", (e) => { document.body.classList.remove("dragging"); if (outside(e)) e.preventDefault(); });

catalog = await api("catalog");
$("add").hidden = !catalog.canPick;
$("path-form").hidden = catalog.canPick;
if (catalog.initial.length) await add(catalog.initial);
refresh();
await poll();
