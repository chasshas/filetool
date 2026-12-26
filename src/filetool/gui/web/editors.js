// 작업마다 다른 왼쪽 편집 화면. 모두 form의 값을 읽고 쓴다.
import { api, h, ranges, reorder, seconds, sortable, source, thumb, time, unranges } from "./lib.js";

const NEEDS_PROXY = new Set(["avi", "wmv", "flv", "ts", "mts", "m2ts", "mpg", "mpeg", "wma", "aiff", "aif"]);
const TRIM = new Set(["video.cut", "video.gif", "video.extract-audio", "audio.cut"]);

export function editor(op, files, form, stage) {
  const file = files[0];
  const names = new Set(op.params.map((p) => p.name));
  const extra = files.length > 1 && op.mode === "each"
    ? h("p", { class: "note" }, `파일 ${files.length}개에 똑같이 적용합니다. 아래는 첫 파일입니다.`) : null;
  if (extra) stage.append(extra);
  if (op.id === "files.rename") return rename(files, form, stage);
  if (op.mode === "many") return order(files, stage);
  if (op.id === "hwp.fill") return fill(file, form, stage);
  if (names.has("rect")) return crop(file, form, stage, files.length > 1);
  if (TRIM.has(op.id)) return trim(file, form, stage);
  if (op.id === "video.snapshot") return snapshot(file, form, stage);
  if (op.id === "pdf.organize") return organize(file, form, stage);
  if (names.has("pages") && ["pdf", "hwp"].includes(file.kind)) return pick(file, form, stage);
  return look(file, stage);
}

function player(file, controls = true) {
  const kind = file.kind === "audio" ? "audio" : "video";
  const el = h(kind, { class: kind === "video" ? "media" : "", controls, preload: "auto" });
  const note = h("p", { class: "note", hidden: true }, "바로 재생할 수 없는 형식이라 미리보기를 만드는 중입니다…");
  let proxied = false;
  const useProxy = () => {
    if (proxied) return (note.textContent = "미리보기를 만들 수 없습니다. 작업은 그대로 할 수 있습니다.");
    proxied = true;
    note.hidden = false;
    el.src = source(file, true);
  };
  el.addEventListener("error", useProxy);
  el.addEventListener("loadedmetadata", () => {
    if (kind === "video" && !el.videoWidth) return useProxy();
    note.hidden = true;
  });
  if (NEEDS_PROXY.has(file.ext)) useProxy();
  else el.src = source(file);
  return { el, note };
}

const hint = (text) => h("p", { class: "note" }, text);

function look(file, stage) {
  if (file.kind === "image") stage.append(h("img", { class: "media", src: thumb(file, { side: 1600 }), alt: file.name }));
  else if (file.kind === "video" || file.kind === "audio") {
    if (file.kind === "audio") stage.append(h("img", { src: thumb(file), alt: "파형", style: { maxWidth: "100%" } }));
    const { el, note } = player(file);
    stage.append(el, note);
  } else if (file.kind === "pdf" || file.kind === "hwp") pages(file, stage);
  else stage.append(h("div", { class: "big" }, file.ext ? `.${file.ext}` : "폴더"), h("p", {}, file.name));
}

async function pages(file, stage) {
  const info = await infoOf(file, stage);
  if (!info?.pages) return;
  let page = 1;
  const img = h("img", { class: "sheet", alt: "" });
  const label = h("output");
  const show = (n) => {
    page = Math.min(Math.max(n, 1), info.pages);
    img.src = thumb(file, { page, side: 1300 });
    label.textContent = `${page} / ${info.pages}쪽`;
  };
  stage.append(h("div", { class: "bar" }, h("button", { onclick: () => show(page - 1) }, "이전"), label, h("button", { onclick: () => show(page + 1) }, "다음")), img);
  show(1);
}

async function infoOf(file, stage) {
  try {
    file.info ??= await api("info", { path: file.path });
    if (file.info.encrypted) stage.append(hint("암호가 걸린 파일이라 미리볼 수 없습니다."));
    return file.info;
  } catch (e) {
    stage.append(h("p", { class: "bad" }, e.message));
  }
}

// ── 자르기 상자 ─────────────────────────────────────
async function crop(file, form, stage, many) {
  const info = await infoOf(file, stage);
  if (!info?.width) return;
  const { width: W, height: H } = info;
  let box = { x: 0.1, y: 0.1, w: 0.8, h: 0.8 }, ratio = null;
  const frame = h("div", { class: "crop" });
  const area = h("div", { class: "box", tabIndex: 0, "aria-label": "자르기 영역. 방향키로 옮길 수 있습니다" });
  const label = h("output");
  const below = [];
  if (file.kind === "video") {
    const { el, note } = player(file, false);
    el.muted = true;
    const seek = h("input", { type: "range", min: 0, max: 1000, value: 0, "aria-label": "재생 위치", style: { width: "min(100%, 600px)" } });
    seek.addEventListener("input", () => (el.currentTime = (el.duration || 0) * seek.value / 1000));
    frame.append(el);
    below.push(seek, note);
  } else frame.append(h("img", { class: "media", src: thumb(file, { side: 1600 }), alt: file.name, draggable: false }));
  frame.append(area);

  const clamp = (v, low, high) => Math.min(Math.max(v, low), high);
  const draw = (write = true) => {
    Object.assign(area.style, { left: `${box.x * 100}%`, top: `${box.y * 100}%`, width: `${box.w * 100}%`, height: `${box.h * 100}%` });
    const x = Math.round(box.x * W), y = Math.round(box.y * H);
    const w = Math.max(1, Math.min(Math.round(box.w * W), W - x)), hh = Math.max(1, Math.min(Math.round(box.h * H), H - y));
    label.textContent = `${w} × ${hh}`;
    // 여러 파일에 적용할 때는 크기가 서로 달라도 되게 비율로 넘긴다.
    const pct = (v) => `${Math.floor(v * 10000) / 100}%`;
    if (write) form.set("rect", many ? [box.x, box.y, box.w, box.h].map(pct).join(",") : [x, y, w, hh].join(","), "crop");
  };
  const setRatio = (value) => {
    ratio = value;
    if (ratio) {
      const k = ratio * H / W; // 화면 비율 좌표에서의 너비/높이
      const w = Math.min(1, k), height = w / k;
      box = { x: (1 - w) / 2, y: (1 - height) / 2, w, h: height };
    }
    draw();
  };
  for (const [hx, hy] of [[0, 0], [0.5, 0], [1, 0], [0, 0.5], [1, 0.5], [0, 1], [0.5, 1], [1, 1]]) {
    const cursor = hx === 0.5 ? "ns" : hy === 0.5 ? "ew" : hx === hy ? "nwse" : "nesw";
    area.append(h("i", { "data-x": String(hx), "data-y": String(hy), style: {
      left: `${hx * 100}%`, top: `${hy * 100}%`, cursor: `${cursor}-resize`,
      transform: `translate(${-hx * 100}%, ${-hy * 100}%)`, // 화면 끝에 닿아도 잡을 수 있게 상자 안쪽에 둔다
    } }));
  }
  area.addEventListener("pointerdown", (e) => {
    e.preventDefault();
    area.focus();
    area.setPointerCapture(e.pointerId);
    const view = frame.getBoundingClientRect(), from = { ...box }, [px, py] = [e.clientX, e.clientY];
    const grip = e.target.dataset.x == null ? null : [Number(e.target.dataset.x), Number(e.target.dataset.y)];
    const move = (ev) => {
      const dx = (ev.clientX - px) / view.width, dy = (ev.clientY - py) / view.height;
      if (!grip) box = { ...from, x: clamp(from.x + dx, 0, 1 - from.w), y: clamp(from.y + dy, 0, 1 - from.h) };
      else box = resize(from, grip, dx, dy);
      draw();
    };
    const stop = () => {
      area.removeEventListener("pointermove", move);
      area.removeEventListener("pointerup", stop);
      area.removeEventListener("pointercancel", stop);
    };
    area.addEventListener("pointermove", move);
    area.addEventListener("pointerup", stop);
    area.addEventListener("pointercancel", stop);
  });
  const resize = (from, [gx, gy], dx, dy) => {
    const minW = Math.min(1, 8 / W), minH = Math.min(1, 8 / H);
    let left = from.x, top = from.y, right = from.x + from.w, bottom = from.y + from.h;
    if (gx === 0) left = clamp(left + dx, 0, right - minW);
    if (gx === 1) right = clamp(right + dx, left + minW, 1);
    if (gy === 0) top = clamp(top + dy, 0, bottom - minH);
    if (gy === 1) bottom = clamp(bottom + dy, top + minH, 1);
    if (!ratio) return { x: left, y: top, w: right - left, h: bottom - top };
    const k = ratio * H / W;
    let w = right - left, height = bottom - top;
    if (gx === 0.5) w = height * k;
    else if (gy === 0.5) height = w / k;
    else if (w / height > k) w = height * k;
    else height = w / k;
    // 잡지 않은 쪽을 기준으로 놓고, 화면을 벗어나면 비율을 지키며 줄인다.
    const cx = from.x + from.w / 2, cy = from.y + from.h / 2;
    const roomW = gx === 0 ? right : gx === 1 ? 1 - left : 2 * Math.min(cx, 1 - cx);
    const roomH = gy === 0 ? bottom : gy === 1 ? 1 - top : 2 * Math.min(cy, 1 - cy);
    const shrink = Math.min(1, roomW / w, roomH / height);
    w *= shrink;
    height *= shrink;
    return {
      x: gx === 0 ? right - w : gx === 1 ? left : cx - w / 2,
      y: gy === 0 ? bottom - height : gy === 1 ? top : cy - height / 2, w, h: height,
    };
  };
  area.addEventListener("keydown", (e) => {
    const step = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }[e.key];
    if (!step) return;
    e.preventDefault();
    const by = e.shiftKey ? 10 : 1;
    box.x = clamp(box.x + step[0] * by / W, 0, 1 - box.w);
    box.y = clamp(box.y + step[1] * by / H, 0, 1 - box.h);
    draw();
  });
  const presets = [["자유", null], ["원본", W / H], ["1:1", 1], ["4:3", 4 / 3], ["16:9", 16 / 9], ["9:16", 9 / 16]];
  const bar = h("div", { class: "bar" }, presets.map(([name, value], i) => h("button", {
    "aria-pressed": String(i === 0),
    onclick: (e) => {
      bar.querySelectorAll("button").forEach((b) => b.setAttribute("aria-pressed", String(b === e.currentTarget)));
      setRatio(value);
    },
  }, name)), label);
  stage.append(bar, frame, ...below);
  form.on("rect", (text, from) => {
    if (from === "crop") return;
    const parts = String(text).split(",").map((p) => p.trim());
    if (parts.length !== 4 || !parts.every((p) => /^\d+(\.\d+)?%?$/.test(p))) return;
    const [x, y, w, hh] = parts.map((p, i) => (p.endsWith("%") ? parseFloat(p) / 100 : parseFloat(p) / (i % 2 ? H : W)));
    if (w > 0 && hh > 0 && x + w <= 1.0001 && y + hh <= 1.0001) {
      box = { x, y, w, h: hh };
      draw(false);
    }
  });
  draw();
}

// ── 구간 고르기 ─────────────────────────────────────
async function trim(file, form, stage) {
  const info = await infoOf(file, stage);
  if (!info?.duration) return;
  const total = info.duration, { el, note } = player(file);
  let start = 0, end = total, stopAt = null;
  const strip = h("div", { class: "strip" });
  if (file.kind === "video") for (let i = 0; i < 12; i++) strip.append(h("img", { src: thumb(file, { at: ((i + 0.5) * total / 12).toFixed(2), side: 160 }), alt: "" }));
  else strip.append(h("img", { class: "wave", src: thumb(file), alt: "" }));
  const [before, after] = [h("div", { class: "shade" }), h("div", { class: "shade" })];
  const range = h("div", { class: "range" }), head = h("div", { class: "head" });
  const grips = ["시작", "끝"].map((name) => h("button", { class: "grip", "aria-label": `${name} 위치. 좌우 방향키로 0.1초씩 옮깁니다` }));
  const track = h("div", { class: "track" }, strip, before, after, range, head, grips);
  const label = h("output");
  const at = (t) => `${(t / total) * 100}%`;
  const draw = (write = true) => {
    grips[0].style.left = at(start);
    grips[1].style.left = at(end);
    Object.assign(before.style, { left: 0, width: at(start) });
    Object.assign(after.style, { left: at(end), right: 0 });
    Object.assign(range.style, { left: at(start), width: at(end - start) });
    label.textContent = `${time(start)} ~ ${time(end)} (${time(end - start)})`;
    if (!write) return;
    form.set("start", start > 0 ? time(start) : "", "trim");
    form.set("end", end < total ? time(end) : "", "trim");
  };
  const set = (which, t, seek = true) => {
    t = Math.round(t * 100) / 100;
    if (which === 0) start = Math.min(Math.max(t, 0), end - 0.05);
    else end = Math.max(Math.min(t, total), start + 0.05);
    if (seek) el.currentTime = Math.min(which ? end : start, total - 0.03);
    draw();
  };
  const drag = (target, onMove) => target.addEventListener("pointerdown", (e) => {
    e.stopPropagation();
    target.setPointerCapture(e.pointerId);
    const view = track.getBoundingClientRect();
    const move = (ev) => onMove(Math.min(Math.max((ev.clientX - view.left) / view.width, 0), 1) * total);
    move(e);
    target.onpointermove = move;
    target.onpointerup = target.onpointercancel = () => (target.onpointermove = null);
  });
  grips.forEach((grip, i) => {
    drag(grip, (t) => set(i, t));
    grip.addEventListener("keydown", (e) => {
      const step = { ArrowLeft: -0.1, ArrowRight: 0.1 }[e.key];
      if (step) set(i, (i ? end : start) + step);
    });
  });
  drag(track, (t) => (el.currentTime = t));
  const follow = () => {
    if (!track.isConnected) return el.pause();
    head.style.left = at(Math.min(el.currentTime, total));
    if (stopAt != null && el.currentTime >= stopAt) {
      el.pause();
      stopAt = null;
    }
    requestAnimationFrame(follow);
  };
  stage.append(el, note, track, h("div", { class: "bar" },
    h("button", { onclick: () => set(0, el.currentTime, false) }, "지금을 시작으로"),
    h("button", { onclick: () => set(1, el.currentTime, false) }, "지금을 끝으로"),
    h("button", { onclick: () => { el.currentTime = start; stopAt = end; el.play(); } }, "구간 재생"), label));
  const typed = (which) => (text, from) => {
    if (from === "trim") return;
    const t = text === "" ? (which ? total : 0) : seconds(text);
    if (t == null || (which ? t <= start : t >= end)) return;
    if (which) end = Math.min(t, total);
    else start = t;
    draw(false);
  };
  form.on("start", typed(0));
  form.on("end", typed(1));
  draw();
  requestAnimationFrame(follow);
}

function snapshot(file, form, stage) {
  const { el, note } = player(file);
  const update = () => form.set("at", time(el.currentTime), "player");
  el.addEventListener("seeked", update);
  el.addEventListener("pause", update);
  el.addEventListener("timeupdate", update);
  form.on("at", (text, from) => {
    const t = seconds(text);
    if (from !== "player" && t != null) el.currentTime = t;
  });
  const step = (by) => () => { el.pause(); el.currentTime = Math.max(0, el.currentTime + by); };
  stage.append(el, note, h("div", { class: "bar" }, h("button", { onclick: step(-1 / 30) }, "한 장면 뒤로"), h("button", { onclick: step(1 / 30) }, "한 장면 앞으로")),
    hint("저장할 장면에서 멈춘 뒤 실행하세요."));
}

// ── 쪽 다루기 ──────────────────────────────────────
const pic = (file, page) => h("div", { class: "pic" }, h("img", { src: thumb(file, { page, side: 260 }), loading: "lazy", alt: `${page}쪽`, draggable: false }));

async function pick(file, form, stage) {
  const info = await infoOf(file, stage);
  if (!info?.pages) return;
  const chosen = unranges(form.get("pages"), info.pages);
  let last = null;
  const grid = h("div", { class: "pages pick" });
  const draw = () => [...grid.children].forEach((el, i) => el.setAttribute("aria-pressed", String(chosen.has(i + 1))));
  const toggle = (page, shift) => {
    const on = !chosen.has(page);
    const from = shift && last ? last : page;
    for (let p = Math.min(from, page); p <= Math.max(from, page); p++) on ? chosen.add(p) : chosen.delete(p);
    last = page;
    draw();
    form.set("pages", ranges([...chosen].sort((a, b) => a - b)), "pick");
  };
  for (let page = 1; page <= info.pages; page++) {
    grid.append(h("figure", {
      tabIndex: 0, role: "button", onclick: (e) => toggle(page, e.shiftKey),
      onkeydown: (e) => { if (e.key === " " || e.key === "Enter") { e.preventDefault(); toggle(page, e.shiftKey); } },
    }, pic(file, page), h("small", {}, `${page}쪽`)));
  }
  form.on("pages", (text, from) => {
    if (from === "pick") return;
    chosen.clear();
    unranges(text, info.pages).forEach((p) => chosen.add(p));
    draw();
  });
  stage.append(hint("쪽을 눌러 고르세요. Shift를 누르면 이어서 골라집니다."), grid);
  draw();
}

async function organize(file, form, stage) {
  const info = await infoOf(file, stage);
  if (!info?.pages) return;
  let list = Array.from({ length: info.pages }, (_, i) => ({ page: i + 1, turn: 0 }));
  const grid = h("div", { class: "pages sort" });
  const draw = () => {
    grid.replaceChildren(...list.map((item, i) => {
      const picture = pic(file, item.page);
      picture.firstChild.style.transform = `rotate(${item.turn}deg)${item.turn % 180 ? " scale(.75)" : ""}`;
      const el = h("figure", {}, picture, h("small", {}, `${item.page}쪽`), h("div", { class: "tools" },
        h("button", { class: "quiet", "aria-label": "앞으로 옮기기", disabled: i === 0, onclick: () => move(i, i - 1) }, "◀"),
        h("button", { class: "quiet", "aria-label": "오른쪽으로 돌리기", onclick: () => { item.turn = (item.turn + 90) % 360; draw(); } }, "↻"),
        h("button", { class: "quiet", "aria-label": "빼기", disabled: list.length === 1, onclick: () => { list.splice(i, 1); draw(); } }, "✕"),
        h("button", { class: "quiet", "aria-label": "뒤로 옮기기", disabled: i === list.length - 1, onclick: () => move(i, i + 1) }, "▶")));
      sortable(el, i, move);
      return el;
    }));
    form.set("pages", ranges(list.map((x) => x.page)), "organize");
    form.set("rotate", list.filter((x) => x.turn).map((x) => `${x.page}:${x.turn}`).join(","), "organize");
  };
  const move = (from, to) => { reorder(list, from, to); draw(); };
  stage.append(h("div", { class: "bar" }, hint("끌어서 순서를 바꾸고, 필요 없는 쪽은 빼세요."),
    h("button", { onclick: () => { list = Array.from({ length: info.pages }, (_, i) => ({ page: i + 1, turn: 0 })); draw(); } }, "처음으로")), grid);
  draw();
}

function order(files, stage) {
  const shown = new Set(["image", "pdf", "hwp", "video"]);
  stage.append(hint("왼쪽 목록의 순서대로 처리합니다. 목록에서 끌어 순서를 바꿀 수 있습니다."),
    h("div", { class: "pages" }, files.map((f, i) => h("figure", {},
      shown.has(f.kind) ? pic(f, 1) : h("div", { class: "pic" }, h("b", {}, f.ext ? `.${f.ext}` : "폴더")),
      h("small", {}, `${i + 1}. ${f.name}`)))));
}

// ── 이름 바꾸기 미리보기 ───────────────────────────────
function rename(files, form, stage) {
  const body = h("tbody"), note = h("p", { class: "note" });
  let wait, turn = 0;
  const update = () => {
    clearTimeout(wait);
    wait = setTimeout(async () => {
      const mine = ++turn;
      try {
        const { data, message } = await api("try", { op: "files.rename", inputs: files.map((f) => f.path), params: form.values() });
        if (mine !== turn) return;
        const changed = new Map(data.changes.map((c) => [c.from, c.to]));
        body.replaceChildren(...files.map((f) => h("tr", {}, h("td", {}, f.name),
          changed.has(f.name) ? h("td", {}, changed.get(f.name)) : h("td", { class: "same" }, "그대로"))));
        note.textContent = message;
        note.className = "note";
      } catch (e) {
        if (mine !== turn) return;
        note.textContent = e.message;
        note.className = "bad";
      }
    }, 180);
  };
  stage.append(note, h("table", { class: "table" }, h("thead", {}, h("tr", {}, h("th", {}, "지금 이름"), h("th", {}, "바뀔 이름"))), body));
  form.onAny(update);
  update();
}

// ── 누름틀 채우기 ─────────────────────────────────────
async function fill(file, form, stage) {
  try {
    const { data } = await api("try", { op: "hwp.fields", inputs: [file.path] });
    if (!data.fields.length) {
      stage.append(hint("이 문서에는 채울 수 있는 누름틀이 없습니다."));
      return look(file, stage);
    }
    const values = {};
    const inputs = data.fields.flatMap((f) => Array.from({ length: f.count }, (_, i) => {
      const key = f.count > 1 ? `${f.name}[${i}]` : f.name;
      const input = h("input", { placeholder: f.guide || "", "aria-label": key, value: "" });
      input.addEventListener("input", () => {
        if (input.value) values[key] = input.value;
        else delete values[key];
        form.set("values", Object.keys(values).length ? { ...values } : "", "fill");
      });
      return h("label", { class: "field" }, h("span", { class: "label" }, f.count > 1 ? `${f.name} (${i + 1})` : f.name), input);
    }));
    stage.append(h("div", { class: "fields" }, inputs));
  } catch (e) {
    stage.append(h("p", { class: "bad" }, e.message));
  }
}
