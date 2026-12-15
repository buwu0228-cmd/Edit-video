"use strict";
// 一鍵剪片網頁介面：首頁（放檔案、勾選）→ 處理流程（進度、待確認）→ 進階編輯（換頁、字幕、剪輯）

const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const app = $("#app");
const STEP_NAMES = ["去除雜音", "語音聽寫", "搭配簡報", "剪掉靜音", "字幕", "人名條與音效", "片頭／片尾", "輸出平台"];
const LIMITS = { shorts: 180, reels: 90, tiktok: 600, linkedin: 600, x: 140, facebook: 14400, youtube: 43200 };
const STATE_TEXT = { done: "完成", reused: "沿用", run: "進行中", todo: "等待", off: "不執行", failed: "失敗" };
const PLATFORMS = { youtube: "YouTube", shorts: "Shorts", reels: "Reels", tiktok: "TikTok", x: "X", linkedin: "LinkedIn", facebook: "Facebook" };
const ICON = {
  check: '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="#fff" stroke-width="3.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M5 12l5 5L20 7"/></svg>',
  arrow: '<svg class="arrow" viewBox="0 0 22 14" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M0 7h18M13 2l5 5-5 5"/></svg>',
  play: '<svg width="16" height="16" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M7 4l13 8-13 8z"/></svg>',
  pause: '<svg width="16" height="16" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M6 4h4v16H6zM14 4h4v16h-4z"/></svg>',
  back: '<svg width="16" height="16" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M6 5h2v14H6zM20 5v14L9 12z"/></svg>',
  fwd: '<svg width="16" height="16" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M16 5h2v14h-2zM4 5v14l11-7z"/></svg>',
  del: '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13"/></svg>',
  upload: '<svg width="36" height="36" viewBox="0 0 24 24" fill="none" stroke="#4F46E5" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 16V4M7 9l5-5 5 5"/><path d="M4 16v3a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-3"/></svg>',
};

function fmt(t) {
  t = Math.max(0, t || 0);
  const m = Math.floor(t / 60), s = t - m * 60;
  return `${m}:${s.toFixed(1).padStart(4, "0")}`;
}
function parseTime(s) {
  s = String(s).trim();
  if (!/^\d+(:\d+)*(\.\d+)?$/.test(s)) return NaN;
  return s.split(":").reduce((a, p) => a * 60 + parseFloat(p), 0);
}
function mins(t) { return t >= 3600 ? `${Math.floor(t / 3600)} 小時 ${Math.round((t % 3600) / 60)} 分` : t >= 60 ? `${Math.round(t / 60)} 分鐘` : t >= 10 ? `${Math.round(t)} 秒` : `${t.toFixed(1)} 秒`; }
function size(n) { return n > 1e9 ? (n / 1e9).toFixed(1) + " GB" : n > 1e6 ? (n / 1e6).toFixed(1) + " MB" : Math.ceil(n / 1e3) + " KB"; }
function toast(msg, ms = 2600) {
  const t = $("#toast"); t.textContent = msg; t.classList.add("show");
  clearTimeout(toast.timer); toast.timer = setTimeout(() => t.classList.remove("show"), ms);
}
async function api(path, opts = {}) {
  const r = await fetch(path, { headers: { "Content-Type": "application/json", "X-Edit-Video": "1" }, ...opts,
    body: opts.body && typeof opts.body !== "string" ? JSON.stringify(opts.body) : opts.body });
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(data.error || `發生錯誤（${r.status}）`);
  return data;
}

// ── 整體進度：頂端進度、分頁標題、完成通知 ──
function clock(ts) {
  const d = new Date(ts * 1000), day = (x) => new Date(x).setHours(0, 0, 0, 0);
  const hm = d.toLocaleTimeString("zh-TW", { hour: "2-digit", minute: "2-digit", hour12: false });
  const n = Math.round((day(d) - day(Date.now())) / 864e5);
  return n === 0 ? hm : n === 1 ? `明天 ${hm}` : `${d.getMonth() + 1}/${d.getDate()} ${hm}`;
}
function renderChip(job) {
  const chip = $("#run-chip"), o = job && job.status === "running" && job.overall;
  if (!o) { chip.classList.add("hidden"); document.title = "一鍵剪片"; return; }
  const p = Math.round(o.frac * 100);
  chip.href = `#/job/${encodeURIComponent(job.id)}`;
  chip.innerHTML = `<span class="mini" aria-hidden="true"><span style="width:${p}%"></span></span><span class="num">${p}%</span><span>預計 ${clock(o.finish)} 完成</span>`;
  chip.title = `${job.name}：${o.step ? `第 ${o.step}／${o.steps} 步` : "準備中"}，約剩 ${mins(o.eta)}（點一下看流程）`;
  chip.classList.remove("hidden");
  document.title = `${p}% · ${job.name} · 一鍵剪片`;
}
const lastStatus = {};
function noteStatus(job) {   // 處理中 → 結束：提醒一次（分頁在背景時用系統通知）
  const was = lastStatus[job.id];
  lastStatus[job.id] = job.status;
  if (was !== "running" || job.status === "running") return;
  const ok = job.status === "done";
  const msg = `「${job.name}」${ok ? "處理完成" : job.status === "canceled" ? "已停止" : "處理失敗"}`;
  toast(msg, 6000);
  if ("Notification" in window && Notification.permission === "granted" && document.hidden) {
    const n = new Notification(msg, { body: ok ? "點這裡看成品" : job.error || "", tag: job.id });
    n.onclick = () => { window.focus(); location.hash = `#/job/${encodeURIComponent(job.id)}`; };
  }
}
function askNotify() {
  if ("Notification" in window && Notification.permission === "default") Notification.requestPermission().then(() => $("#notify")?.remove()).catch(() => {});
}
async function watchJobs() {
  try {
    const jobs = await api("/api/jobs");
    jobs.forEach(noteStatus);
    renderChip(jobs.find((j) => j.status === "running"));
  } catch { /* 伺服器暫時連不上：下一輪再試 */ }
  setTimeout(watchJobs, 5000);
}
function overallCard(job) {
  const o = job.overall;
  if (job.status === "running" && o) {
    const p = Math.round(o.frac * 100);
    const perm = "Notification" in window ? Notification.permission : "denied";
    return `<section class="card overall" id="overall" aria-label="整體進度">
      <div class="row" style="justify-content:space-between;align-items:flex-end">
        <div><div class="big num">${p}%</div>
          <div class="muted">${o.step ? `第 ${o.step}／${o.steps} 步：${STEP_NAMES[(job.current || 1) - 1]}` : "準備中"}</div></div>
        <div style="text-align:right"><div class="big num">${clock(o.finish)}</div>
          <div class="muted">預計完成 · 約剩 ${mins(o.eta)}</div></div>
      </div>
      <div class="bar thick"><div style="width:${p}%"></div></div>
      <div class="row" style="justify-content:space-between">
        <span class="muted" style="font-size:13px">已經過 ${mins(Date.now() / 1000 - job.started)}。${o.learned ? "依這台電腦之前的處理速度估計" : "先用一般速度估計，做完會記下這台電腦的速度，下次更準"}；進行中的步驟會隨實際進度修正。</span>
        ${perm === "default" ? '<button class="btn" id="notify">完成時通知我</button>'
          : perm === "granted" ? '<span class="muted" style="font-size:13px">完成時會跳出通知，可以先去做別的事</span>' : ""}
      </div>
    </section>`;
  }
  if (job.status === "done" && job.started && job.ended) {
    return `<div class="okline" id="overall">✓ 處理完成：${clock(job.ended)} 完成，共花 ${mins(job.ended - job.started)}</div>`;
  }
  return '<div id="overall" class="hidden"></div>';
}

// ── 導覽 ──
let lastJob = localStorage.getItem("lastJob") || "";
let stopPolling = () => {};
function setNav(page, jobId) {
  for (const k of ["jobs", "sfx", "security", "settings", "help"]) {
    const a = $(`#menu-${k}`);
    if (k === page) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current");
  }
  if (jobId) { lastJob = jobId; localStorage.setItem("lastJob", jobId); }
  const has = !!lastJob;
  const map = { home: "#/", process: `#/job/${lastJob}`, edit: `#/job/${lastJob}/edit` };
  for (const k of ["home", "process", "edit"]) {
    const a = $(`#nav-${k}`);
    a.href = map[k];
    a.toggleAttribute("aria-current", k === page);
    if (k === page) a.setAttribute("aria-current", "page");
    a.setAttribute("aria-disabled", k !== "home" && !has ? "true" : "false");
  }
}
function route() {
  stopPolling(); stopPolling = () => {};
  const h = location.hash || "#/";
  let m;
  if ((m = h.match(/^#\/job\/([^/?]+)\/edit(?:\?tab=(\w+))?/))) return editPage(decodeURIComponent(m[1]), m[2]);
  if ((m = h.match(/^#\/job\/([^/?]+)(?:\?step=(\d))?/))) return processPage(decodeURIComponent(m[1]), m[2] ? +m[2] - 1 : null);
  if (h.startsWith("#/jobs")) return jobsPage();
  if (h.startsWith("#/sfx")) return sfxPage();
  if (h.startsWith("#/security")) return securityPage();
  if (h.startsWith("#/settings")) return settingsPage();
  if (h.startsWith("#/help")) return helpPage();
  return homePage();
}
window.addEventListener("hashchange", route);

// ── 1. 首頁 ──
let info = null;
api("/api/info").then((d) => {
  info = d;
  const o = d.defaults || {};
  Object.assign(more, { denoise: o.denoise || more.denoise, threshold: String(parseFloat(o.threshold) || 4), margin: String(parseFloat(o.margin) || 0.2),
    model: o.model || more.model, language: o.language || more.language, pip_pos: o.pip_pos || more.pip_pos,
    beam: o.beam || more.beam, glossary: o.glossary || "", ai_fix: o.ai_fix !== false,
    sfx_slide: o.sfx_slide || "", sfx_intro: o.sfx_intro || "", sfx_vol: o.sfx_vol || 0.5, ai_meta: o.ai_meta !== false, ai_model: o.ai_model || "" });
  if (!location.hash || location.hash === "#/") homePage(); }).catch(() => {});
function scanBadge(sc) {
  if (!sc) return "";
  const m = { clean: ["done", "已掃毒"], partial: ["", "只掃了前 4 GB"], skipped: ["", "未掃毒"] }[sc.status];
  return m ? `<span class="badge ${m[0]}" title="${esc(sc.detail || sc.engine)}">${m[1]}</span>` : "";
}
function scanNote() {
  if (!info) return "";
  const s = info.scan;
  if (s.mode === "off") return '<div class="warn" style="font-size:14px">上傳掃毒已關閉（SCAN_MODE=off）。</div>';
  if (!s.engine) return s.mode === "required"
    ? '<div class="err" style="font-size:14px">沒有安裝掃毒軟體 ClamAV，為了安全不接受上傳。請先執行 <code>scripts/setup.sh</code>。</div>'
    : '<div class="warn" style="font-size:14px">沒有安裝 ClamAV，上傳的檔案不會掃毒。</div>';
  return "";
}
const TASKS = [
  ["denoise", "去除雜音", "冷氣聲、底噪"], ["slides", "搭配簡報", "自動判斷換頁（要先放 PDF）"],
  ["cut", "剪掉靜音", "說話前後留 0.2 秒"], ["subs", "自動字幕", "繁體中文，可校對"],
  ["name", "人名條", "姓名與職稱"], ["bookend", "片頭與片尾", "標題、感謝收看"], ["deliver", "輸出平台", "YouTube 等平台規格"],
];
const home = { video: null, pdf: null, on: { denoise: true, slides: true, cut: true, subs: true, name: false, bookend: false, deliver: true } };

function homePage() {
  setNav("home");
  $("#top-status").textContent = "";
  const files = [home.video, home.pdf].filter(Boolean).map((f) => `
    <div class="file"><span>${esc(f.name)}</span><span class="muted num">${f.kind === "pdf" ? f.pages + " 頁" : fmt(f.duration)}</span>
      ${scanBadge(f.scan)}
      <button class="x" data-remove="${f.kind}" aria-label="移除 ${esc(f.name)}">✕</button></div>`).join("");
  const count = TASKS.filter(([k]) => home.on[k] && (k !== "slides" || home.pdf)).length;
  app.innerHTML = `
  <section class="home"><div>
    <div><h1>把影片丟進來，剩下交給我</h1>
      <p class="lead">勾選要做的事，按一下就開始。每一步都可以在「處理流程」裡調整。</p></div>
    ${scanNote()}
    <div class="drop" id="drop">
      ${ICON.upload}
      <div style="flex:1 1 260px"><div style="font-size:17px;font-weight:500">拖曳影片和簡報到這裡</div>
        <div class="muted">MP4、MOV、MKV、WebM，也可以一起放 PDF 簡報。收到後會先掃毒${info && info.scan.engine ? `（${esc(info.scan.engine)}）` : ""}再使用。</div></div>
      <label class="btn">選擇檔案<input id="pick" type="file" accept="video/*,.mp4,.mov,.mkv,.webm,.pdf" multiple class="hidden"></label>
      <div id="up" class="hidden" style="flex:1 1 100%"><div class="muted" id="up-name"></div><div class="bar"><div id="up-bar"></div></div></div>
      ${files ? `<div class="row" style="flex:1 1 100%">${files}</div>` : ""}
    </div>
    <div class="grid2">${TASKS.map(([k, t, d]) => {
      const dis = k === "slides" && !home.pdf;
      const on = home.on[k] && !dis;
      return `<button class="task" data-task="${k}" aria-pressed="${on}" ${dis ? "disabled" : ""}>
        <span class="box">${on ? ICON.check : ""}</span><span><div class="t">${t}</div><div class="d">${d}</div></span></button>`;
    }).join("")}</div>
    ${moreOptions()}
    <button class="btn primary big" id="start" ${home.video ? "" : "disabled"}>${home.video ? `開始處理（已選 ${count} 項）→` : "先放入影片"}</button>
    ${home.video && home.video.duration > 1800 ? `<div class="warn" style="font-size:14px">影片長 ${mins(home.video.duration)}。處理時間大約是影片長度的 ${home.on.subs || home.on.slides ? "1～2" : "0.5～1"} 倍（聽寫和每次重新編碼最花時間），硬碟請預留約 ${size(home.video.size * 5)}。處理中可以關掉瀏覽器，回來再看進度。</div>` : ""}
    <p class="lead" style="font-size:14px">處理在這台電腦上進行，影片不會上傳到網路。</p>
  </div></section>`;

  const drop = $("#drop");
  drop.addEventListener("dragover", (e) => { e.preventDefault(); drop.classList.add("over"); });
  drop.addEventListener("dragleave", () => drop.classList.remove("over"));
  drop.addEventListener("drop", (e) => { e.preventDefault(); drop.classList.remove("over"); uploadAll(e.dataTransfer.files); });
  $("#pick").addEventListener("change", (e) => uploadAll(e.target.files));
  $$("[data-remove]").forEach((b) => b.addEventListener("click", () => { home[b.dataset.remove] = null; homePage(); }));
  $$("[data-task]").forEach((b) => b.addEventListener("click", () => { saveMore(); home.on[b.dataset.task] = !home.on[b.dataset.task]; homePage(); }));
  $("#start").addEventListener("click", startJob);
}

// 語音辨識：模型與精細度（與 scripts/transcribe.py 的 MODELS、BEAM 一致）
const ASR_MODELS = [["tiny", "tiny（最快，錯字很多）"], ["base", "base（很快，錯字多）"], ["small", "small（快，中文常有錯字）"],
  ["medium", "medium（較準、較慢）"], ["large-v3-turbo", "large-v3-turbo（建議：準又不會太慢）"], ["large-v3", "large-v3（最準、最慢，建議有顯示卡）"],
  ["breeze", "breeze（台灣華語、中英夾雜；要先依 README 轉換）"], ["breeze-taigi", "breeze-taigi（台語；要先依 README 轉換）"]];
const ASR_BEAMS = [[1, "快速"], [5, "標準（建議）"], [8, "仔細（較慢，少選錯字）"]];
const GLOSSARY_TIP = "一行一個專有名詞；常聽錯的寫「錯 => 對」，例如：海波費姆 => HyperFrames";
const more = { sfx_slide: "", sfx_intro: "", sfx_vol: 0.5, denoise: "medium", threshold: "4", margin: "0.2", model: "large-v3-turbo", language: "zh", pip_pos: "tr",
  beam: 5, glossary: "", ai_fix: true,
  name: "", role: "", title: "", subtitle: "", end_card: true, headline: "", cta: "", platforms: ["youtube"], blur: true, ai_meta: true, ai_model: "" };
function asrFields(prefix, o) {
  const sel = (id, opts, v) => `<select id="${id}">${opts.map(([a, b]) => `<option value="${a}" ${String(a) === String(v) ? "selected" : ""}>${b}</option>`).join("")}</select>`;
  return `<div class="grid3">
      <label class="field">辨識模型${sel(prefix + "-model", ASR_MODELS, o.model)}</label>
      <label class="field">辨識精細度${sel(prefix + "-beam", ASR_BEAMS, o.beam || 5)}</label>
      <label class="row" style="font-size:14px;align-self:end;min-height:44px"><input type="checkbox" id="${prefix}-ai-fix" ${o.ai_fix !== false ? "checked" : ""}>
        聽寫完用本機 AI 校正錯字</label>
    </div>
    <label class="field">詞彙表<span class="muted" style="font-weight:400">（${GLOSSARY_TIP}；有簡報時也會自動找投影片上的名詞）</span>
      <textarea id="${prefix}-glossary" rows="4" placeholder="林小美&#10;HyperFrames&#10;海波費姆 => HyperFrames">${esc(o.glossary || "")}</textarea></label>`;
}
function asrValues(prefix) {
  return { model: $(`#${prefix}-model`).value, beam: parseInt($(`#${prefix}-beam`).value, 10) || 5,
    glossary: $(`#${prefix}-glossary`).value, ai_fix: $(`#${prefix}-ai-fix`).checked };
}
function moreOptions() {
  const sel = (id, opts, v) => `<select id="${id}">${opts.map(([a, b]) => `<option value="${a}" ${a === v ? "selected" : ""}>${b}</option>`).join("")}</select>`;
  const show = (k) => home.on[k] ? "" : "hidden";
  return `<details class="more" ${home.moreOpen ? "open" : ""} id="more"><summary>更多選項</summary><div class="inner">
    <div class="grid3">
      <label class="field ${show("denoise")}">降噪強度${sel("o-denoise", [["light", "輕度"], ["medium", "中度（建議）"], ["strong", "強"]], more.denoise)}</label>
      <label class="field ${show("cut")}">靜音門檻（%）<input id="o-threshold" class="num" value="${esc(more.threshold)}" inputmode="decimal"></label>
      <label class="field ${show("cut")}">說話前後保留（秒）<input id="o-margin" class="num" value="${esc(more.margin)}" inputmode="decimal"></label>
      <label class="field ${show("subs")}">語言${sel("o-language", [["zh", "中文（台灣繁體）"], ["en", "English"], ["ja", "日本語"]], more.language)}</label>
      <label class="field ${home.pdf && home.on.slides ? "" : "hidden"}">講者位置${sel("o-pip", [["tr", "右上"], ["tl", "左上"], ["br", "右下"], ["bl", "左下"]], more.pip_pos)}</label>
    </div>
    <div class="${home.on.subs || (home.pdf && home.on.slides) ? "" : "hidden"}" style="display:flex;flex-direction:column;gap:10px">${asrFields("o", more)}</div>
    <div class="grid2 ${show("name")}">
      <label class="field">姓名<input id="o-name" value="${esc(more.name)}" placeholder="例如：林小美"></label>
      <label class="field">職稱<input id="o-role" value="${esc(more.role)}" placeholder="例如：主持人"></label>
    </div>
    <div class="grid2 ${show("bookend")}">
      <label class="field">片頭主標題（空白＝不加片頭）<input id="o-title" value="${esc(more.title)}"></label>
      <label class="field">片頭副標題<input id="o-subtitle" value="${esc(more.subtitle)}"></label>
      <label class="field">片尾文字<input id="o-headline" value="${esc(more.headline)}" placeholder="感謝收看"></label>
      <label class="field">片尾提示<input id="o-cta" value="${esc(more.cta)}" placeholder="例如：記得訂閱"></label>
    </div>
    ${sfxOptions()}
    <label class="row ${home.on.subs || (home.pdf && home.on.slides) ? "" : "hidden"}" style="font-size:14px"><input type="checkbox" id="o-ai-meta" ${more.ai_meta ? "checked" : ""}>
      完成後產生 YouTube 標題與章節<span class="muted">（本機 AI，講稿不出這台電腦；模型在「設定」選）</span></label>
    <div class="${show("deliver")}" style="display:flex;flex-direction:column;gap:8px">
      <span class="field">輸出平台</span>
      <div class="chips">${Object.entries(PLATFORMS).map(([k, v]) => {
        const long = home.video && home.video.duration > LIMITS[k];
        return `<label title="${long ? "影片超過這個平台的長度上限" : ""}"><input type="checkbox" name="plat" value="${k}" ${more.platforms.includes(k) && !long ? "checked" : ""} ${long ? "disabled" : ""}>${v}${long ? `<span class="muted">（上限 ${mins(LIMITS[k])}）</span>` : ""}</label>`;
      }).join("")}</div>
      ${home.video && home.video.duration > 600 ? `<p class="muted" style="margin:0">影片 ${mins(home.video.duration)}，Shorts、Reels、TikTok、X 有長度上限，要先剪出精華片段再輸出。</p>` : ""}
      <label class="row" style="font-size:14px"><input type="checkbox" id="o-blur" ${more.blur ? "checked" : ""}>比例不同時用模糊背景（不勾＝加黑邊）</label>
    </div>
  </div></details>`;
}
let sfxItems = null;
function loadSfx(then) {
  api("/api/sfx").then((d) => { sfxItems = d.items; then && then(); }).catch(() => { sfxItems = []; });
}
function sfxSelect(id, value, cats) {
  const items = (sfxItems || []).filter((e) => !cats || cats.includes(e.category) || !e.builtin);
  return `<select id="${id}"><option value="">不加</option>${items.map((e) =>
    `<option value="${esc(e.id)}" ${e.id === value ? "selected" : ""}>${esc(e.name)}（${esc(e.category)}）</option>`).join("")}</select>`;
}
function sfxOptions() {
  if (sfxItems === null) { loadSfx(() => { if ($("#more")) { saveMore(); homePage(); } }); return ""; }
  const slideOn = home.pdf && home.on.slides, introOn = home.on.bookend;
  if (!slideOn && !introOn) return "";
  if (!sfxItems.length) return `<p class="muted" style="margin:0">音效庫是空的，到 <a href="#/sfx">音效庫</a> 產生內建音效或匯入。</p>`;
  return `<div class="grid3">
    <label class="field ${slideOn ? "" : "hidden"}">換頁音效${sfxSelect("o-sfx-slide", more.sfx_slide, ["換頁", "介面"])}</label>
    <label class="field ${introOn ? "" : "hidden"}">片頭音效${sfxSelect("o-sfx-intro", more.sfx_intro, ["片頭", "提示"])}</label>
    <label class="field">音效音量 <input id="o-sfx-vol" type="range" min="0.1" max="1.5" step="0.1" value="${more.sfx_vol}"></label>
  </div>`;
}
function saveMore() {
  const v = (id) => $("#" + id)?.value ?? "";
  if (!$("#more")) return;
  home.moreOpen = $("#more").open;
  Object.assign(more, asrValues("o"));
  Object.assign(more, { denoise: v("o-denoise"), threshold: v("o-threshold"), margin: v("o-margin"),
    language: v("o-language"), pip_pos: v("o-pip") || more.pip_pos, name: v("o-name"), role: v("o-role"), title: v("o-title"),
    subtitle: v("o-subtitle"), headline: v("o-headline"), cta: v("o-cta"),
    platforms: $$('input[name="plat"]:checked').map((c) => c.value), blur: $("#o-blur")?.checked ?? true,
    sfx_slide: v("o-sfx-slide"), sfx_intro: v("o-sfx-intro"), sfx_vol: parseFloat(v("o-sfx-vol")) || 0.5,
    ai_meta: $("#o-ai-meta")?.checked ?? more.ai_meta });
}

function uploadOne(file) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("PUT", "/api/upload?name=" + encodeURIComponent(file.name));
    xhr.setRequestHeader("X-Edit-Video", "1");
    xhr.upload.onprogress = (e) => {
      if (!e.lengthComputable) return;
      $("#up-bar").style.width = (100 * e.loaded / e.total) + "%";
      if (e.loaded >= e.total) $("#up-name").textContent = `掃毒與檢查中：${file.name}（大檔案可能要幾分鐘）`;
    };
    xhr.onload = () => {
      const d = JSON.parse(xhr.responseText || "{}");
      xhr.status < 300 ? resolve(d) : reject(new Error(d.error || "上傳失敗"));
    };
    xhr.onerror = () => reject(new Error("上傳失敗"));
    xhr.send(file);
  });
}
async function uploadAll(list) {
  saveMore();
  for (const f of list) {
    $("#up").classList.remove("hidden");
    $("#up-name").textContent = `上傳中：${f.name}`;
    $("#up-bar").style.width = "0";
    try {
      const d = await uploadOne(f);
      d.size = f.size;
      home[d.kind] = d;
      if (d.kind === "pdf") home.on.slides = true;
    } catch (e) { toast(`${f.name}：${e.message}`, 4000); }
  }
  homePage();
}
async function startJob() {
  saveMore();
  askNotify();
  const num = (s, d) => (isFinite(parseFloat(s)) ? parseFloat(s) : d);
  const on = home.on;
  const options = {
    denoise: on.denoise ? more.denoise : null, slides: on.slides && !!home.pdf, pip_pos: more.pip_pos,
    cut: on.cut, threshold: num(more.threshold, 4) + "%", margin: num(more.margin, 0.2) + "s",
    subs: on.subs, model: more.model, language: more.language, beam: more.beam, glossary: more.glossary, ai_fix: more.ai_fix,
    name: on.name ? more.name.trim() : "", role: more.role.trim(),
    title: on.bookend ? more.title.trim() : "", subtitle: more.subtitle.trim(),
    sfx_slide: on.slides && home.pdf ? more.sfx_slide : "", sfx_intro: on.bookend ? more.sfx_intro : "", sfx_vol: more.sfx_vol,
    end_card: on.bookend, headline: more.headline.trim(), cta: more.cta.trim(),
    platforms: on.deliver ? more.platforms.filter((p) => home.video.duration <= LIMITS[p]) : [], blur: more.blur,
    ai_meta: more.ai_meta, ai_model: more.ai_model,
  };
  if (on.name && !options.name) { home.moreOpen = true; homePage(); return toast("人名條要填姓名（在「更多選項」）"); }
  if (on.deliver && !options.platforms.length) { home.moreOpen = true; homePage(); return toast("請至少選一個輸出平台"); }
  $("#start").disabled = true;
  try {
    const job = await api("/api/jobs", { method: "POST", body: { video: home.video.path, pdf: home.pdf?.path || "", options } });
    home.video = home.pdf = null;
    location.hash = `#/job/${job.id}`;
  } catch (e) { toast(e.message, 4000); $("#start").disabled = false; }
}

// ── 最近的專案 ──
async function jobsPage() {
  setNav("jobs");
  $("#top-status").textContent = "";
  const jobs = await api("/api/jobs");
  app.innerHTML = `<section class="process"><h1 style="margin:0">最近的專案</h1>
    ${jobs.length ? "" : '<p class="muted">還沒有專案。<a href="#/">從首頁開始</a></p>'}
    <div class="grid3">${jobs.map((j) => `
      <article class="card" style="display:flex;flex-direction:column;gap:10px">
        <div class="row" style="justify-content:space-between"><b>${esc(j.name)}</b>
          <span class="badge ${j.status === "done" ? "done" : j.status === "running" ? "run" : j.status === "failed" ? "failed" : ""}">${{ done: "完成", running: "處理中", failed: "失敗", canceled: "已停止", new: "新" }[j.status] || j.status}</span></div>
        <div class="muted num">${new Date((j.created || 0) * 1000).toLocaleString("zh-TW")} · ${fmt(j.duration)}</div>
        ${j.status === "running" && j.overall ? `<div class="bar"><div style="width:${Math.round(j.overall.frac * 100)}%"></div></div>
          <div class="muted" style="font-size:13px">${Math.round(j.overall.frac * 100)}% · 預計 ${clock(j.overall.finish)} 完成（約剩 ${mins(j.overall.eta)}）</div>` : ""}
        ${j.confirms.length ? `<div class="warn" style="font-size:13px">${j.confirms.length} 處換頁待確認</div>` : ""}
        <div class="row"><a class="btn primary" href="#/job/${encodeURIComponent(j.id)}">打開</a>
          <button class="btn danger" data-del="${esc(j.id)}">刪除</button></div>
      </article>`).join("")}</div></section>`;
  $$("[data-del]").forEach((b) => b.addEventListener("click", async () => {
    if (!confirm("刪除這個專案的所有輸出？（原始影片會保留）")) return;
    try { await api(`/api/jobs/${encodeURIComponent(b.dataset.del)}`, { method: "DELETE" }); jobsPage(); } catch (e) { toast(e.message); }
  }));
}

// ── 2. 處理流程 ──
function stepNote(job, i) {
  const o = job.options, st = job.steps?.[i];
  if (!job.enabled[i]) return i === 2 && !job.pdf ? "沒有放簡報" : "未選擇";
  if (st === "run" && job.progress) return `${Math.round(job.progress.frac * 100)}%` + (job.progress.eta ? ` · 約剩 ${mins(job.progress.eta)}` : "");
  if (i === 2 && job.confirms.length) return `${job.confirms.length} 處待確認`;
  return [
    { light: "輕度", medium: "中度", strong: "強" }[o.denoise],
    `${o.model} · ${o.language}${o.ai_fix ? " · AI 校正" : ""}`,
    `${job.pages} 頁 · 自動換頁`,
    `門檻 ${o.threshold}`,
    "燒進影片",
    [o.name, o.sfx_slide && "換頁音效"].filter(Boolean).join("＋"),
    [o.title && "片頭", o.end_card && "片尾"].filter(Boolean).join("＋"),
    o.platforms.map((p) => PLATFORMS[p] || p).join("、"),
  ][i];
}
function sfxName(id) { const e = (sfxItems || []).find((x) => x.id === id); return e ? e.name : id; }
function stepFields(job, i) {
  const o = job.options;
  return [
    [["強度", { light: "輕度", medium: "中度", strong: "強" }[o.denoise]], ["方式", "FFmpeg 頻譜降噪"], ["影像", "不重新編碼"]],
    [["模型", o.model], ["精細度", (ASR_BEAMS.find(([b]) => b === (o.beam || 5)) || [0, `beam ${o.beam}`])[1]],
     ["校正", [o.glossary && o.glossary.trim() ? `詞彙表 ${o.glossary.trim().split("\n").length} 行` : "", o.ai_fix ? "本機 AI" : ""].filter(Boolean).join("＋") || "只轉繁體"]],
    [["簡報", `${job.pages} 頁`], ["換頁時間", job.confirms.length ? `自動判斷，${job.confirms.length} 處待確認` : "自動判斷／已修改"], ["講者位置", { tr: "右上", tl: "左上", br: "右下", bl: "左下" }[o.pip_pos]]],
    [["靜音門檻", o.threshold], ["前後保留", o.margin], ["工具", "Auto-Editor"]],
    [["來源", "講稿換算成剪輯後時間"], ["每行", "最多 18 字"], ["校對", "在進階編輯逐句修改"]],
    [["姓名", o.name || "—"], ["職稱", o.role || "—"], ["換頁音效", o.sfx_slide ? sfxName(o.sfx_slide) : "不加"]],
    [["片頭", o.title ? o.title + (o.sfx_intro ? `（音效：${sfxName(o.sfx_intro)}）` : "") : "不加"], ["片尾", o.end_card ? (o.headline || "感謝收看") : "不加"], ["提示", o.cta || "—"]],
    [["平台", o.platforms.map((p) => PLATFORMS[p] || p).join("、") || "—"], ["比例不同時", o.blur ? "模糊背景" : "加黑邊"], ["規格檢查", "輸出後自動做"]],
  ][i];
}
const EDIT_TAB = { 1: "subs", 2: "slides", 3: "cut", 4: "subs" };
const STEP_TIP = [
  "雜音還很明顯可以改成「強」，聲音可能會有點悶。",
  "錯字多：換成 large-v3-turbo 或 large-v3、在詞彙表加上人名與專有名詞、開啟 AI 校正，再按「用新設定重新聽寫」。講稿用原始影片的時間，字幕和自動換頁共用。",
  "換頁信心低的地方請到進階編輯確認；改完從這一步重跑，不用重新聽寫。",
  "可以先在進階編輯預覽會剪掉哪些地方，確定了再重新處理。",
  "改字幕只會重新燒錄字幕和之後的步驟。",
  "姓名與職稱、換頁音效在首頁的「更多選項」設定；音效時間跟著換頁時間，剪輯後自動換算。",
  "片頭需要主標題；片尾可以改文字與提示。",
  "超過平台長度上限的會自動略過；畫面已符合規格（例如 1080p 輸出 YouTube）時只校正音量、不重新編碼，長片快很多。完成後會檢查解析度、音量和檔案大小。",
];

async function processPage(id, pick) {
  let job;
  try { job = await api(`/api/jobs/${encodeURIComponent(id)}`); } catch (e) { return jobMissing(id, e); }
  setNav("process", id);
  let sel = pick ?? (job.status === "running" ? (job.current || 1) - 1 : job.confirms.length ? 1 : 6);
  let sig = "";
  let logOpen = false;
  let alive = true;
  stopPolling = () => { alive = false; };

  const render = () => {
    $("#top-status").textContent = job.status === "running" ? job.name   // 進度看右邊的進度條
      : `${job.name} · ${{ done: "完成", failed: "失敗", canceled: "已停止", new: "準備中" }[job.status] || ""}`;
    const steps = job.steps || Array(8).fill("todo");
    const running = job.status === "running";
    const final = job.outputs.find((o) => o.name === "final.mp4");
    const st = steps[sel];
    app.innerHTML = `
    <section class="process">
      <div class="row" style="justify-content:space-between">
        <div><h1 style="margin:0;font-size:24px">${esc(job.name)} 的處理流程</h1>
          <p class="muted" style="margin:6px 0 0">點任何一個步驟看設定；虛線的步驟不會執行</p></div>
        <div class="row">
          ${running ? '<button class="btn danger" id="cancel">停止處理</button>' : `<button class="btn" id="rerun-all">全部重新處理</button>`}
          <a class="btn primary" href="#/job/${encodeURIComponent(job.id)}/edit">進階編輯</a>
        </div>
      </div>
      ${overallCard(job)}
      ${(job.warnings || []).length ? `<div class="warn">${job.warnings.map(esc).join("<br>")}</div>` : ""}
      ${job.free_bytes < Math.max(10e9, job.work_bytes) && job.status === "running" ? `<div class="warn">硬碟只剩 ${size(job.free_bytes)}，長影片的中間檔可能放不下。</div>` : ""}
      ${job.status === "failed" || job.status === "canceled" ? `<div class="err"><b>${job.status === "canceled" ? "已停止" : "處理失敗"}</b>：${esc(job.error)}　<span class="muted">（詳細紀錄在下方）</span></div>` : ""}
      <ol class="flow" aria-label="流程">${STEP_NAMES.map((n, i) => `
        <li><button class="node ${steps[i] === "off" ? "off" : ""}" data-step="${i}" aria-pressed="${i === sel}">
          <span class="h"><span class="num">0${i + 1}</span><span class="badge ${steps[i]}">${STATE_TEXT[steps[i]]}</span></span>
          <span class="name">${n}</span><span class="note">${esc(stepNote(job, i))}</span></button>
          ${i < 7 ? ICON.arrow : ""}</li>`).join("")}</ol>
      <div class="cols">
        <div class="main" style="display:flex;flex-direction:column;gap:20px">
          ${job.status === "done" && final ? `<section class="card result" style="display:flex;flex-direction:column;gap:12px">
            <div class="row" style="justify-content:space-between"><h2 style="margin:0;font-size:18px">成品</h2>
              <a class="btn primary" href="/api/jobs/${encodeURIComponent(job.id)}/files/final.mp4?download">下載 final.mp4</a></div>
            <video controls preload="metadata" src="/api/jobs/${encodeURIComponent(job.id)}/files/final.mp4"></video></section>` : ""}
          ${job.status === "done" && final ? metaCard(job) : ""}
          <section class="card detail">
            <div class="row" style="justify-content:space-between"><h1>0${sel + 1}　${STEP_NAMES[sel]}</h1>
              <span class="badge ${st}">${STATE_TEXT[st]}</span></div>
            ${st === "run" ? `<div class="bar"><div style="width:${job.progress ? Math.round(job.progress.frac * 100) : 3}%"></div></div>
              <div class="muted">${job.progress ? `${Math.round(job.progress.frac * 100)}%` + (job.progress.eta ? `，約剩 ${mins(job.progress.eta)}` : "") : "處理中…"}　已經過 ${mins(Date.now() / 1000 - job.started)}</div>` : ""}
            ${job.enabled[sel] ? `<div class="grid3">${stepFields(job, sel).map(([k, v]) => `<div class="kv"><span class="k">${k}</span><span class="v">${esc(v)}</span></div>`).join("")}</div>` : `<p class="muted" style="margin:0">這一步沒有執行。要加上的話回首頁重新開始，或用「全部重新處理」。</p>`}
            <p class="muted" style="margin:0;line-height:1.6">${STEP_TIP[sel]}</p>
            ${sel === 1 && job.enabled[1] && !running ? `<details class="asr"><summary style="cursor:pointer;font-weight:500;min-height:32px">調整辨識設定</summary>
              <div style="display:flex;flex-direction:column;gap:10px;margin-top:8px">${asrFields("j", job.options)}
              <div><button class="btn primary" id="asr-rerun">用新設定重新聽寫</button></div></div></details>` : ""}
            <div class="row">
              ${EDIT_TAB[sel] && job.enabled[sel] ? `<a class="btn primary" href="#/job/${encodeURIComponent(job.id)}/edit?tab=${EDIT_TAB[sel]}">在進階編輯中調整</a>` : ""}
              ${job.enabled[sel] && !running ? `<button class="btn" id="rerun-step">從這步重新處理</button>` : ""}
            </div>
          </section>
          <details class="card" id="logbox" ${logOpen ? "open" : ""}><summary style="cursor:pointer;font-weight:500;min-height:32px">處理紀錄</summary><pre class="log" id="log"></pre></details>
        </div>
        <aside class="side">
          <section class="card" style="display:flex;flex-direction:column;gap:12px">
            <h2 style="margin:0;font-size:16px">需要你確認（${job.confirms.length}）</h2>
            ${job.confirms.length ? job.confirms.map((c) => `<a class="warn confirm" href="#/job/${encodeURIComponent(job.id)}/edit?tab=slides">
              <b>第 ${esc(c.page)} 頁換頁時間信心低</b><span class="muted num">${fmt(c.time)} · 講者沒提到投影片上的字 → 打開編輯</span></a>`).join("") : '<p class="muted" style="margin:0">目前沒有</p>'}
          </section>
          <section class="card outputs"><h2 style="margin:0 0 4px;font-size:16px">輸出檔案</h2>
            ${job.outputs.length ? job.outputs.map((o) => `<a href="/api/jobs/${encodeURIComponent(job.id)}/files/${encodeURIComponent(o.name)}?download"><span>${esc(o.name)}</span><span class="muted num">${size(o.size)}</span></a>`).join("") : '<p class="muted" style="margin:0">處理完會出現在這裡</p>'}
          </section>
        </aside>
      </div>
    </section>`;
    $("#log").textContent = (job.log || []).join("\n");
    bindNotify();
    $("#logbox").addEventListener("toggle", (e) => { logOpen = e.target.open; });
    $$("[data-step]").forEach((b) => b.addEventListener("click", () => { sel = pick = +b.dataset.step; render(); }));
    $("#cancel")?.addEventListener("click", async () => { try { await api(`/api/jobs/${encodeURIComponent(job.id)}/cancel`, { method: "POST" }); } catch (e) { toast(e.message); } });
    $("#rerun-all")?.addEventListener("click", () => rerun(job.id, 1));
    $("#rerun-step")?.addEventListener("click", () => rerun(job.id, sel + 1));
    $("#asr-rerun")?.addEventListener("click", () => {
      if (!confirm("重新聽寫會取代目前的講稿（包括手動校對過的字幕），確定嗎？")) return;
      rerun(job.id, 2, asrValues("j"), true);
    });
    bindMeta(job, async () => { job = await api(`/api/jobs/${encodeURIComponent(id)}`); sig = sigOf(job); render(); poll(); });
  };

  const sigOf = (j) => JSON.stringify([j.status, j.steps, j.confirms, j.outputs, j.warnings, j.progress && Math.round(j.progress.frac * 100), j.meta && j.meta.status]);
  const busy = (j) => j.status === "running" || (j.meta && j.meta.status === "running");
  let polling = false;
  const poll = async () => {
  if (polling) return;
  polling = true;
  while (alive && busy(job)) {
    await new Promise((r) => setTimeout(r, 2000));
    if (!alive) return;
    try { job = await api(`/api/jobs/${encodeURIComponent(id)}`); } catch { continue; }
    const s = sigOf(job);
    noteStatus(job);
    if (job.status === "running") renderChip(job);
    if (s !== sig) {
      if (job.status === "running" && pick == null) sel = (job.current || 1) - 1;
      const was = JSON.parse(sig);
      sig = s; render();
      if (was[6] === "running" && job.meta) toast(job.meta.status === "done" ? "標題與章節已產生" : "標題與章節沒有產生，詳見卡片");
    } else {
      const ov = $("#overall");   // 剩餘時間每次都更新，不用重畫整頁
      if (ov) { ov.outerHTML = overallCard(job); bindNotify(); }
      const log = $("#log");
      if (log) { const bottom = log.scrollTop + log.clientHeight >= log.scrollHeight - 8; log.textContent = (job.log || []).join("\n"); if (bottom) log.scrollTop = log.scrollHeight; }
    }
  }
  polling = false;
  };
  sig = sigOf(job);
  noteStatus(job);
  render();
  poll();
}
function bindNotify() { $("#notify")?.addEventListener("click", askNotify); }

// ── 標題與章節（本機 AI）──
const META_SOURCE = { ollama: "本機 AI", slides: "簡報換頁", none: "—" };
function metaCard(job) {
  const m = job.meta || {}, md = job.metadata;
  const head = (badge) => `<div class="row" style="justify-content:space-between"><h2 style="margin:0;font-size:18px">YouTube 標題與章節</h2>${badge}</div>`;
  if (m.status === "running") {
    return `<section class="card" style="display:flex;flex-direction:column;gap:10px">${head('<span class="badge run">產生中</span>')}
      <div class="bar"><div class="indeterminate"></div></div>
      <p class="muted" style="margin:0">本機 AI 正在讀講稿（已經過 ${mins(Date.now() / 1000 - m.started)}）。沒有顯示卡的電腦，長片約需 3～10 分鐘；講稿不會離開這台電腦。</p></section>`;
  }
  const err = m.status === "failed" || m.status === "skipped" ? `<div class="err">${esc(m.error)}</div>` : "";
  if (!md) {
    return `<section class="card" style="display:flex;flex-direction:column;gap:10px">${head("")}${err}
      <p class="muted" style="margin:0">用本機 AI（Ollama）讀講稿，產生標題候選、影片說明與 YouTube 章節。沒有 Ollama 時，有簡報就依換頁產生章節。</p>
      <div class="row"><button class="btn primary" id="meta-run">產生標題與章節</button><a class="muted" href="#/settings">AI 設定</a></div></section>`;
  }
  const by = META_SOURCE[md.source] || md.source;
  return `<section class="card meta" style="display:flex;flex-direction:column;gap:12px">
    ${head(`<span class="badge ${md.source === "ollama" ? "done" : ""}">${esc(by)}${md.model ? "：" + esc(md.model) : ""}</span>`)}${err}
    ${(md.warnings || []).length ? `<div class="warn">${md.warnings.map(esc).join("<br>")}</div>` : ""}
    ${md.titles.length ? `<div><span class="field">標題候選（點一下複製）</span><ul class="titles">${md.titles.map((t, i) =>
      `<li><button class="pick" data-copy-title="${i}"><span>${esc(t)}</span><span class="muted num">${[...t].length} 字</span></button></li>`).join("")}</ul></div>` : ""}
    ${md.chapters.length ? `<div><span class="field">章節（${md.chapters.length} 個，時間已含片頭）</span><ol class="chapters">${md.chapters.map((c) =>
      `<li><span class="num">${esc(c.label)}</span>${esc(c.title)}</li>`).join("")}</ol></div>` : ""}
    <label class="field">影片說明（貼到 YouTube 的說明欄；章節要放在說明裡才會出現）
      <textarea id="meta-text" rows="${Math.min(18, md.text.split("\n").length + 2)}">${esc(md.text)}</textarea></label>
    <div class="row"><button class="btn primary" id="meta-copy">複製說明</button><button class="btn" id="meta-save">儲存修改</button>
      <button class="btn" id="meta-run">重新產生</button>
      <a class="muted" href="/api/jobs/${encodeURIComponent(job.id)}/files/youtube-description.txt?download">下載文字檔</a></div>
    <p class="muted" style="margin:0">AI 寫的內容請看過再用；章節時間由程式依字幕計算，不會超出影片長度。${md.stats && md.stats.seconds ? `這次用了 ${mins(md.stats.seconds)}。` : ""}</p>
  </section>`;
}
async function copyText(text) {
  try { await navigator.clipboard.writeText(text); toast("已複製"); }
  catch { toast("瀏覽器不允許自動複製，請手動選取複製"); }
}
function bindMeta(job, refresh) {
  const id = encodeURIComponent(job.id);
  $("#meta-run")?.addEventListener("click", async () => {
    if (job.metadata && $("#meta-text") && $("#meta-text").value !== job.metadata.text && !confirm("重新產生會蓋掉你修改的說明，確定嗎？")) return;
    try { await api(`/api/jobs/${id}/metadata`, { method: "POST", body: {} }); await refresh(); } catch (e) { toast(e.message, 4000); }
  });
  $("#meta-save")?.addEventListener("click", async () => {
    try { await api(`/api/jobs/${id}/metadata`, { method: "PUT", body: { text: $("#meta-text").value } }); toast("已儲存"); await refresh(); } catch (e) { toast(e.message); }
  });
  $("#meta-copy")?.addEventListener("click", () => copyText($("#meta-text").value));
  $$("[data-copy-title]").forEach((b) => b.addEventListener("click", () => copyText(job.metadata.titles[+b.dataset.copyTitle])));
}
async function rerun(id, from, options, retranscribe) {
  askNotify();
  try {
    await api(`/api/jobs/${encodeURIComponent(id)}/rerun`, { method: "POST", body: { from, options, retranscribe: !!retranscribe } });
    if (location.hash === `#/job/${id}`) route(); else location.hash = `#/job/${id}`;
    toast(from > 1 ? `從第 ${from} 步重新處理，前面的步驟沿用` : "全部重新處理");
  } catch (e) { toast(e.message, 4000); }
}

// 打不開專案：已刪除（或網址失效）就說清楚，並忘掉「上次的專案」，上方的步驟才不會一直連到它
function jobMissing(id, e) {
  const gone = /找不到這個工作/.test(e.message);
  if (gone && lastJob === id) { lastJob = ""; localStorage.removeItem("lastJob"); }
  setNav(gone ? "jobs" : "process");
  $("#top-status").textContent = "";
  app.innerHTML = `<section class="page"><div class="card" style="display:flex;flex-direction:column;gap:12px;max-width:640px">
    <h1 style="font-size:22px">${gone ? "這個專案已經不在了" : "打不開這個專案"}</h1>
    <p class="muted" style="margin:0;line-height:1.7">${gone
      ? "可能已經刪除，或瀏覽器記住的是舊的網址。用指令（scripts/pipeline.sh）處理的影片不會出現在網頁的專案清單裡，成品在 <code>output/</code> 資料夾。"
      : esc(e.message)}</p>
    <div class="row"><a class="btn primary" href="#/jobs">看所有專案</a><a class="btn" href="#/">開始新的專案</a></div>
  </div></section>`;
}

// ── 3. 進階編輯 ──
async function editPage(id, tab) {
  let job;
  try { job = await api(`/api/jobs/${encodeURIComponent(id)}`); } catch (e) { return jobMissing(id, e); }
  setNav("edit", id);
  $("#top-status").textContent = job.name;
  const hasSlides = job.enabled[2], hasSubs = job.enabled[4];
  const ok = { slides: hasSlides, speaker: hasSlides, subs: hasSubs, cut: true };
  if (!ok[tab]) tab = hasSlides ? "slides" : hasSubs ? "subs" : "cut";
  const busy = job.status === "running";
  const base = `/api/jobs/${encodeURIComponent(id)}`;
  let [sl, sb, ct, sp] = await Promise.all([
    hasSlides ? api(`${base}/slides`) : { rows: [], pages: 0 },
    hasSubs ? api(`${base}/subs`) : { cues: [] },
    api(`${base}/cut`),
    hasSlides ? api(`${base}/speaker`) : {},
  ]);
  const rows = sl.rows.map((r) => ({ ...r }));
  const cues = sb.cues.map((c) => ({ ...c }));
  let chunks = ct.chunks;          // 目前（或預覽中）的剪輯：[開始, 結束, 保留?]
  let skipCut = tab === "cut";     // 播放時跳過會剪掉的地方
  let dirty = false;
  const crumbName = { slides: "搭配簡報 › 換頁時間", speaker: "搭配簡報 › 講者位置", subs: "字幕 › 逐句校對", cut: "剪掉靜音 › 預覽與門檻" }[tab];
  const weakCount = () => rows.filter((r) => r.weak).length;

  app.innerHTML = `
  <section class="editor">
    <div class="row" style="justify-content:space-between">
      <div class="crumb"><a href="#/job/${encodeURIComponent(id)}">處理流程</a> › ${crumbName} <span id="weak-badge"></span></div>
      <a class="btn" href="#/job/${encodeURIComponent(id)}">回到流程</a>
    </div>
    ${busy ? '<div class="warn">正在處理中，可以先看、先改，等處理完再存檔。</div>' : ""}
    ${!job.proxy ? '<div class="warn" style="font-size:14px">預覽小檔還在產生中，先直接播放原始影片（長影片拖動可能較慢）。</div>' : ""}
    <div class="cols">
      <div class="main" style="display:flex;flex-direction:column;gap:12px">
        <div class="stage">
          <div class="screen">
            <video id="v" preload="metadata" src="${base}/media/source"></video>
            ${hasSlides && tab !== "speaker" ? '<img class="pip" id="pip" alt="這時候的投影片">' : ""}
            ${hasSlides ? `<div class="boxlayer ${tab === "speaker" ? "drawing" : ""}" id="boxlayer"><div class="crop hidden" id="cropbox"></div><div class="sel hidden" id="sel"></div></div>` : ""}
            <div class="cap"><span id="cap" class="hidden"></span></div>
          </div>
          <div class="controls">
            <button id="b-back" aria-label="倒退 5 秒">${ICON.back}</button>
            <button id="b-play" class="play" aria-label="播放">${ICON.play}</button>
            <button id="b-fwd" aria-label="快轉 5 秒">${ICON.fwd}</button>
            <span class="num" id="clock" style="margin-left:8px">0:00.0</span>
            <label class="row" style="gap:6px;font-size:13px;margin-left:12px"><input type="checkbox" id="skip" ${skipCut ? "checked" : ""}>跳過會剪掉的地方</label>
          </div>
        </div>
        <section class="card timeline" aria-label="時間軸">
          <div class="track"><span class="lab">剪輯</span><div class="lane" id="lane-cut" style="height:18px"></div></div>
          ${hasSlides ? '<div class="track"><span class="lab">簡報</span><div class="lane" id="lane-slides"></div></div>' : ""}
          ${hasSlides ? '<div class="track"><span class="lab">講者</span><div class="lane" id="lane-speaker" style="height:18px"></div></div>' : ""}
          ${hasSubs ? '<div class="track"><span class="lab">字幕</span><div class="lane" id="lane-subs" style="height:18px"></div></div>' : ""}
          <p class="muted" style="margin:0;font-size:12px">全部用原始影片的時間。剪輯軌的灰色是會剪掉的靜音，簡報軌的黃色是信心低的換頁。點時間軸可以跳過去。</p>
        </section>
      </div>
      <aside class="side card" style="max-width:460px;flex-basis:400px">
        <div class="tabs" role="tablist" aria-label="編輯項目">
          ${[["slides", "簡報"], ["speaker", "講者"], ["subs", "字幕"], ["cut", "剪輯"]].map(([k, n]) =>
            `<button role="tab" aria-selected="${k === tab}" ${ok[k] ? "" : "disabled"} data-tab="${k}">${n}</button>`).join("")}
        </div>
        <div id="panel" style="display:flex;flex-direction:column;gap:12px;margin-top:14px"></div>
      </aside>
    </div>
  </section>`;

  const v = $("#v");
  const dur = () => (isFinite(v.duration) && v.duration > 0 ? v.duration : job.duration || 1);
  const seek = (t) => { v.currentTime = Math.max(0, Math.min(t, dur() - 0.05)); };
  $$("[data-tab]").forEach((b) => b.addEventListener("click", () => {
    if (dirty && !confirm("還沒存檔，確定要切換？")) return;
    dirty = false;
    location.hash = `#/job/${encodeURIComponent(id)}/edit?tab=${b.dataset.tab}`;
  }));
  $("#b-play").addEventListener("click", () => (v.paused ? v.play() : v.pause()));
  $("#b-back").addEventListener("click", () => seek(v.currentTime - 5));
  $("#b-fwd").addEventListener("click", () => seek(v.currentTime + 5));
  $("#skip").addEventListener("change", (e) => { skipCut = e.target.checked; });
  v.addEventListener("play", () => { $("#b-play").innerHTML = ICON.pause; $("#b-play").setAttribute("aria-label", "暫停"); });
  v.addEventListener("pause", () => { $("#b-play").innerHTML = ICON.play; $("#b-play").setAttribute("aria-label", "播放"); });
  v.addEventListener("loadedmetadata", () => { drawLanes(); tick(); });
  v.addEventListener("timeupdate", tick);
  v.addEventListener("seeked", tick);
  window.onbeforeunload = () => (dirty ? true : undefined);
  const markDirty = () => { dirty = true; const b = $("#save"); if (b && !b.textContent.startsWith("＊")) b.textContent = "＊" + b.textContent; };

  // 時間軸
  function drawLanes() {
    const D = dur();
    const pct = (t) => (100 * t / D).toFixed(3) + "%";
    $("#lane-cut").innerHTML = (chunks.length ? chunks.filter((c) => !c[2]).map(([a, b]) =>
      `<div class="blk spk" style="left:${pct(a)};width:${pct(b - a)};background:#9CA3AF"></div>`).join("")
      : '<div class="muted" style="padding:1px 6px;font-size:11px">還沒有剪輯結果</div>') + '<div class="head"></div>';
    const ls = $("#lane-slides");
    if (ls) {
      const sorted = [...rows].sort((a, b) => a.time - b.time);
      const segs = [];
      if (!sorted.length || sorted[0].time > 0) segs.push({ a: 0, page: "-" });
      sorted.forEach((r) => segs.push({ a: r.time, page: r.page, weak: r.weak }));
      ls.innerHTML = segs.map((x, i) => {
        const b = i + 1 < segs.length ? segs[i + 1].a : D;
        return `<div class="blk ${x.page === "-" ? "spk" : ""} ${x.weak ? "weak" : ""}" style="left:${pct(x.a)};width:${pct(b - x.a)}">${x.page === "-" ? "講者" : esc(x.page)}</div>`;
      }).join("") + '<div class="head"></div>';
    }
    const lk = $("#lane-speaker");
    if (lk) {
      const tr = sp.track;
      if (!tr) lk.innerHTML = `<div class="muted" style="padding:1px 6px;font-size:11px">${sp.status === "running" ? "追蹤中…" : "沒有框選講者：子母畫面顯示完整的攝影機畫面"}</div><div class="head"></div>`;
      else {
        const step = tr.samples.length > 1 ? tr.samples[1][0] - tr.samples[0][0] : 0.25;
        const segs = [];
        tr.samples.forEach(([t, , , f]) => { const l = segs[segs.length - 1]; if (l && l.f === !!f) l.b = t + step; else segs.push({ a: t, b: t + step, f: !!f }); });
        lk.innerHTML = segs.map((x) => `<div class="blk ${x.f ? "found" : "weak"}" style="left:${pct(x.a)};width:${pct(x.b - x.a)}" title="${x.f ? "找到講者" : "跟丟：鏡頭停在最後看到的位置"}"></div>`).join("") + '<div class="head"></div>';
      }
    }
    const lb = $("#lane-subs");
    if (lb) lb.innerHTML = cues.map((c) => `<div class="blk sub" style="left:${pct(c.start)};width:${pct(c.end - c.start)}"></div>`).join("") + '<div class="head"></div>';
    $$(".lane").forEach((l) => (l.onclick = (e) => { const r = l.getBoundingClientRect(); seek(((e.clientX - r.left) / r.width) * dur()); }));
  }
  let lastCue = -2;
  function tick() {
    const t = v.currentTime, D = dur();
    if (skipCut && !v.paused) {
      const c = chunks.find(([a, b, keep]) => !keep && t >= a && t < b - 0.05);
      if (c) { v.currentTime = c[1]; return; }
    }
    $("#clock").textContent = `${fmt(t)} / ${fmt(D)}`;
    $$(".lane .head").forEach((h) => (h.style.left = (100 * t / D) + "%"));
    // 這時候的投影片
    let cur = -1;
    rows.forEach((r, i) => { if (r.time <= t + 0.01 && (cur < 0 || r.time >= rows[cur].time)) cur = i; });
    drawCrop(t);
    const pip = $("#pip");
    if (pip) {
      const page = cur >= 0 ? rows[cur].page : "-";
      if (page === "-") pip.classList.add("hidden");
      else { const u = `${base}/page/${page}.png`; if (pip.dataset.src !== u) { pip.src = u; pip.dataset.src = u; } pip.classList.remove("hidden"); }
    }
    // 這時候的字幕
    const ci = cues.findIndex((c) => c.start <= t && t < c.end);
    const cap = $("#cap");
    if (hasSubs) { cap.textContent = ci >= 0 ? cues[ci].text : ""; cap.classList.toggle("hidden", ci < 0); }
    if (tab === "slides") $$("#panel .item").forEach((el) => el.classList.toggle("cur", +el.dataset.i === cur));
    if (tab === "subs" && ci !== lastCue) {
      lastCue = ci;
      $$("#panel .item").forEach((el) => el.classList.toggle("cur", +el.dataset.i === ci));
      const el = $(`#panel .item[data-i="${ci}"]`);
      if (el && !v.paused && !el.contains(document.activeElement)) el.scrollIntoView({ block: "nearest" });
    }
  }

  // 講者裁切範圍：播放時畫出子母畫面會顯示的地方
  function drawCrop(t) {
    const cb = $("#cropbox"), tr = sp.track;
    if (!cb) return;
    if (!tr || !tr.path.length) { cb.classList.add("hidden"); return; }
    let lo = 0, hi = tr.path.length - 1;
    while (lo < hi) { const m = (lo + hi + 1) >> 1; if (tr.path[m][0] <= t) lo = m; else hi = m - 1; }
    const [, x, y] = tr.path[lo], W = tr.video.w, H = tr.video.h;
    Object.assign(cb.style, { left: (100 * x / W) + "%", top: (100 * y / H) + "%", width: (100 * tr.crop.w / W) + "%", height: (100 * tr.crop.h / H) + "%" });
    cb.classList.remove("hidden");
  }

  const panel = $("#panel");
  const saveBtn = (label) => `<button class="btn primary" id="save" ${busy ? "disabled" : ""}>${label}</button>`;

  if (tab === "slides") {
    const pageOpts = (p) => `<option value="-" ${p === "-" ? "selected" : ""}>講者全螢幕</option>` +
      Array.from({ length: sl.pages }, (_, k) => `<option value="${k + 1}" ${String(k + 1) === String(p) ? "selected" : ""}>第 ${k + 1} 頁</option>`).join("");
    const draw = () => {
      rows.sort((a, b) => a.time - b.time);
      $("#weak-badge").innerHTML = weakCount() ? `<span class="badge" style="background:#FEF3C7;color:#92400E">${weakCount()} 處待確認</span>` : "";
      panel.innerHTML = `
        <div class="row"><button class="btn" id="add">在目前位置加換頁</button>
          ${weakCount() ? '<button class="btn" id="next-weak">下一處待確認</button>' : ""}</div>
        <div class="list">${rows.map((r, i) => `
          <div class="item ${r.weak ? "weak" : ""}" data-i="${i}">
            <input class="tm num" value="${fmt(r.time)}" aria-label="換頁時間" data-k="time">
            <select data-k="page" aria-label="顯示">${pageOpts(r.page)}</select>
            <span class="row" style="gap:4px;flex-wrap:nowrap">
              <button class="icon" data-act="here" title="改成目前播放位置" aria-label="改成目前播放位置">⌖</button>
              <button class="icon" data-act="go" title="跳到這裡" aria-label="跳到這裡">${ICON.play}</button>
              <button class="icon" data-act="del" title="刪除" aria-label="刪除">${ICON.del}</button></span>
            ${r.note || r.weak ? `<div class="note">${esc(r.note.replace("（信心低，請確認）", ""))}${r.weak ? ' <button class="btn good" data-act="ok" style="min-height:32px;padding:0 10px;margin-left:6px">正確，確認</button>' : ""}</div>` : ""}
          </div>`).join("")}</div>
        <p class="muted" style="margin:0">存檔後從「搭配簡報」重新處理，不用重新降噪、聽寫。</p>
        <div class="row">${saveBtn("存檔並重新合成")}</div>`;
      $("#add").onclick = () => {
        const t = Math.round(v.currentTime * 10) / 10;
        if (rows.some((r) => Math.abs(r.time - t) < 0.05)) return toast("這個時間已經有換頁了");
        const prev = [...rows].reverse().find((r) => r.time < t);
        const next = prev && prev.page !== "-" ? String(Math.min(+prev.page + 1, sl.pages)) : "1";
        rows.push({ time: t, page: next, note: "手動加入", weak: false }); markDirty(); redraw();
      };
      $("#next-weak")?.addEventListener("click", () => {
        const w = rows.filter((r) => r.weak);
        const r = w.find((r) => r.time > v.currentTime + 0.2) || w[0];
        if (r) seek(r.time - 1);
      });
      $$(".item", panel).forEach((el) => {
        const r = rows[+el.dataset.i];
        $('[data-k="time"]', el).onchange = (e) => {
          const t = parseTime(e.target.value);
          if (isNaN(t) || t < 0 || t >= dur()) { toast("時間格式像 1:23.5，且要在影片長度內"); e.target.value = fmt(r.time); return; }
          r.time = t; r.weak = false; markDirty(); redraw();
        };
        $('[data-k="page"]', el).onchange = (e) => { r.page = e.target.value; r.weak = false; markDirty(); redraw(); };
        el.querySelectorAll("[data-act]").forEach((b) => (b.onclick = () => {
          const act = b.dataset.act;
          if (act === "go") return seek(r.time);
          if (act === "here") { r.time = Math.round(v.currentTime * 10) / 10; r.weak = false; }
          if (act === "del") rows.splice(rows.indexOf(r), 1);
          if (act === "ok") r.weak = false;
          markDirty(); redraw();
        }));
      });
      $("#save").onclick = async () => {
        try { await api(`${base}/slides`, { method: "PUT", body: { rows } }); dirty = false; await rerun(id, 3); }
        catch (e) { toast(e.message, 4000); }
      };
    };
    var redraw = () => { draw(); drawLanes(); tick(); };
    draw();
  } else if (tab === "speaker") {
    let sel = sp.box ? { x: sp.box[0], y: sp.box[1], w: sp.box[2], h: sp.box[3], at: sp.at } : null;
    const showSel = () => {
      const el = $("#sel");
      if (!sel || (sp.track && !sel.fresh)) { el.classList.add("hidden"); return; }   // 追蹤好後改看虛線框
      Object.assign(el.style, { left: sel.x * 100 + "%", top: sel.y * 100 + "%", width: sel.w * 100 + "%", height: sel.h * 100 + "%" });
      el.classList.remove("hidden");
    };
    const renderSp = () => {
      const tr = sp.track, running = sp.status === "running";
      panel.innerHTML = `
        <p style="margin:0">讓子母畫面只顯示講者，而且他走動時會自動跟著他。</p>
        <ol class="muted" style="margin:0;padding-left:20px;display:flex;flex-direction:column;gap:4px">
          <li>拖到講者清楚出現的時間</li><li>在畫面上拖曳，框住講者（頭到腰，左右留一點空間）</li><li>按「開始追蹤」，完成後再套用</li></ol>
        <div class="kv"><span class="k">框選</span><span class="v" id="sp-box">${sel ? `在 ${fmt(sel.at)} 框選（寬 ${Math.round(sel.w * 100)}%、高 ${Math.round(sel.h * 100)}%）` : "還沒有框選"}</span></div>
        <div class="row"><button class="btn primary" id="sp-track" ${!sel || running || busy ? "disabled" : ""}>開始追蹤</button>
          ${sp.status ? `<button class="btn" id="sp-clear" ${running ? "disabled" : ""}>清除，改回完整畫面</button>` : ""}</div>
        ${running ? `<div class="bar"><div style="width:${Math.max(3, Math.round((sp.progress || 0) * 100))}%"></div></div>
          <p class="muted" style="margin:0">追蹤中 ${Math.round((sp.progress || 0) * 100)}%（約影片長度的 1/10，65 分鐘約 6 分鐘；可以離開這頁）</p>` : ""}
        ${sp.status === "failed" ? `<div class="err">${esc(sp.error)}</div>` : ""}
        ${tr ? `<div class="kv"><span class="k">結果</span><span class="v">${Math.round(tr.found_ratio * 100)}% 的時間找到講者，花了 ${mins(tr.elapsed)}</span></div>
          ${tr.lost.length ? `<p class="muted" style="margin:0">跟丟的時段（鏡頭會停在最後看到的位置），點一下檢查：</p>
            <div class="list">${tr.lost.slice(0, 50).map(([a, b], i) => `<button class="item lost" data-lost="${i}"><span class="num">${fmt(a)} – ${fmt(b)}</span><span class="muted">${mins(b - a)}</span></button>`).join("")}</div>`
            : '<p class="muted" style="margin:0">整支影片都有找到講者。</p>'}
          <p class="muted" style="margin:0">播放時，畫面上的虛線框就是子母畫面會顯示的範圍。不準的話換個時間重新框選。</p>
          <div class="row">${saveBtn("套用並從簡報重新處理")}</div>` : ""}`;
      $("#sp-track")?.addEventListener("click", async () => {
        try { sp = await api(`${base}/speaker`, { method: "PUT", body: { box: [sel.x, sel.y, sel.w, sel.h], at: sel.at } }); renderSp(); drawLanes(); poll(); } catch (e) { toast(e.message, 4000); }
      });
      $("#sp-clear")?.addEventListener("click", async () => {
        if (!confirm("清除講者框選？子母畫面會改回完整的攝影機畫面（要重新處理才會生效）。")) return;
        try { await api(`${base}/speaker`, { method: "DELETE" }); sp = {}; sel = null; showSel(); renderSp(); drawLanes(); drawCrop(v.currentTime); } catch (e) { toast(e.message); }
      });
      $$("[data-lost]", panel).forEach((b) => b.addEventListener("click", () => { v.pause(); seek(tr.lost[+b.dataset.lost][0]); }));
      $("#save")?.addEventListener("click", () => rerun(id, 3));
    };
    const poll = async () => {
      while (sp.status === "running" && location.hash.includes("tab=speaker")) {
        await new Promise((r) => setTimeout(r, 1500));
        try { sp = await api(`${base}/speaker`); } catch { continue; }
        renderSp();
        if (sp.status !== "running") { if (sel) sel.fresh = false; showSel(); drawLanes(); drawCrop(v.currentTime); toast(sp.status === "done" ? "講者追蹤完成" : "講者追蹤失敗"); }
      }
    };
    // 在畫面上拖曳框選
    const layer = $("#boxlayer");
    let start = null;
    const pt = (e) => { const r = layer.getBoundingClientRect(); return [Math.min(1, Math.max(0, (e.clientX - r.left) / r.width)), Math.min(1, Math.max(0, (e.clientY - r.top) / r.height))]; };
    layer.addEventListener("pointerdown", (e) => { v.pause(); start = pt(e); layer.setPointerCapture(e.pointerId); e.preventDefault(); });
    layer.addEventListener("pointermove", (e) => {
      if (!start) return;
      const [x2, y2] = pt(e);
      sel = { x: Math.min(start[0], x2), y: Math.min(start[1], y2), w: Math.abs(x2 - start[0]), h: Math.abs(y2 - start[1]), at: v.currentTime, fresh: true };
      showSel();
    });
    layer.addEventListener("pointerup", () => {
      if (!start) return;
      start = null;
      if (!sel || sel.w < 0.02 || sel.h < 0.02) { sel = sp.box ? { x: sp.box[0], y: sp.box[1], w: sp.box[2], h: sp.box[3], at: sp.at } : null; showSel(); return toast("框太小了，請拖曳框住講者"); }
      renderSp();
    });
    showSel();
    renderSp();
    poll();
  } else if (tab === "subs") {
    let filter = "";
    const draw = () => {
      const q = filter.trim();
      panel.innerHTML = `
        <div class="row"><input class="inp" id="q" placeholder="搜尋字幕" value="${esc(filter)}" style="flex:1;min-width:0" aria-label="搜尋字幕">
          <span class="muted">${cues.length} 句</span></div>
        <div class="row"><input class="inp" id="find" placeholder="找" style="flex:1;min-width:0" aria-label="要取代的文字">
          <input class="inp" id="repl" placeholder="取代成" style="flex:1;min-width:0" aria-label="取代成"><button class="btn" id="replace">全部取代</button></div>
        <div class="list">${cues.map((c, i) => q && !c.text.includes(q) ? "" : `
          <div class="item" data-i="${i}" style="grid-template-columns:auto 1fr">
            <button class="btn num" data-act="go" style="min-height:40px;padding:0 8px;font-size:13px" aria-label="跳到 ${fmt(c.start)}">${fmt(c.start)}</button>
            <textarea rows="1" aria-label="${fmt(c.start)} 的字幕">${esc(c.text)}</textarea>
          </div>`).join("")}</div>
        ${cues.length ? "" : '<p class="muted">還沒有講稿（處理完「語音聽寫」之後才會有）。</p>'}
        <p class="muted" style="margin:0">講稿用原始影片的時間；存檔後換算成剪輯後的時間重新燒錄，不會重新聽寫。之後改剪靜音也不會失效。</p>
        <div class="row">${saveBtn("存檔並重新燒錄")}</div>`;
      $("#q").oninput = (e) => { filter = e.target.value; const pos = e.target.selectionStart; draw(); $("#q").focus(); $("#q").setSelectionRange(pos, pos); };
      $$(".item", panel).forEach((el) => {
        const c = cues[+el.dataset.i];
        $("textarea", el).oninput = (e) => { c.text = e.target.value; markDirty(); lastCue = -2; tick(); };
        $("[data-act=go]", el).onclick = () => seek(c.start + 0.01);
      });
      $("#replace").onclick = () => {
        const f = $("#find").value, r = $("#repl").value;
        if (!f) return;
        let n = 0;
        cues.forEach((c) => { const parts = c.text.split(f); n += parts.length - 1; c.text = parts.join(r); });
        if (n) { markDirty(); draw(); lastCue = -2; tick(); }
        toast(n ? `取代了 ${n} 處` : "找不到");
      };
      $("#save").onclick = async () => {
        try { await api(`${base}/subs`, { method: "PUT", body: { cues } }); dirty = false; await rerun(id, 5); }
        catch (e) { toast(e.message, 4000); }
      };
    };
    draw();
  } else {
    const o = job.options;
    const kept = () => chunks.filter((c) => c[2]).reduce((a, c) => a + c[1] - c[0], 0);
    const total = () => chunks.reduce((a, c) => a + c[1] - c[0], 0);
    const summary = () => chunks.length
      ? `剪掉 <b>${mins(total() - kept())}</b>，剩下 <b>${mins(kept())}</b>（${chunks.filter((c) => !c[2]).length} 處）`
      : "還沒有剪輯結果，按「分析」看看會剪掉多少。";
    panel.innerHTML = `
      <label class="row"><input type="checkbox" id="c-on" ${job.enabled[3] ? "checked" : ""}>剪掉靜音</label>
      <label class="field">靜音門檻：<span class="num" id="th-v">${parseFloat(o.threshold)}%</span>
        <input type="range" id="c-th" min="1" max="15" step="0.5" value="${parseFloat(o.threshold)}" style="accent-color:var(--accent);min-height:44px"></label>
      <p class="muted" style="margin:0">數字越大，越小聲的地方會被當成靜音剪掉。剪太多就調低。</p>
      <label class="field">說話前後保留（秒）<input id="c-mg" class="num" value="${parseFloat(o.margin)}" inputmode="decimal"></label>
      <div class="row"><button class="btn" id="analyze">分析（不輸出影片）</button><span class="muted" id="an-st"></span></div>
      <div class="kv"><span class="k">結果</span><span class="v" id="sum">${summary()}</span></div>
      <p class="muted" style="margin:0">勾著「跳過會剪掉的地方」播放，就是剪完的樣子。滿意了再套用，長影片可以省下好幾次重新編碼。</p>
      <div class="row">${saveBtn("套用並從剪靜音重新處理")}</div>`;
    $("#c-th").oninput = (e) => { $("#th-v").textContent = e.target.value + "%"; };
    $("#analyze").onclick = async () => {
      const mg = parseFloat($("#c-mg").value);
      if (!(mg >= 0)) return toast("保留秒數要是數字");
      $("#analyze").disabled = true; $("#an-st").textContent = "分析中…（長影片約需幾十秒）";
      try {
        const r = await api(`${base}/cutpreview`, { method: "POST", body: { threshold: $("#c-th").value + "%", margin: mg + "s" } });
        chunks = r.chunks; $("#sum").innerHTML = summary(); drawLanes(); markDirty();
        $("#an-st").textContent = "完成，可以播放預覽";
      } catch (e) { toast(e.message, 4000); $("#an-st").textContent = ""; }
      $("#analyze").disabled = false;
    };
    $("#save").onclick = () => {
      const mg = parseFloat($("#c-mg").value);
      if (!(mg >= 0)) return toast("保留秒數要是數字");
      dirty = false;
      rerun(id, 4, { cut: $("#c-on").checked, threshold: $("#c-th").value + "%", margin: mg + "s" });
    };
  }
  drawLanes();
}


// ── 音效庫 ──
const LIC_NOTE = { "CC0-1.0": "公眾領域，可商用、免標示", "自製": "自己製作", "自有授權": "已取得授權", "Pixabay": "Pixabay 授權", "其他": "使用者聲明" };
let sfxFilter = "";
async function sfxPage() {
  setNav("sfx");
  $("#top-status").textContent = "";
  let d;
  try { d = await api("/api/sfx"); } catch (e) { app.innerHTML = `<section class="page"><div class="err">${esc(e.message)}</div></section>`; return; }
  sfxItems = d.items;
  const cats = [...new Set(d.items.map((e) => e.category))];
  const list = d.items.filter((e) => !sfxFilter || e.category === sfxFilter);
  app.innerHTML = `<section class="page">
    <div class="row" style="justify-content:space-between"><div><h1>音效庫</h1>
      <p class="muted" style="margin:6px 0 0">每個音效都經過：授權確認 → 掃毒 → 格式檢查 → 重新轉檔清除夾帶內容 → 記錄 SHA-256</p></div>
      ${d.items.some((e) => e.builtin) ? "" : '<button class="btn primary" id="builtin">產生內建音效（8 個，CC0）</button>'}</div>
    ${cats.length > 1 ? `<div class="cats" role="group" aria-label="分類"><button data-cat="" aria-pressed="${!sfxFilter}">全部（${d.items.length}）</button>${cats.map((c) =>
      `<button data-cat="${esc(c)}" aria-pressed="${c === sfxFilter}">${esc(c)}</button>`).join("")}</div>` : ""}
    ${list.length ? `<div class="sfx-grid">${list.map((e) => `
      <article class="card sfx">
        <div class="row"><b>${esc(e.name)}</b><span class="muted num">${e.duration.toFixed(1)} 秒</span></div>
        <div class="row" style="justify-content:flex-start;gap:6px"><span class="badge done" title="${esc(LIC_NOTE[e.license] || "")}">${esc(e.license)}</span>
          <span class="badge ${e.scan_status === "clean" ? "done" : ""}">${e.builtin ? "本機合成" : e.scan_status === "clean" ? "已掃毒" : esc(e.scan_status)}</span>
          <span class="badge" title="轉檔後 SHA-256：${esc(e.sha256)}">SHA ${esc(e.sha256.slice(0, 8))}</span></div>
        <div class="muted">${esc(e.source)}${e.author ? " · " + esc(e.author) : ""}${e.origin_url ? ` · <a href="${esc(e.origin_url)}" target="_blank" rel="noopener noreferrer">來源</a>` : ""}</div>
        <div class="row"><button class="play" data-play="${esc(e.id)}" aria-label="播放 ${esc(e.name)}">${ICON.play}</button>
          <button class="btn danger" data-del="${esc(e.id)}" aria-label="刪除 ${esc(e.name)}">${ICON.del}</button></div>
      </article>`).join("")}</div>` : '<p class="muted">音效庫是空的。先按「產生內建音效」，或從下方匯入。</p>'}
    <div class="grid2">
      <div class="card" style="display:flex;flex-direction:column;gap:12px"><h2>匯入音效檔或音效包</h2>
        <p class="muted" style="margin:0">wav、mp3、ogg、flac、m4a，或整包 zip（例如 Kenney 的 CC0 音效包，會自動讀 License.txt 確認授權）。</p>
        <div class="grid2"><label class="field">授權${'<select id="sfx-lic"><option value="">從壓縮檔判斷</option>'}${d.licenses.map((l) => `<option value="${esc(l)}">${esc(l)}（${esc(LIC_NOTE[l] || "")}）</option>`).join("")}</select></label>
          <label class="field">分類<input id="sfx-cat" placeholder="例如：換頁"></label></div>
        <label class="btn">選擇檔案<input id="sfx-file" type="file" accept="audio/*,.zip" class="hidden"></label>
        <div id="sfx-up" class="muted"></div>
      </div>
      <div class="card" style="display:flex;flex-direction:column;gap:12px"><h2>從 Freesound 找 CC0 音效</h2>
        <p class="muted" style="margin:0">只下載 CC0（公眾領域）的音效，下載後一樣經過全部檢查。需要在 <a href="#/settings">設定</a> 填 Freesound API 金鑰。</p>
        <div class="row"><input id="fs-q" class="inp" placeholder="英文關鍵字，例如 whoosh" style="flex:1"><button class="btn" id="fs-go">搜尋並下載</button></div>
        <div id="fs-msg" class="muted"></div>
      </div>
    </div>
    <details class="more"><summary>推薦的公開音效來源（授權清楚、官方網站）</summary><div class="inner">
      <table class="tbl"><tr><th>來源</th><th>授權</th><th>商用</th><th>怎麼匯入</th></tr>
        <tr><td>Kenney（kenney.nl）音效包</td><td>CC0</td><td>可以，免標示</td><td>官網下載 zip → 上方「匯入」</td></tr>
        <tr><td>Freesound（freesound.org）</td><td>只取 CC0</td><td>可以，免標示</td><td>填金鑰後用上方搜尋</td></tr>
        <tr><td>Sonniss GDC Game Audio Bundle</td><td>Sonniss 免版稅授權</td><td>可以</td><td>官網下載 → 匯入時選「自有授權」</td></tr>
        <tr><td>YouTube 音效庫（YouTube 工作室）</td><td>YouTube 授權</td><td>只限 YouTube 影片</td><td>選「自有授權」，只用在 YouTube</td></tr>
        <tr><td>BBC Sound Effects</td><td>RemArc（非商業）</td><td>不行</td><td>不建議用在營利影片</td></tr>
      </table></div></details>
  </section>`;
  let audio = null;
  $$("[data-cat]").forEach((b) => b.addEventListener("click", () => { sfxFilter = b.dataset.cat; sfxPage(); }));
  $$("[data-play]").forEach((b) => b.addEventListener("click", () => {
    if (audio) audio.pause();
    audio = new Audio(`/api/sfx/${encodeURIComponent(b.dataset.play)}/audio`); audio.play();
  }));
  $$("[data-del]").forEach((b) => b.addEventListener("click", async () => {
    if (!confirm("從音效庫刪除這個音效？")) return;
    try { await api(`/api/sfx/${encodeURIComponent(b.dataset.del)}`, { method: "DELETE" }); sfxPage(); } catch (e) { toast(e.message); }
  }));
  $("#builtin")?.addEventListener("click", async (ev) => {
    ev.target.disabled = true;
    try { const r = await api("/api/sfx/builtin", { method: "POST" }); toast(`新增 ${r.added.length} 個內建音效`); sfxPage(); } catch (e) { toast(e.message); ev.target.disabled = false; }
  });
  $("#sfx-file").addEventListener("change", async (ev) => {
    const f = ev.target.files[0]; if (!f) return;
    $("#sfx-up").textContent = `上傳、掃毒與檢查中：${f.name}…`;
    const q = new URLSearchParams({ name: f.name, license: $("#sfx-lic").value, category: $("#sfx-cat").value });
    try {
      const r = await fetch("/api/sfx/upload?" + q, { method: "PUT", body: f, headers: { "X-Edit-Video": "1" } });
      const data = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(data.error || "匯入失敗");
      toast(`已加入 ${data.added.length} 個音效`); sfxPage();
    } catch (e) { $("#sfx-up").innerHTML = `<span class="err" style="display:block">${esc(e.message)}</span>`; }
  });
  $("#fs-go").addEventListener("click", async () => {
    const q = $("#fs-q").value.trim(); if (!q) return;
    $("#fs-msg").textContent = "搜尋、下載與檢查中…";
    try { const r = await api("/api/sfx/freesound", { method: "POST", body: { query: q, n: 5 } }); toast(`新增 ${r.added.length} 個 CC0 音效`); sfxPage(); }
    catch (e) { $("#fs-msg").innerHTML = `<span class="err" style="display:block">${esc(e.message)}</span>`; }
  });
}

// ── 安全中心 ──
const KIND_TEXT = { blocked: "擋下連線", virus: "病毒", scan: "掃毒", reject: "拒收", sfx: "音效", secret: "金鑰", info: "資訊" };
function stateBadge(ok, warn, text) { return `<span class="badge ${ok ? "done" : warn ? "" : "failed"}">${esc(text)}</span>`; }
async function securityPage() {
  setNav("security");
  $("#top-status").textContent = "";
  let r;
  try { r = await api("/api/security"); } catch (e) { app.innerHTML = `<section class="page"><div class="err">${esc(e.message)}</div></section>`; return; }
  const sc = r.scan, fw = r.firewall, dbs = r.database, sk = r.secrets;
  const scanOk = sc.mode !== "off" && !!sc.engine;
  updateSecDot(r);
  app.innerHTML = `<section class="page"><h1>安全中心</h1>
    <div class="grid2">
      <div class="card"><h2>掃毒 ${stateBadge(scanOk, sc.mode === "auto", scanOk ? "運作中" : sc.mode === "off" ? "已關閉" : "未安裝")}</h2>
        <dl class="dl2"><dt>掃毒程式</dt><dd>${esc(sc.engine || "沒有安裝 ClamAV")}</dd>
          <dt>病毒碼</dt><dd>${esc(sc.db.signatures ? `第 ${sc.db.signatures} 版（${sc.db.date}）` : sc.db.version || "—")}</dd>
          <dt>模式</dt><dd>${{ required: "必須掃毒（沒有掃毒程式就拒收）", auto: "有掃毒程式才掃", off: "不掃（不建議）" }[sc.mode]}</dd>
          <dt>範圍</dt><dd>網頁上傳、剪片流程的所有輸入（影片、簡報、音效）、匯入與下載的音效</dd>
          <dt>大檔案</dt><dd>超過 ${sc.chunked_over_gb} GB 分段完整掃描</dd>
          <dt>已掃過</dt><dd>${sc.cached} 個檔案（沒改過不重掃，病毒碼更新後自動重掃）</dd></dl></div>
      <div class="card"><h2>防火牆 ${stateBadge(true, false, "程式層已啟用")}</h2>
        <ul class="checks">${fw.rules.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>
        <dl class="dl2" style="margin-top:12px"><dt>監聽位址</dt><dd class="num">${esc(fw.listen)}</dd>
          <dt>${esc(fw.os.name)}</dt><dd>${stateBadge(fw.os.state === "on", fw.os.state === "unknown", { on: "開啟", off: "關閉", unknown: "無法偵測" }[fw.os.state])} ${esc(fw.os.detail || "")}
          ${fw.os.hint ? `<div class="muted">建議：<code>${esc(fw.os.hint)}</code></div>` : ""}</dd></dl></div>
      <div class="card"><h2>資料庫 ${stateBadge(dbs.connected, !dbs.configured, dbs.connected ? "本機 PostgreSQL" : dbs.configured ? "連不上" : "未設定")}</h2>
        ${dbs.connected ? `<dl class="dl2"><dt>位置</dt><dd>${esc(dbs.where)}（資料庫 ${esc(dbs.database)}）</dd><dt>網路監聽</dt><dd>${esc(dbs.listen)}</dd>
          <dt>版本</dt><dd>${esc(dbs.version)}</dd><dt>紀錄</dt><dd>${Object.entries(dbs.counts).map(([k, v]) => `${esc(k)} ${v}`).join("、")}</dd></dl>`
          : `<p class="muted">${esc(dbs.error)}</p><p class="muted">建立：<code>scripts/db.sh init</code>（只在這台電腦、不開網路連接埠）。沒有資料庫也能正常剪片。</p>`}</div>
      <div class="card"><h2>本機 AI ${stateBadge(r.ai.local && !r.ai.exposed, !r.ai.running, r.ai.exposed ? "對外開放" : r.ai.running ? "只在本機" : "未啟動")}</h2>
        <dl class="dl2"><dt>連線位址</dt><dd class="num">${esc(r.ai.host || "—")}</dd>
          <dt>限制</dt><dd>只連本機的 Ollama，不經過 proxy；講稿不會傳到雲端</dd>
          <dt>Ollama</dt><dd>${r.ai.running ? `執行中 ${esc(r.ai.version)}，模型 ${r.ai.models.length} 個` : esc(r.ai.error || "沒有執行")}</dd></dl>
        ${r.ai.exposed ? `<p class="err">Ollama 正在接受其他電腦的連線（區域網路 ${esc(r.ai.lan_ip)}:11434 連得到），而且 Ollama 沒有密碼保護。
          請拿掉 <code>OLLAMA_HOST=0.0.0.0</code> 設定後重新啟動 Ollama。</p>` : ""}</div>
      <div class="card"><h2>金鑰 ${stateBadge(sk.perms_ok, false, sk.perms_ok ? "只存本機" : "權限太寬")}</h2>
        <dl class="dl2"><dt>存放</dt><dd>${esc(sk.where)}</dd>
          ${sk.keys.map((k) => `<dt>${esc(k.label)}</dt><dd>${k.set ? esc(k.masked) : "未設定"}<div class="muted">只會送到 ${esc(k.hosts.join("、"))}</div></dd>`).join("")}</dl>
        ${sk.perms_ok ? "" : '<p class="err">.secrets 的權限太寬，請執行 <code>chmod 700 .secrets && chmod 600 .secrets/*</code></p>'}</div>
    </div>
    <div class="card"><h2>最近的安全事件</h2>
      ${r.events.length ? `<table class="tbl"><tr><th>時間</th><th>類型</th><th>來源</th><th>內容</th></tr>${r.events.map((e) => `<tr>
        <td class="num">${new Date(e.at * 1000).toLocaleString("zh-TW")}</td><td>${stateBadge(!["virus", "blocked", "reject"].includes(e.kind), e.kind === "blocked", KIND_TEXT[e.kind] || e.kind)}</td>
        <td class="num">${esc(e.ip || "")}</td><td>${esc(e.detail)}</td></tr>`).join("")}</table>` : '<p class="muted">沒有紀錄</p>'}</div>
    ${r.files.length ? `<div class="card"><h2>最近掃描的檔案</h2><table class="tbl"><tr><th>時間</th><th>檔案</th><th>結果</th><th>SHA-256</th></tr>${r.files.map((f) => `<tr>
      <td class="num">${new Date(f.at * 1000).toLocaleString("zh-TW")}</td><td>${esc(f.name)} <span class="muted">${size(f.size)}</span></td>
      <td>${stateBadge(f.status === "clean", f.status === "partial", { clean: "乾淨", infected: "病毒：" + (f.detail || ""), partial: "部分" }[f.status] || f.status)}</td>
      <td class="num" title="${esc(f.sha256)}">${esc(f.sha256.slice(0, 16))}…</td></tr>`).join("")}</table></div>` : ""}
    <div class="card"><h2>為什麼不設定 DMZ？</h2><p style="margin:0">DMZ 會把這台電腦的所有連接埠直接開放到網際網路，等於拆掉路由器的保護。
      這個工具只給本機使用；要從外面（手機、其他電腦）使用，請用 VPN（例如 Tailscale、WireGuard）連回這台電腦，再開 <code>http://127.0.0.1</code>。</p></div>
  </section>`;
}
function updateSecDot(r) {
  const ok = r.scan.mode !== "off" && r.scan.engine;
  $("#sec-dot").className = "dot " + (ok ? (r.firewall.os.state === "off" ? "warn" : "ok") : "bad");
}

// ── 設定 ──
async function settingsPage() {
  setNav("settings");
  $("#top-status").textContent = "";
  let r;
  try { r = await api("/api/settings"); } catch (e) { app.innerHTML = `<section class="page"><div class="err">${esc(e.message)}</div></section>`; return; }
  if (sfxItems === null) await new Promise((ok) => loadSfx(ok));
  const ai = await api("/api/ai").catch(() => ({ running: false, models: [], error: "無法取得狀態" }));
  const d = r.defaults;
  const sel = (id, opts, v) => `<select id="${id}">${opts.map(([a, b]) => `<option value="${a}" ${String(a) === String(v) ? "selected" : ""}>${b}</option>`).join("")}</select>`;
  app.innerHTML = `<section class="page"><h1>設定</h1>
    <div class="card" style="display:flex;flex-direction:column;gap:14px"><h2>新專案的預設值</h2>
      <div class="grid3">
        <label class="field">降噪強度${sel("s-denoise", [["light", "輕度"], ["medium", "中度"], ["strong", "強"]], d.denoise || "medium")}</label>
        <label class="field">靜音門檻（%）<input id="s-threshold" class="num" value="${esc(String(d.threshold).replace("%", ""))}"></label>
        <label class="field">說話前後保留（秒）<input id="s-margin" class="num" value="${esc(String(d.margin).replace("s", ""))}"></label>
        <label class="field">語言${sel("s-language", [["zh", "中文（台灣繁體）"], ["en", "English"], ["ja", "日本語"]], d.language)}</label>
        <label class="field">講者位置${sel("s-pip", [["tr", "右上"], ["tl", "左上"], ["br", "右下"], ["bl", "左下"]], d.pip_pos)}</label>
        <label class="field">換頁音效${sfxSelect("s-sfx-slide", d.sfx_slide)}</label>
        <label class="field">片頭音效${sfxSelect("s-sfx-intro", d.sfx_intro)}</label>
        <label class="field">音效音量<input id="s-sfx-vol" class="num" value="${esc(d.sfx_vol)}"></label>
      </div>
      <h2 style="margin:6px 0 0;font-size:16px">語音辨識（字幕）</h2>
      ${asrFields("s", d)}
      <p class="muted" style="margin:0">詞彙表會套用到每個新專案，適合放常出現的人名、品牌、課程名稱。AI 校正使用下方「本機 AI」的模型；沒有 Ollama 會自動略過。</p>
      <div><button class="btn primary" id="s-save">儲存預設值</button></div></div>
    <div class="card" style="display:flex;flex-direction:column;gap:12px"><h2>本機 AI（字幕校正、標題與章節） ${stateBadge(ai.running && ai.model, ai.running, ai.running ? (ai.model ? "可以使用" : "沒有模型") : "未啟動")}</h2>
      <p class="muted" style="margin:0">用 <a href="https://ollama.com" target="_blank" rel="noopener noreferrer">Ollama</a> 在這台電腦上執行 AI，講稿不會傳到雲端。只連 ${esc(ai.host || "127.0.0.1:11434")}，不接受其他電腦的 AI 服務。</p>
      ${ai.error ? `<p class="warn" style="margin:0">${esc(ai.error)}</p>` : ""}
      <div class="grid3">
        <label class="field">使用的模型<select id="s-ai-model"><option value="">自動挑選${ai.model ? `（目前：${esc(ai.model)}）` : ""}</option>
          ${(ai.models || []).map((m) => `<option value="${esc(m)}" ${m === d.ai_model ? "selected" : ""}>${esc(m)}</option>`).join("")}
          ${d.ai_model && !(ai.models || []).includes(d.ai_model) ? `<option value="${esc(d.ai_model)}" selected>${esc(d.ai_model)}（未安裝）</option>` : ""}</select></label>
        <label class="row" style="font-size:14px;align-self:end;min-height:40px"><input type="checkbox" id="s-ai-meta" ${d.ai_meta !== false ? "checked" : ""}>新專案完成後自動產生</label>
      </div>
      <p class="muted" style="margin:0">第一次使用：安裝 Ollama 後執行 <code>ollama pull qwen2.5:7b</code>（約 4.7 GB，需 8 GB 以上記憶體）；記憶體 8 GB 以下用 <code>qwen2.5:3b</code>。
        改完按上方「儲存預設值」。</p></div>
    <div class="card" style="display:flex;flex-direction:column;gap:12px"><h2>API 金鑰</h2>
      <p class="muted" style="margin:0">金鑰只存在這台電腦的 <code>.secrets/</code>（不進版控、不上傳），每把金鑰只會送到它自己的服務；存好後畫面只顯示前 4 碼。</p>
      ${r.keys.map((k) => `<div class="row"><label class="field" style="flex:1">${esc(k.label)}${k.set ? `（目前：${esc(k.masked)}）` : ""}
          <input type="password" id="key-${esc(k.name)}" autocomplete="off" placeholder="${k.set ? "輸入新的金鑰以更換" : "貼上金鑰"}"></label>
        <button class="btn" data-key="${esc(k.name)}">儲存</button>${k.set ? `<button class="btn danger" data-unkey="${esc(k.name)}">刪除</button>` : ""}
        <a class="muted" href="${esc(k.apply)}" target="_blank" rel="noopener noreferrer">申請金鑰</a></div>`).join("")}</div>
    <div class="card"><h2>本機資料庫（PostgreSQL）</h2>
      ${r.db.connected ? `<p style="margin:0">已連線：${esc(r.db.where)}，網路監聽：${esc(r.db.listen)}。記錄專案、掃毒結果、安全事件與音效來源。</p>`
        : `<p class="muted" style="margin:0">${esc(r.db.error)}</p>`}
      <p class="muted">指令：<code>scripts/db.sh init</code> 建立、<code>scripts/db.sh status</code> 狀態、<code>scripts/db.sh backup</code> 備份到 data/backups/。只接受本機資料庫，雲端位址會被拒絕。</p></div>
  </section>`;
  $("#s-save").addEventListener("click", async () => {
    const v = (id) => $("#" + id).value;
    const defaults = { denoise: v("s-denoise"), threshold: (parseFloat(v("s-threshold")) || 4) + "%", margin: (parseFloat(v("s-margin")) || 0.2) + "s",
      ...asrValues("s"), language: v("s-language"), pip_pos: v("s-pip"), sfx_slide: v("s-sfx-slide"), sfx_intro: v("s-sfx-intro"), sfx_vol: parseFloat(v("s-sfx-vol")) || 0.5,
      ai_model: v("s-ai-model"), ai_meta: $("#s-ai-meta").checked };
    try {
      const res = await api("/api/settings", { method: "PUT", body: { defaults } });
      info && (info.defaults = res.defaults);
      Object.assign(more, { denoise: defaults.denoise, threshold: String(parseFloat(defaults.threshold)), margin: String(parseFloat(defaults.margin)),
        model: defaults.model, beam: defaults.beam, glossary: defaults.glossary, ai_fix: defaults.ai_fix, language: defaults.language, pip_pos: defaults.pip_pos, sfx_slide: defaults.sfx_slide, sfx_intro: defaults.sfx_intro, sfx_vol: defaults.sfx_vol,
        ai_model: defaults.ai_model, ai_meta: defaults.ai_meta });
      toast("已儲存");
    } catch (e) { toast(e.message); }
  });
  $$("[data-key]").forEach((b) => b.addEventListener("click", async () => {
    const inp = $(`#key-${b.dataset.key}`);
    if (!inp.value.trim()) return toast("請先貼上金鑰");
    try { await api(`/api/keys/${b.dataset.key}`, { method: "PUT", body: { value: inp.value } }); inp.value = ""; toast("已儲存在本機"); settingsPage(); } catch (e) { toast(e.message); }
  }));
  $$("[data-unkey]").forEach((b) => b.addEventListener("click", async () => {
    if (!confirm("刪除這把金鑰？")) return;
    try { await api(`/api/keys/${b.dataset.unkey}`, { method: "DELETE" }); settingsPage(); } catch (e) { toast(e.message); }
  }));
}

// ── 說明 ──
function helpPage() {
  setNav("help");
  $("#top-status").textContent = "";
  app.innerHTML = `<section class="page"><h1>說明</h1>
    <div class="grid2">
      <div class="card"><h2>三步驟</h2><ol style="margin:0;padding-left:20px;display:flex;flex-direction:column;gap:6px">
        <li><b>開始</b>：放入影片（可加 PDF 簡報），勾選要做的事。檔案會先掃毒。</li>
        <li><b>處理流程</b>：看 8 個步驟的進度；點步驟看設定，可以只從某一步重跑。</li>
        <li><b>進階編輯</b>：修改換頁時間、框選講者（子母畫面自動跟著講者）、校對字幕、預覽剪掉的靜音；存檔後只重跑受影響的步驟。</li></ol></div>
      <div class="card"><h2>功能列</h2><dl class="dl2">
        <dt>專案</dt><dd>所有處理過的影片，可打開或刪除</dd>
        <dt>音效庫</dt><dd>換頁、片頭音效；只收經過驗證的音效</dd>
        <dt>安全中心</dt><dd>掃毒、防火牆、資料庫、金鑰狀態與安全事件</dd>
        <dt>設定</dt><dd>新專案預設值、本機 AI 模型、API 金鑰</dd></dl></div>
      <div class="card"><h2>標題與章節</h2><ul style="margin:0;padding-left:20px;display:flex;flex-direction:column;gap:6px">
        <li>處理完成後，本機 AI（Ollama）會讀講稿產生標題候選、說明與 YouTube 章節，顯示在處理流程頁。</li>
        <li>講稿不會上傳；章節時間由程式依字幕計算，符合 YouTube 規則。</li>
        <li>第一次使用要安裝 Ollama 並執行 <code>ollama pull qwen2.5:7b</code>。沒有 Ollama 時，有簡報就依換頁產生章節。</li></ul></div>
      <div class="card"><h2>長影片的建議</h2><ul style="margin:0;padding-left:20px;display:flex;flex-direction:column;gap:6px">
        <li>處理時間約影片長度的 0.5～2 倍；處理中可以關掉瀏覽器。</li>
        <li>處理中右上角會顯示整體進度和預計幾點完成（瀏覽器分頁標題也會顯示百分比）；按「完成時通知我」，做完會跳出系統通知。預計時間依這台電腦之前的處理速度計算，處理過越多次越準。</li>
        <li>單一檔案上限 50 GB（可用環境變數 <code>MAX_UPLOAD_GB</code> 調整）；硬碟請預留原始檔約 5 倍空間。</li>
        <li>完整操作說明、各平台大小限制見專案裡的 <code>docs/使用說明.md</code>。</li>
        <li>先校對字幕、確認換頁，再調整剪靜音門檻，不用重新聽寫。</li>
        <li>Shorts、Reels 等有長度上限，超過會自動略過。</li></ul></div>
      <div class="card"><h2>安全</h2><ul style="margin:0;padding-left:20px;display:flex;flex-direction:column;gap:6px">
        <li>影片、金鑰、資料庫都只在這台電腦，不上傳雲端。</li>
        <li>網頁只開放本機；遠端請用 VPN，不要設定 DMZ 或連接埠轉發。</li>
        <li>所有拉進來的檔案（影片、簡報、音效）都會先用 ClamAV 掃毒。</li></ul></div>
    </div></section>`;
}
api("/api/security").then(updateSecDot).catch(() => {});

route();
watchJobs();
