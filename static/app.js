"use strict";
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const img = (p, w, v) => p ? `/api/image?path=${encodeURIComponent(p)}${w ? "&w=" + w : ""}${v ? "&v=" + v : ""}` : "";
const STATUS = { new: "未刮削", scraped: "已刮削", review: "待確認", error: "錯誤", ignored: "已忽略" };
const ART_LABEL = { poster: "海報", fanart: "背景圖", banner: "橫幅", clearart: "透明圖", clearlogo: "透明標誌", discart: "光碟圖",
  keyart: "主視覺", landscape: "風景圖", characterart: "角色圖", extrafanart: "額外背景" };
const ART_ABBR = { poster: "P", fanart: "F", banner: "B", clearart: "A", clearlogo: "L", discart: "D", keyart: "K", landscape: "S", characterart: "C", extrafanart: "E" };
const MOVIE_ART = ["poster", "fanart", "banner", "clearart", "clearlogo", "discart", "keyart", "landscape"];
const SHOW_ART = ["poster", "fanart", "banner", "clearart", "clearlogo", "discart", "keyart", "landscape", "characterart"];
const LANGS = [["zh-TW", "繁體中文（台灣）"], ["zh-HK", "繁體中文（香港）"], ["zh-CN", "簡體中文"], ["ja-JP", "日本語"],
  ["ko-KR", "한국어"], ["en-US", "English (US)"], ["en-GB", "English (UK)"]];

async function api(path, opt = {}) {
  const o = { ...opt, headers: { "Content-Type": "application/json" } };
  if (o.body && typeof o.body !== "string") o.body = JSON.stringify(o.body);
  const r = await fetch(path, o);
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(typeof data.detail === "string" ? data.detail : r.statusText);
  return data;
}
function toast(msg, err, action) {
  const t = $("#toast");
  t.innerHTML = esc(msg) + (action ? ` <button class="ghost" id="toastAct">${esc(action[0])}</button>` : "");
  t.className = err ? "err" : ""; t.hidden = false;
  if (action) $("#toastAct").onclick = () => { t.hidden = true; action[1](); };
  clearTimeout(toast.h); toast.h = setTimeout(() => (t.hidden = true), action ? 12000 : err ? 6000 : 3000);
}
// ---------------------------------------------------------------- self-update
// Ported from OpenCodeMgr: check GitHub tags on load (silent), bell badge when a
// newer tag exists, modal to apply (clean git checkout only, ff-only), then restart.
let updateInfoCache = null;
async function checkForUpdateBanner(force = false) {
  try {
    const v = await api("/api/version").catch(() => null);
    if (v && v.version) $("#appVersion").textContent = v.version;
    const info = await api(`/api/check-update${force ? "?force=1" : ""}`);
    updateInfoCache = info;
    if (info && info.current && $("#appVersion")) $("#appVersion").textContent = info.current;
    const bell = $("#update-bell");
    if (bell && info && info.hasUpdate) {
      bell.hidden = false;
      $("#updateBadge").textContent = "NEW";
      bell.title = `有新版本可更新：${info.current} → ${info.latest}`;
    } else if (bell) {
      bell.hidden = true;
    }
    return info;
  } catch { return null; }   // update check must never break the app
}
function renderUpdateModal(info) {
  const body = $("#updateBody");
  if (!info || !info.ok) {
    body.innerHTML = `<div class="pad"><h3>檢查更新</h3><p class="row warn">更新檢查失敗，請稍後再試。</p>
      <div class="actions"><button id="updRecheck">重新檢查</button><button id="updClose">關閉</button></div></div>`;
  } else if (!info.hasUpdate) {
    body.innerHTML = `<div class="pad"><h3>檢查更新</h3>
      <p class="row ok">已是最新版本 <b>${esc(info.current)}</b></p>
      ${info.reason === "no-tags" ? `<p class="row">尚未取得遠端版本標籤。</p>` : ""}
      <div class="actions"><button id="updRecheck">重新檢查</button><button id="updClose">關閉</button></div></div>`;
  } else {
    body.innerHTML = `<div class="pad"><h3>檢查更新</h3>
      <p class="row">目前版本：<b>${esc(info.current)}</b></p>
      <p class="row">最新版本：<b>${esc(info.latest)}</b></p>
      ${info.dirty ? `<p class="row warn">工作區有未提交的變更，無法自動更新，請先完成或還原後再試。</p>` : ""}
      ${!info.canAutoUpdate && !info.dirty ? `<p class="row warn">此部署無法自動套用更新，請依 README 的更新方式手動更新。</p>` : ""}
      <div class="actions"><button id="updRecheck">重新檢查</button><button id="updClose">取消</button>
      ${info.canAutoUpdate ? `<button class="primary" id="updApply">套用更新</button>` : ""}</div></div>`;
  }
  $("#updClose").onclick = () => $("#updateDlg").close();
  $("#updRecheck").onclick = async () => { renderUpdateModal(await checkForUpdateBanner(true)); };
  const apply = $("#updApply");
  if (apply) apply.onclick = () => applyUpdateAction(info.latest);
}
async function applyUpdateAction(tag) {
  const body = $("#updateBody");
  body.innerHTML = `<div class="pad"><h3>檢查更新</h3><p class="row">正在套用更新…</p></div>`;
  try {
    const res = await api("/api/apply-update", { method: "POST", body: { tag } });
    if (res && res.ok && res.updated) {
      body.innerHTML = `<div class="pad"><h3>檢查更新</h3>
        <p class="row ok">更新完成：<b>${esc(res.from)} → ${esc(res.to)}</b></p>
        <p class="row warn">更新完成，正在重新啟動…</p></div>`;
      toast("更新完成，正在重新啟動…");
      await api("/api/restart", { method: "POST", body: {} }).catch(() => {});
      const deadline = Date.now() + 30000;
      while (Date.now() < deadline) {
        await new Promise((r) => setTimeout(r, 500));
        try {
          const h = await (await fetch("/api/health")).json();
          if (h && h.version === res.to) { location.reload(); return; }
        } catch { /* still restarting */ }
      }
      location.reload();
    } else {
      const reason = (res && res.error) || "unknown";
      body.innerHTML = `<div class="pad"><h3>檢查更新</h3>
        <p class="row warn">更新失敗：${esc(reason)}</p>
        <div class="actions"><button id="updClose">關閉</button></div></div>`;
      $("#updClose").onclick = () => $("#updateDlg").close();
    }
  } catch (e) {
    body.innerHTML = `<div class="pad"><h3>檢查更新</h3><p class="row warn">更新檢查失敗，請稍後再試。</p>
      <div class="actions"><button id="updClose">關閉</button></div></div>`;
    $("#updClose").onclick = () => $("#updateDlg").close();
  }
}
$("#update-bell").onclick = () => { renderUpdateModal(updateInfoCache); $("#updateDlg").showModal(); };


const fmtSize = (n) => !n ? "" : n >= 1 << 30 ? (n / (1 << 30)).toFixed(1) + " GB" : Math.round(n / (1 << 20)) + " MB";
const fmtDate = (t) => { if (!t) return ""; const d = new Date(t * 1000); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`; };
const seasonName = (sn) => (sn === 0 ? "特別篇" : sn < 0 ? "未分類" : `第 ${sn} 季`);
const se = (s, e) => `S${String(s).padStart(2, "0")}E${String(e).padStart(2, "0")}`;
const confirmBox = (msg) => window.confirm(msg);

const state = { view: "movies", status: "", q: "", source: "", items: [], all: [], settings: null,
  sel: new Set(), selecting: false, lastIdx: -1, openShows: new Set(), dupIds: null, opts: null };
const kindApi = () => (state.view === "shows" ? "shows" : "movies");

// ------------------------------------------------------------------ views
function setView(v) {
  state.view = v;
  $$("#tabs button").forEach((b) => b.classList.toggle("on", b.dataset.view === v));
  $("#view-library").hidden = !(v === "movies" || v === "shows");
  $("#view-sets").hidden = v !== "sets";
  $("#view-tasks").hidden = v !== "tasks";
  $("#view-settings").hidden = v !== "settings";
  if (v === "sets") renderSetsView();
  closeMenu(); $("#filterPanel").hidden = true;
  if (v === "movies" || v === "shows") {
    const u = ui();
    state.status = u.status || ""; state.source = u.source || ""; state.items = []; state.all = []; state.dupIds = null;
    $("#grid").innerHTML = "";
    syncViewControls(); setSelecting(false); loadLibrary();
  }
  if (v === "tasks") renderTasks();
  if (v === "settings") loadSettings();
}
// TMDB API 非設不可: 沒設時齒輪(設定頁籤)亮紅燈, 進設定頁也有紅框警示。
const tmdbMissing = () => state.settings && !state.settings.tmdb_key_set;
const syncTmdbWarn = () => {
  const b = $("#settingsBtn");
  if (b) {
    b.classList.toggle("tmdb-missing", tmdbMissing());
    b.title = tmdbMissing() ? "尚未設定 TMDB API Key — 刮削無法使用，請先到設定填寫" : "";
  }
};
$$("#tabs button").forEach((b) => (b.onclick = () => setView(b.dataset.view)));

let libSeq = 0;
async function loadLibrary() {
  if (state.view !== "movies" && state.view !== "shows") return;
  const k = kindApi(), seq = ++libSeq;
  const p = new URLSearchParams({ q: state.q, status: state.status, source: state.source });
  const data = await api(`/api/${k}?${p}`);
  if (seq !== libSeq) return; // a newer request (e.g. tab switch) superseded this one
  state.all = data.items;
  if (activeFilters().dup && !state.dupIds) state.dupIds = new Set((await api(`/api/${k}/duplicates`)).ids);
  applyFilters();
  renderChips(data.counts);
  renderGrid();
  if (!state.settings) state.settings = await api("/api/settings");
  const srcs = k === "shows" ? state.settings.tv_sources : state.settings.movie_sources;
  const sel = $("#source"), cur = state.source;
  sel.innerHTML = `<option value="">全部來源</option>` + srcs.map((s) => `<option ${s === cur ? "selected" : ""}>${esc(s)}</option>`).join("");
}
function renderChips(counts) {
  const total = Object.entries(counts).reduce((a, [s, n]) => a + (s === "ignored" ? 0 : n), 0);
  const defs = [["", "全部", total], ...Object.keys(STATUS).map((s) => [s, STATUS[s], counts[s] || 0])];
  $("#chips").innerHTML = defs.map(([s, l, n]) => `<button data-s="${s}" class="${state.status === s ? "on" : ""}">${l} ${n}</button>`).join("");
  $$("#chips button").forEach((b) => (b.onclick = () => { state.status = b.dataset.s; saveUi({ status: state.status }); loadLibrary(); }));
}

// ------------------------------------------------------------------ view state (saved on the server per tab)
const SORTS = {
  movies: [["title", "片名"], ["sorttitle", "排序用片名"], ["original_title", "原文片名"], ["year", "年份"], ["premiered", "上映日"],
    ["added", "加入時間（檔案日期）"], ["dateadded", "NFO 加入日期"], ["rating", "評分"], ["votes", "評分人數"], ["size", "檔案大小"],
    ["runtime", "片長"], ["res", "解析度"], ["collection", "電影集"], ["mpaa", "分級"], ["status", "狀態"], ["path", "路徑"]],
  shows: [["title", "劇名"], ["sorttitle", "排序用劇名"], ["original_title", "原文劇名"], ["year", "年份"], ["premiered", "首播日"],
    ["added", "最新一集時間"], ["rating", "評分"], ["ep_count", "集數"], ["missing_scrape", "未刮集數"], ["missing", "缺集數"],
    ["seasons", "季數"], ["aired_status", "播出狀態"], ["status", "狀態"], ["path", "路徑"]],
};
const RES_ORDER = { "4320p": 9, "2160p": 8, "1440p": 7, "1080p": 6, "720p": 5, "576p": 4, "540p": 3, "480p": 2, SD: 1 };
const UI_DEFAULT = { view: "large", sort: "title", dir: "asc", status: "", source: "", filters: {}, presets: {}, cols: null };
const ui = () => ({ ...UI_DEFAULT, ...(((state.settings && state.settings.ui) || {})[kindApi()] || {}) });
let uiTimer;
function saveUi(patch) {
  if (!state.settings) return;
  const all = { ...(state.settings.ui || {}) };
  all[kindApi()] = { ...ui(), ...patch };
  state.settings.ui = all;
  clearTimeout(uiTimer);
  uiTimer = setTimeout(() => api("/api/settings", { method: "PUT", body: { ui: all } }).catch(() => {}), 500);
}
function syncViewControls() {
  const u = ui(), k = kindApi();
  $$("#viewSw button").forEach((b) => { b.hidden = b.dataset.only && b.dataset.only !== k; b.classList.toggle("on", b.dataset.v === u.view); });
  $("#sort").innerHTML = SORTS[k].map(([key, l]) => `<option value="${key}" ${key === u.sort ? "selected" : ""}>排序：${l}</option>`).join("");
  $("#sortDir").textContent = u.dir === "asc" ? "↑ 遞增" : "↓ 遞減";
  $("#colBtn").hidden = u.view !== "list";
  const n = Object.keys(activeFilters()).length;
  $("#filterBtn").textContent = n ? `篩選 (${n})` : "篩選";
  $("#filterBtn").classList.toggle("on", !!n);
}
$$("#viewSw button").forEach((b) => (b.onclick = () => { saveUi({ view: b.dataset.v }); syncViewControls(); renderGrid(); }));
$("#sort").onchange = (e) => { saveUi({ sort: e.target.value }); renderGrid(); };
$("#sortDir").onclick = () => { saveUi({ dir: ui().dir === "asc" ? "desc" : "asc" }); syncViewControls(); renderGrid(); };

const collator = new Intl.Collator("zh-Hant", { numeric: true, sensitivity: "base" });
const tOf = (it) => it.title || it.parsed_title || "";
function sortItems() {
  const { sort, dir } = ui();
  const val = {
    title: tOf, sorttitle: (it) => it.sorttitle || tOf(it), path: (it) => it.path || it.dir || "",
    status: (it) => (it.ignored ? "ignored" : it.status), year: (it) => it.year || it.parsed_year,
    missing_scrape: (it) => (it.ep_count || 0) - (it.ep_scraped || 0), seasons: (it) => (it.seasons || []).filter(([s]) => s > 0).length,
    res: (it) => RES_ORDER[(it.mi || {}).res] || null,
  }[sort] || ((it) => it[sort]);
  const strCmp = ["title", "sorttitle", "original_title", "path", "status", "premiered", "dateadded", "collection", "mpaa", "aired_status"].includes(sort);
  state.items.sort((a, b) => {
    const x = val(a), y = val(b);
    if (x == null || x === "") return (y == null || y === "") ? collator.compare(tOf(a), tOf(b)) : 1; // empty values last
    if (y == null || y === "") return -1;
    const c = strCmp ? collator.compare(String(x), String(y)) : x - y;
    return (dir === "asc" ? c : -c) || collator.compare(tOf(a), tOf(b));
  });
}

// ------------------------------------------------------------------ filters (TMM filter dialog, run in the browser)
const uniq = (arr) => [...new Set(arr.filter((x) => x !== null && x !== undefined && x !== ""))].sort(collator.compare);
const listOf = (it, k) => (Array.isArray(it[k]) ? it[k] : it[k] ? [it[k]] : []);
const mi = (it) => it.mi || {};
const FILTERS = {
  movies: [
    ["dup", "重複的項目（同 TMDB/IMDb 編號，或同片名同年份）", "bool"],
    ["genres", "類型", "multi", (it) => listOf(it, "genres")],
    ["year", "年份", "range", (it) => it.year || it.parsed_year],
    ["missart", "缺少圖片", "art", null, MOVIE_ART],
    ["nfo", "有 NFO", "bool", (it) => !!it.nfo],
    ["watched", "已看過", "bool", (it) => !!it.watched],
    ["locked", "已鎖定", "bool", (it) => !!it.locked],
    ["collection", "電影集", "multi", (it) => listOf(it, "collection"), "（不屬於任何電影集）"],
    ["edition", "版本", "multi", (it) => listOf(it, "edition"), "（沒有版本）"],
    ["mpaa", "分級", "multi", (it) => listOf(it, "mpaa")],
    ["countries", "國家", "multi", (it) => listOf(it, "countries")],
    ["studios", "製作公司", "multi", (it) => listOf(it, "studios")],
    ["tags", "標籤", "multi", (it) => listOf(it, "tags")],
    ["res", "解析度", "multi", (it) => listOf(mi(it), "res"), "（還沒讀媒體資訊）"],
    ["vcodec", "視訊編碼", "multi", (it) => listOf(mi(it), "vcodec")],
    ["acodec", "音訊", "multi", (it) => listOf(mi(it), "acodec")],
    ["hdr", "HDR", "bool", (it) => !!mi(it).hdr],
    ["subs", "有外掛字幕檔", "bool", (it) => (it.subs || []).length > 0],
    ["slang", "內嵌字幕語言", "multi", (it) => mi(it).slangs || []],
    ["alang", "音軌語言", "multi", (it) => mi(it).alangs || []],
    ["trailer", "NFO 有預告片", "bool", (it) => !!it.trailer],
    ["special", "電視劇特別篇 (OVA/SP)", "bool", (it) => !!it.special],
    ["path", "路徑包含", "text", (it) => it.path || ""],
  ],
  shows: [
    ["dup", "重複的項目（同 TMDB 編號，或同劇名同年份）", "bool"],
    ["missing", "有缺集（已播出、本機沒有）", "bool", (it) => (it.missing || 0) > 0],
    ["newEps", "有還沒刮的集數", "bool", (it) => it.ep_scraped < it.ep_count],
    ["uncat", "有未分類的集數（檔名看不出集數）", "bool", (it) => (it.ep_uncat || 0) > 0],
    ["genres", "類型", "multi", (it) => listOf(it, "genres")],
    ["year", "首播年份", "range", (it) => it.year || it.parsed_year],
    ["aired_status", "播出狀態", "multi", (it) => listOf(it, "aired_status")],
    ["missart", "缺少圖片", "art", null, SHOW_ART],
    ["nfo", "有 NFO", "bool", (it) => !!it.nfo],
    ["watched", "全部看過", "bool", (it) => it.ep_count > 0 && it.ep_watched >= it.ep_count],
    ["locked", "已鎖定", "bool", (it) => !!it.locked],
    ["seasons", "季數", "range", (it) => (it.seasons || []).filter(([s]) => s > 0).length],
    ["studios", "電視台", "multi", (it) => listOf(it, "studios")],
    ["countries", "國家", "multi", (it) => listOf(it, "countries")],
    ["tags", "標籤", "multi", (it) => listOf(it, "tags")],
    ["path", "路徑包含", "text", (it) => it.dir || ""],
  ],
};
const activeFilters = () => ui().filters || {};
function passes(it, key, f, def) {
  const [, , type, get, extra] = def;
  let ok;
  if (type === "bool") ok = key === "dup" ? !!(state.dupIds && state.dupIds.has(it.id)) : get(it);
  else if (type === "multi") {
    const vals = get(it);
    ok = (f.vals || []).some((v) => (v === "\u0000none" ? vals.length === 0 : vals.includes(v)));
  } else if (type === "range") {
    const v = get(it);
    ok = v != null && (f.min == null || f.min === "" || v >= +f.min) && (f.max == null || f.max === "" || v <= +f.max);
  } else if (type === "text") ok = get(it).toLowerCase().includes((f.text || "").toLowerCase());
  else if (type === "art") ok = (f.vals || []).some((t) => !(it.art || []).includes(t));
  return f.mode === "not" ? !ok : ok;
}
function applyFilters() {
  const fs = activeFilters(), defs = FILTERS[kindApi()];
  const entries = Object.entries(fs).map(([k, f]) => [k, f, defs.find((d) => d[0] === k)]).filter((x) => x[2]);
  state.items = state.all.filter((it) => entries.every(([k, f, d]) => passes(it, k, f, d)));
  const sum = $("#filterSum");
  sum.hidden = !entries.length;
  sum.innerHTML = entries.length ? `篩選中：${entries.map(([k, f, d]) => `<span class="fchip">${f.mode === "not" ? "非 " : ""}${esc(d[1].split("（")[0])}${
    f.vals && f.vals.length ? "：" + esc(f.vals.map((v) => (v === "\u0000none" ? "（無）" : ART_LABEL[v] || v)).join("、")) : f.text ? "：" + esc(f.text)
    : f.min || f.max ? `：${f.min || ""}～${f.max || ""}` : ""}<i data-k="${k}" title="移除">✕</i></span>`).join("")}
    <span class="hint">顯示 ${state.items.length} / ${state.all.length}</span> <button class="ghost" id="fClear">全部清除</button>` : "";
  $$("#filterSum i").forEach((x) => (x.onclick = () => { const f = { ...activeFilters() }; delete f[x.dataset.k]; saveUi({ filters: f }); refilter(); }));
  if ($("#fClear")) $("#fClear").onclick = () => { saveUi({ filters: {} }); refilter(); };
}
async function refilter() {
  if (activeFilters().dup && !state.dupIds) state.dupIds = new Set((await api(`/api/${kindApi()}/duplicates`)).ids);
  applyFilters(); syncViewControls(); renderGrid();
  if (!$("#filterPanel").hidden) renderFilterPanel();
}
function renderFilterPanel() {
  const p = $("#filterPanel"), k = kindApi(), fs = activeFilters(), u = ui();
  p.innerHTML = `<div class="dh"><b>篩選器</b><span class="hint">每個條件可選「是／不是」，多個條件同時成立才顯示（同 TMM）</span>
      <div class="spacer"></div><button class="ghost" id="fpClose">✕</button></div>
    <div class="presets"><select id="fpPreset"><option value="">— 已存的篩選組合 —</option>${Object.keys(u.presets || {}).map((n) => `<option>${esc(n)}</option>`).join("")}</select>
      <button id="fpSave" class="ghost">存成組合…</button><button id="fpDel" class="ghost">刪除組合</button><button id="fpClear" class="ghost">全部清除</button></div>
    <div class="flist">${FILTERS[k].map((d) => {
      const [key, label, type, get, extra] = d, f = fs[key], on = !!f;
      let ctl = "";
      if (type === "multi") {
        const vals = uniq(state.all.flatMap((it) => get(it)));
        ctl = `<div class="fvals">${extra ? `<label><input type="checkbox" value="\u0000none" ${f && (f.vals || []).includes("\u0000none") ? "checked" : ""}> ${esc(extra)}</label>` : ""}
          ${vals.map((v) => `<label><input type="checkbox" value="${esc(v)}" ${f && (f.vals || []).includes(v) ? "checked" : ""}> ${esc(v)}</label>`).join("") || `<span class="hint">（沒有資料）</span>`}</div>`;
      } else if (type === "art") {
        ctl = `<div class="fvals">${extra.map((t) => `<label><input type="checkbox" value="${t}" ${f && (f.vals || []).includes(t) ? "checked" : ""}> ${ART_LABEL[t]}</label>`).join("")}</div>`;
      } else if (type === "range") {
        ctl = `<div class="row"><input type="number" class="fmin" placeholder="從" value="${esc(f ? f.min ?? "" : "")}"> ～ <input type="number" class="fmax" placeholder="到" value="${esc(f ? f.max ?? "" : "")}"></div>`;
      } else if (type === "text") ctl = `<input type="text" class="ftext" value="${esc(f ? f.text || "" : "")}">`;
      return `<div class="fitem ${on ? "on" : ""}" data-k="${key}"><div class="fh"><label><input type="checkbox" class="fon" ${on ? "checked" : ""}> ${esc(label)}</label>
        <select class="fmode"><option value="is" ${!f || f.mode !== "not" ? "selected" : ""}>是</option><option value="not" ${f && f.mode === "not" ? "selected" : ""}>不是</option></select></div>${ctl}</div>`;
    }).join("")}</div>`;
  const read = (el) => {
    const key = el.dataset.k, d = FILTERS[k].find((x) => x[0] === key);
    const f = { mode: $(".fmode", el).value };
    if (d[2] === "multi" || d[2] === "art") f.vals = $$(".fvals input:checked", el).map((x) => x.value);
    if (d[2] === "range") { f.min = $(".fmin", el).value; f.max = $(".fmax", el).value; }
    if (d[2] === "text") f.text = $(".ftext", el).value;
    return f;
  };
  const commit = () => {
    const nf = {};
    $$(".fitem", p).forEach((el) => { if ($(".fon", el).checked) nf[el.dataset.k] = read(el); });
    saveUi({ filters: nf }); refilter();
  };
  $$(".fitem", p).forEach((el) => {
    el.onchange = (e) => {
      if (!e.target.classList.contains("fon") && !e.target.classList.contains("fmode")) $(".fon", el).checked = true;
      el.classList.toggle("on", $(".fon", el).checked); commit();
    };
    $$("input[type=text], input[type=number]", el).forEach((i) => (i.oninput = () => { $(".fon", el).checked = true; clearTimeout(i.h); i.h = setTimeout(commit, 300); }));
  });
  $("#fpClose").onclick = () => (p.hidden = true);
  $("#fpClear").onclick = () => { saveUi({ filters: {} }); refilter(); };
  $("#fpSave").onclick = () => {
    const n = prompt("篩選組合名稱"); if (!n) return;
    saveUi({ presets: { ...(ui().presets || {}), [n]: activeFilters() } }); renderFilterPanel();
  };
  $("#fpDel").onclick = () => {
    const n = $("#fpPreset").value; if (!n) return;
    const pr = { ...(ui().presets || {}) }; delete pr[n]; saveUi({ presets: pr }); renderFilterPanel();
  };
  $("#fpPreset").onchange = (e) => { if (e.target.value) { saveUi({ filters: ui().presets[e.target.value] || {} }); refilter(); } };
}
$("#filterBtn").onclick = () => { const p = $("#filterPanel"); p.hidden = !p.hidden; if (!p.hidden) renderFilterPanel(); };

// ------------------------------------------------------------------ list columns (TMM table columns)
const artIcons = (it, types) => types.map((t) => `<span class="ai ${(it.art || []).includes(t) ? "y" : "n"}" title="${ART_LABEL[t]}${(it.art || []).includes(t) ? "" : "：缺少"}">${window.I18N && I18N.lang !== "zh-Hant" ? ART_ABBR[t] || t[0].toUpperCase() : ART_LABEL[t][0]}</span>`).join("");
const COLS = {
  movies: [
    ["original_title", "原文片名", (it) => esc(it.original_title || ""), "original_title"],
    ["year", "年份", (it) => esc(it.year || it.parsed_year || ""), "year", "num"],
    ["status", "狀態", (it) => badge(it, true), "status"],
    ["rating", "評分", (it) => (it.rating ? (+it.rating).toFixed(1) : ""), "rating", "num"],
    ["votes", "人數", (it) => it.votes || "", "votes", "num"],
    ["mpaa", "分級", (it) => esc(it.mpaa || ""), "mpaa"],
    ["genres", "類型", (it) => esc((it.genres || []).join("、")), null],
    ["collection", "電影集", (it) => esc(it.collection || ""), "collection"],
    ["edition", "版本", (it) => esc(it.edition || ""), null],
    ["runtime", "片長", (it) => (it.runtime ? it.runtime + " 分" : ""), "runtime", "num"],
    ["size", "大小", (it) => fmtSize(it.size), "size", "num"],
    ["res", "解析度", (it) => esc(mi(it).res || ""), "res"],
    ["vcodec", "視訊", (it) => esc(mi(it).vcodec || "") + (mi(it).hdr ? " HDR" : ""), null],
    ["acodec", "音訊", (it) => esc([mi(it).acodec, mi(it).ach ? mi(it).ach + "ch" : ""].filter(Boolean).join(" ")), null],
    ["subs", "字幕", (it) => esc([...(it.subs || []).map((s) => s || "外掛"), ...(mi(it).slangs || [])].join(" ")), null],
    ["art", "圖片", (it) => artIcons(it, MOVIE_ART), null],
    ["nfo", "NFO", (it) => (it.nfo ? "✓" : `<span class="warnc">✕</span>`), null],
    ["watched", "已看", (it) => (it.watched ? "✓" : ""), null],
    ["locked", "鎖定", (it) => (it.locked ? "🔒" : ""), null],
    ["ids", "編號", (it) => esc([it.tmdb_id && "tmdb " + it.tmdb_id, it.imdb_id].filter(Boolean).join(" · ")), null],
    ["premiered", "上映日", (it) => esc(it.premiered || ""), "premiered"],
    ["added", "加入時間", (it) => fmtDate(it.added), "added", "num"],
    ["path", "檔案", (it) => `<span class="mono path" title="${esc(it.path)}">${esc(it.path.split(/[\\/]/).slice(-2).join("/"))}</span>`, "path"],
  ],
  shows: [
    ["original_title", "原文劇名", (it) => esc(it.original_title || ""), "original_title"],
    ["year", "年份", (it) => esc(it.year || it.parsed_year || ""), "year", "num"],
    ["status", "狀態", (it) => badge(it, true), "status"],
    ["rating", "評分", (it) => (it.rating ? (+it.rating).toFixed(1) : ""), "rating", "num"],
    ["seasons", "季", (it) => (it.seasons || []).filter(([s]) => s > 0).length, "seasons", "num"],
    ["eps", "已刮/集數", (it) => `${it.ep_scraped}/${it.ep_count}`, "ep_count", "num"],
    ["missing", "缺集", (it) => (it.missing ? `<span class="warnc">${it.missing}</span>` : it.missing === 0 ? "0" : ""), "missing", "num"],
    ["uncat", "未分類", (it) => (it.ep_uncat ? `<span class="warnc">${it.ep_uncat}</span>` : ""), null, "num"],
    ["aired_status", "播出狀態", (it) => esc(it.aired_status || ""), "aired_status"],
    ["genres", "類型", (it) => esc((it.genres || []).join("、")), null],
    ["studios", "電視台", (it) => esc((it.studios || []).join("、")), null],
    ["art", "圖片", (it) => artIcons(it, SHOW_ART), null],
    ["nfo", "NFO", (it) => (it.nfo ? "✓" : `<span class="warnc">✕</span>`), null],
    ["watched", "已看", (it) => (it.ep_count && it.ep_watched >= it.ep_count ? "✓" : it.ep_watched ? `${it.ep_watched}` : ""), null],
    ["locked", "鎖定", (it) => (it.locked ? "🔒" : ""), null],
    ["added", "最新一集", (it) => fmtDate(it.added), "added", "num"],
    ["path", "資料夾", (it) => `<span class="mono path" title="${esc(it.dir)}">${esc(it.dir.split(/[\\/]/).slice(-2).join("/"))}</span>`, "path"],
  ],
};
const COLS_DEFAULT = { movies: ["year", "status", "rating", "size", "runtime", "res", "art", "added", "path"],
  shows: ["year", "status", "rating", "eps", "missing", "art", "added", "path"] };
const visibleCols = () => { const k = kindApi(), want = ui().cols || COLS_DEFAULT[k]; return COLS[k].filter((c) => want.includes(c[0])); };
$("#colBtn").onclick = (e) => {
  const k = kindApi(), want = new Set(ui().cols || COLS_DEFAULT[k]);
  openMenu(e.currentTarget, COLS[k].map((c) => [`${want.has(c[0]) ? "☑" : "☐"} ${c[1]}`, () => {
    want.has(c[0]) ? want.delete(c[0]) : want.add(c[0]);
    saveUi({ cols: COLS[k].map((x) => x[0]).filter((x) => want.has(x)) }); renderGrid(); $("#colBtn").click();
  }]).concat([["—"], ["恢復預設欄位", () => { saveUi({ cols: null }); renderGrid(); }]]));
};

// ------------------------------------------------------------------ menus
function openMenu(anchor, items) {
  const m = $("#menu");
  // a modal <dialog> sits in the browser's top layer: a menu living in <body> would open BEHIND it (and be inert),
  // so while a dialog is open the menu is moved inside that dialog
  const host = [...document.querySelectorAll("dialog[open]")].pop() || document.body;
  if (m.parentNode !== host) host.appendChild(m);
  m.innerHTML = items.map(([l, fn, dis], i) => (l === "—" ? `<hr>` : `<button data-i="${i}" ${dis ? "disabled" : ""}>${esc(l)}</button>`)).join("");
  const r = anchor.getBoundingClientRect();
  m.hidden = false;
  m.style.top = r.bottom + 4 + "px";
  m.style.left = Math.max(8, Math.min(r.left, innerWidth - m.offsetWidth - 8)) + "px";
  $$("button", m).forEach((b) => (b.onclick = (ev) => { ev.stopPropagation(); closeMenu(); items[+b.dataset.i][1](); }));
  setTimeout(() => document.addEventListener("click", closeMenu, { once: true }), 0);
}
function closeMenu() { $("#menu").hidden = true; }

// ------------------------------------------------------------------ grid
const badge = (it, inl) => { const st = it.ignored ? "ignored" : it.status; return `<span class="badge ${inl ? "inl" : ""} st-${st}">${STATUS[st] || st}</span>`; };
const posterImg = (it, cls = "") => it.poster
  ? `<img class="${cls}" src="${img(it.poster, 300, it.art_v || 1)}" loading="lazy" decoding="async" alt="" onload="this.classList.add('ok')" onerror="this.remove()">` : "";

function renderGrid() {
  const g = $("#grid"), k = kindApi();
  let view = ui().view;
  if (view === "sets") view = "large";  // old saved preference: sets now have their own tab
  sortItems();
  $("#empty").hidden = state.items.length > 0;
  $("#empty").textContent = state.settings && !state.settings[k === "shows" ? "tv_sources" : "movie_sources"].length
    ? "還沒有設定資料來源，請到「設定」新增或從 TMM 匯入。" : state.all.length ? "沒有符合篩選條件的項目。" : "沒有項目。按右上「更新資料來源」掃描。";
  g.className = `grid v-${view}` + (state.selecting ? " selecting" : "");
  if (view === "list") {
    const cols = visibleCols(), u = ui();
    const th = ([key, label, , sortKey, cls]) => `<th class="${cls || ""} ${sortKey ? "sortable" : ""} ${u.sort === sortKey ? "on" : ""}" ${sortKey ? `data-sort="${sortKey}"` : ""}>${label}${u.sort === sortKey ? (u.dir === "asc" ? " ↑" : " ↓") : ""}</th>`;
    g.innerHTML = `<table class="libtable"><thead><tr><th class="ckc"></th><th></th>${th(["title", k === "shows" ? "劇名" : "片名", null, "title"])}${cols.map(th).join("")}</tr></thead><tbody>` +
      state.items.map((it, i) => {
        const t = tOf(it) || "?";
        const multi = k === "shows" && (it.seasons || []).length > 1;
        const seasonRows = multi && state.openShows.has(it.id) ? it.seasons.map(([sn, n, d]) => `
          <tr class="srow-s"><td></td><td></td><td class="tt">└ ${seasonName(sn)}　<span class="badge inl st-${d < n ? "new" : "scraped"}">${d < n ? "未刮削" : "已刮削"}</span> ${d}/${n} 集</td>${cols.map(() => "<td></td>").join("")}</tr>`).join("") : "";
        return `<tr class="item ${state.sel.has(it.id) ? "sel" : ""} ${it.ignored ? "ign" : ""}" data-id="${it.id}" data-i="${i}">
          <td class="ckc"><span class="ck">${state.sel.has(it.id) ? "✓" : ""}</span>${multi
            ? `<span class="tw" data-tw="${it.id}" title="展開各季">${state.openShows.has(it.id) ? "▾" : "▸"}</span>` : ""}</td>
          <td class="pc">${posterImg(it)}</td>
          <td class="tt"><b>${esc(t)}</b>${it.locked ? " 🔒" : ""}${it.original_title && it.original_title !== t && !cols.some((c) => c[0] === "original_title") ? `<div class="sub">${esc(it.original_title)}</div>` : ""}</td>
          ${cols.map((c) => `<td class="${c[4] || ""}">${c[2](it)}</td>`).join("")}</tr>${seasonRows}`;
      }).join("") + `</tbody></table>`;
    $$(".tw", g).forEach((t) => (t.onclick = (e) => {
      e.stopPropagation();
      const id = +t.dataset.tw;
      state.openShows.has(id) ? state.openShows.delete(id) : state.openShows.add(id);
      renderGrid();
    }));
    $$("th.sortable", g).forEach((th) => (th.onclick = () => {
      const uu = ui();
      saveUi(uu.sort === th.dataset.sort ? { dir: uu.dir === "asc" ? "desc" : "asc" } : { sort: th.dataset.sort, dir: "asc" });
      syncViewControls(); renderGrid();
    }));
  } else {
    g.innerHTML = state.items.map((it, i) => {
      const t = tOf(it) || "?";
      const y = it.year || it.parsed_year || "";
      const ns = (it.seasons || []).filter(([sn]) => sn > 0).length;
      const extra = it.ep_count != null ? `${ns > 1 ? ` · ${ns} 季` : ""} · ${it.ep_scraped}/${it.ep_count} 集${it.missing ? ` · 缺 ${it.missing}` : ""}` : "";
      return `<div class="card item ${state.sel.has(it.id) ? "sel" : ""} ${it.ignored ? "ign" : ""}" data-id="${it.id}" data-i="${i}">
        <span class="ck" title="選取">${state.sel.has(it.id) ? "✓" : ""}</span>${badge(it)}${it.locked ? `<span class="lk" title="已鎖定">🔒</span>` : ""}${it.watched ? `<span class="wt" title="已看過">✓</span>` : ""}
        <div class="poster"><span class="ph">${esc(t)}</span>${posterImg(it)}</div>
        <div class="meta"><div class="t" title="${esc(t)}">${esc(t)}</div><div class="y">${esc(y)}${extra}</div></div></div>`;
    }).join("");
  }
  $$(".item", g).forEach((c) => (c.onclick = (e) => {
    const onCk = e.target.classList.contains("ck") || e.target.classList.contains("ckc");
    if (state.selecting || onCk || e.ctrlKey || e.metaKey || e.shiftKey) {
      e.preventDefault();
      if (!state.selecting) setSelecting(true);
      toggleSel(+c.dataset.i, e.shiftKey);
    } else openDetail(+c.dataset.id);
  }));
  updateSelBar();
}

// ------------------------------------------------------------------ movie sets (TMM 「電影系列」 tab)
// A set is linked to its movies through the NFO <set><name> (+ TMDB collection id) — exactly what Emby/Kodi read.
const setsUi = { all: [], q: "", f: "", open: new Set(), sel: new Set(), cur: null, miss: {} };
const yn = (b) => `<span class="sflag ${b ? "ok" : "bad"}">${b ? "✓" : "✗"}</span>`;

async function renderSetsView() {
  const box = $("#view-sets");
  if (!box.dataset.init) {
    box.dataset.init = "1";
    box.innerHTML = `<div class="toolbar">
        <input id="setQ" type="search" placeholder="搜尋電影系列或成員電影…">
        <select id="setF"><option value="">全部</option><option value="noart">缺少圖片</option><option value="nonfo">沒有 NFO</option>
          <option value="mismatch">名稱與電影不一致</option><option value="single">只有一部</option><option value="notmdb">沒有 TMDB 編號</option></select>
        <div class="spacer"></div>
        <button id="setNew" title="建立一個新的電影系列，再挑電影加進去">新增電影系列</button>
        <button id="setSearch" class="primary" title="用 TMDB 重新比對所選系列：一個一個挑對的那筆（沒勾選就處理目前這個）">搜尋並擷取</button>
        <button id="setEdit" title="改名稱、簡介、TMDB 編號，增減成員電影">編輯</button>
        <button id="setMore" class="ghost">⋯</button>
      </div>
      <div class="setsplit"><div class="settable"><div class="shead"><span></span><span></span><span>名稱</span><span class="c">部數</span><span class="c">NFO</span><span class="c">圖片</span></div>
        <div id="setList"></div><p id="setCount" class="hint"></p></div><aside id="setSide" class="setside"></aside></div>`;
    $("#setQ").oninput = (e) => { setsUi.q = e.target.value; drawSets(); };
    $("#setF").onchange = (e) => { setsUi.f = e.target.value; drawSets(); };
    $("#setNew").onclick = () => openSetEdit(null);
    $("#setEdit").onclick = () => { const s = curSet(); if (s) openSetEdit(s); else toast("先點選一個電影系列", true); };
    $("#setSearch").onclick = () => {
      const list = setsUi.sel.size ? setsUi.all.filter((s) => setsUi.sel.has(s.id)) : curSet() ? [curSet()] : [];
      if (!list.length) return toast("先點選或勾選要比對的電影系列", true);
      openSetScrape(list, 0);
    };
    $("#setMore").onclick = (e) => openMenu(e.currentTarget, [
      ["指派電影集（所有還沒歸屬的電影，問 TMDB）", async () => {
        if (!confirmBox("對所有「已有 TMDB 編號、但還沒有電影系列」的電影，向 TMDB 查它屬於哪個系列並加進去？\n（已存在的系列會沿用你改過的名稱）")) return;
        try { await api("/api/collections/assign", { method: "POST", body: {} }); toast("已開始指派電影集"); pollTasks(); } catch (er) { toast(er.message, true); }
      }],
      ["寫入 NFO／圖片（所選系列，沒勾選＝全部）", async () => {
        const ids = setsUi.sel.size ? setsUi.all.filter((s) => setsUi.sel.has(s.id) && s.tmdb_id).map((s) => s.tmdb_id) : null;
        try { await api("/api/collections/write", { method: "POST", body: { ids } }); toast("已開始寫入電影集檔案"); pollTasks(); } catch (er) { toast(er.message, true); }
      }],
      ["把系列名稱同步到成員電影的 NFO", async () => {
        try { const r = await api("/api/collections/fix-names", { method: "POST" }); toast(`已改寫 ${r.fixed} 部電影的 NFO`); loadSets(); } catch (er) { toast(er.message, true); }
      }],
      ["—"],
      ["刪除所選電影系列", async () => {
        const list = setsUi.sel.size ? setsUi.all.filter((s) => setsUi.sel.has(s.id)) : curSet() ? [curSet()] : [];
        if (!list.length) return toast("先點選或勾選要刪除的電影系列", true);
        if (!confirmBox(`刪除 ${list.length} 個電影系列？\n成員電影不會被刪，只是從系列移出（NFO 的 <set> 會移除，系列的圖片檔也會刪）。`)) return;
        try { for (const s of list) await api(`/api/collections/${s.id}`, { method: "DELETE" }); setsUi.sel.clear(); setsUi.cur = null; toast("已刪除"); loadSets(); } catch (er) { toast(er.message, true); }
      }],
    ]);
  }
  await loadSets();
}
const curSet = () => setsUi.all.find((s) => s.id === setsUi.cur);
async function loadSets() {
  $("#setList").innerHTML = `<p class="empty">讀取電影系列…</p>`;
  try { setsUi.all = await api("/api/collections"); } catch (e) { return toast(e.message, true); }
  const ids = new Set(setsUi.all.map((s) => s.id));
  setsUi.sel = new Set([...setsUi.sel].filter((i) => ids.has(i)));
  if (!ids.has(setsUi.cur)) setsUi.cur = null;
  drawSets();
}
function setsFiltered() {
  const q = setsUi.q.trim().toLowerCase();
  return setsUi.all.filter((s) => {
    if (q && !s.name.toLowerCase().includes(q) && !s.movies.some((m) => (m.title || "").toLowerCase().includes(q))) return false;
    switch (setsUi.f) {
      case "noart": return !s.art;
      case "nonfo": return !s.nfo;
      case "mismatch": return s.mismatch > 0;
      case "single": return s.movies.length === 1;
      case "notmdb": return !s.tmdb_id;
      default: return true;
    }
  });
}
function drawSets() {
  const list = setsFiltered(), box = $("#setList");
  box.innerHTML = list.length ? list.map((s) => {
    const open = setsUi.open.has(s.id);
    return `<div class="setrow ${s.id === setsUi.cur ? "cur" : ""}" data-id="${s.id}">
      <span class="tw">${open ? "▼" : "▶"}</span><input type="checkbox" class="sck" ${setsUi.sel.has(s.id) ? "checked" : ""}>
      <span class="sname" title="${esc(s.name)}">${esc(s.name)}${s.mismatch ? ` <em class="warn" title="${s.mismatch} 部電影的 NFO 寫的系列名稱跟這裡不同（選單「把系列名稱同步到成員電影的 NFO」可修正）">不一致 ${s.mismatch}</em>` : ""}</span>
      <span class="c">${s.movies.length}</span><span class="c">${yn(s.nfo)}</span><span class="c">${yn(s.art)}</span></div>
      ${open ? s.movies.map((m) => `<div class="mrow" data-mid="${m.id}"><span class="t">${esc(m.title || "")}</span><span class="y">${m.year || ""}</span></div>`).join("") : ""}`;
  }).join("") : `<p class="empty">${setsUi.all.length ? "沒有符合的電影系列。" : "還沒有電影系列。刮削電影時 TMDB 會帶入「系列」，或用右上「新增電影系列」／「⋯ → 指派電影集」。"}</p>`;
  $("#setCount").textContent = `電影系列：${list.length} / ${setsUi.all.length}　電影：${list.reduce((n, s) => n + s.movies.length, 0)}　已勾選：${setsUi.sel.size}`;
  $$(".setrow", box).forEach((r) => {
    const id = +r.dataset.id;
    r.onclick = (e) => {
      if (e.target.classList.contains("sck")) { e.target.checked ? setsUi.sel.add(id) : setsUi.sel.delete(id); $("#setCount").textContent = $("#setCount").textContent.replace(/已勾選：\d+/, `已勾選：${setsUi.sel.size}`); return; }
      if (e.target.classList.contains("tw")) { setsUi.open.has(id) ? setsUi.open.delete(id) : setsUi.open.add(id); }
      setsUi.cur = id; drawSets();
    };
    r.ondblclick = () => openSetEdit(setsUi.all.find((s) => s.id === id));
  });
  $$(".mrow", box).forEach((r) => (r.onclick = () => openDetail(+r.dataset.mid, "movies")));
  drawSetSide();
}
async function drawSetSide() {
  const side = $("#setSide"), s = curSet();
  if (!s) { side.innerHTML = `<p class="hint">點選左邊的電影系列看詳細資料；雙擊或按「編輯」修改。</p>`; return; }
  const p = s.movies.find((m) => m.poster);
  const years = s.movies.map((m) => m.year).filter(Boolean);
  side.innerHTML = `<div class="sposter">${p ? posterImg(p) : `<span class="ph">${esc(s.name)}</span>`}</div>
    <h3>${esc(s.name)}</h3>
    <p class="hint">${s.movies.length} 部${years.length ? `　${Math.min(...years)}–${Math.max(...years)}` : ""}　${s.tmdb_id ? `TMDB 系列 ${s.tmdb_id}` : "沒有 TMDB 編號"}</p>
    ${s.plot ? `<p class="plot">${esc(s.plot)}</p>` : `<p class="hint">（沒有簡介）</p>`}
    <div id="setMiss"></div>`;
  if (!s.tmdb_id) return;
  const id = s.id;
  if (!(id in setsUi.miss)) { try { setsUi.miss[id] = (await api(`/api/collections/${id}`)).parts; } catch { setsUi.miss[id] = []; } }
  if (setsUi.cur !== id || !$("#setMiss")) return;
  const missing = setsUi.miss[id].filter((x) => !x.library_id);
  $("#setMiss").innerHTML = missing.length ? `<h4>TMDB 上有、你還沒有的（${missing.length}）</h4>` +
    missing.map((m) => `<div class="mrow dummy"><span class="t">${esc(m.title)}</span><span class="y">${esc((m.date || "").slice(0, 4))}</span></div>`).join("")
    : `<p class="hint">TMDB 系列裡的電影你都有了。</p>`;
}

// ---- edit / new (TMM movie set editor): name, plot, TMDB id, members
function openSetEdit(s) {
  const dlg = $("#miscDlg"), isNew = !s;
  const cur = s ? s.movies.map((m) => ({ ...m })) : [];
  const rm = new Set(), add = new Map();
  $("#miscBody").innerHTML = `<form class="pad editform"><div class="row"><h3 style="margin:0">${isNew ? "新增電影系列" : "編輯電影系列：" + esc(s.name)}</h3><div class="spacer"></div>
      <button type="button" class="ghost" onclick="this.closest('dialog').close()">✕</button></div>
    <div class="egrid"><label>名稱</label><input name="title" value="${esc(s?.name || "")}" required>
      <label>排序用名稱</label><input name="sorttitle" value="${esc(s?.sorttitle || "")}" placeholder="（留空＝同名稱）">
      <label>TMDB 系列編號</label><input name="tmdb_id" value="${esc(s?.tmdb_id || "")}" inputmode="numeric" placeholder="用「搜尋並擷取」可自動帶入">
      <label>簡介</label><textarea name="plot" rows="4">${esc(s?.plot || "")}</textarea></div>
    <p class="hint" id="setWarn"></p>
    <h4>成員電影（<span id="setN">0</span>）</h4>
    <div id="setMem" class="memlist"></div>
    <div class="row"><input id="setAddQ" type="search" placeholder="搜尋要加進這個系列的電影…" style="flex:1"></div>
    <div id="setAddRes" class="memlist"></div>
    <div class="actions dfoot"><button class="primary" type="submit">儲存</button></div></form>`;
  const f = $("#miscBody form");
  const members = () => [...cur.filter((m) => !rm.has(m.id)), ...add.values()];
  const draw = () => {
    $("#setN").textContent = members().length;
    $("#setMem").innerHTML = members().map((m) => `<label class="mem"><span>${esc(m.title || "")} <span class="y">${m.year || ""}</span></span>
      <button type="button" class="ghost" data-id="${m.id}">移出</button></label>`).join("") || `<p class="hint">還沒有電影。</p>`;
    $$("#setMem button", f).forEach((b) => (b.onclick = () => { const id = +b.dataset.id; add.has(id) ? add.delete(id) : rm.add(id); draw(); warn(); }));
  };
  const warn = () => {
    if (isNew) return;
    const renamed = f.elements.title.value.trim() !== s.name, plot = f.elements.plot.value !== (s.plot || "");
    $("#setWarn").textContent = renamed || plot ? `儲存後會改寫 ${members().length} 部成員電影 NFO 裡的 <set>（名稱／簡介）。Emby／Kodi 重新掃描後，收藏名稱會跟著變成「${f.elements.title.value.trim()}」；原本名稱的收藏會消失。` : "";
  };
  f.elements.title.oninput = warn; f.elements.plot.oninput = warn;
  let h;
  $("#setAddQ").oninput = (e) => {
    clearTimeout(h);
    h = setTimeout(async () => {
      const q = e.target.value.trim();
      if (!q) { $("#setAddRes").innerHTML = ""; return; }
      let r; try { r = await api(`/api/movies?${new URLSearchParams({ q })}`); } catch { return; }
      const have = new Set(members().map((m) => m.id));
      $("#setAddRes").innerHTML = r.items.filter((m) => !have.has(m.id)).slice(0, 12).map((m) => `<label class="mem"><span>${esc(m.title || m.parsed_title)} <span class="y">${m.year || ""}</span>${m.collection ? ` <em class="warn">目前在「${esc(m.collection)}」</em>` : ""}</span>
        <button type="button" class="ghost" data-id="${m.id}">加入</button></label>`).join("") || `<p class="hint">找不到。</p>`;
      $$("#setAddRes button", f).forEach((b, i) => (b.onclick = () => {
        const m = r.items.filter((x) => !have.has(x.id)).slice(0, 12)[i];
        if (rm.has(m.id)) rm.delete(m.id); else add.set(m.id, { id: m.id, title: m.title || m.parsed_title, year: m.year });
        draw(); warn(); $("#setAddQ").oninput({ target: $("#setAddQ") });
      }));
    }, 250);
  };
  f.onsubmit = async (e) => {
    e.preventDefault();
    const body = { title: f.elements.title.value.trim(), sorttitle: f.elements.sorttitle.value.trim(), plot: f.elements.plot.value, tmdb_id: f.elements.tmdb_id.value.trim() };
    try {
      let id = s?.id;
      if (isNew) {
        id = (await api("/api/collections", { method: "POST", body: { title: body.title, plot: body.plot, tmdb_id: +body.tmdb_id || null, movie_ids: [...add.keys()] } })).id;
      } else {
        const r = await api(`/api/collections/${id}`, { method: "PUT", body });
        if (rm.size || add.size) await api(`/api/collections/${r.id}/members`, { method: "POST", body: { add: [...add.keys()], remove: [...rm] } });
        if (r.merged) toast(`已和既有的「${r.merged}」合併`);
      }
      setsUi.cur = id; setsUi.miss = {};
      dlg.close(); toast("已儲存"); loadSets();
    } catch (er) { toast(er.message, true); }
  };
  draw(); dlg.showModal();
}

// ---- search & scrape (TMM 「搜尋並擷取」): one set after the other, you pick the right TMDB collection
function openSetScrape(list, idx) {
  const dlg = $("#miscDlg"), s = list[idx];
  if (!s) { dlg.close(); loadSets(); return toast("電影系列比對完成"); }
  $("#miscBody").innerHTML = `<div class="pad"><div class="row"><h3 style="margin:0">搜尋並擷取（${idx + 1} / ${list.length}）：${esc(s.name)}</h3><div class="spacer"></div>
      <button type="button" class="ghost" id="ssEnd">結束</button></div>
    <p class="hint">現在 ${s.movies.length} 部：${esc(s.movies.map((m) => m.title).filter(Boolean).slice(0, 6).join("、"))}${s.movies.length > 6 ? "…" : ""}。選一筆 TMDB 系列，就會把名稱、簡介、編號套上去，並寫進成員電影的 NFO。</p>
    <div class="row"><input id="ssQ" type="search" value="${esc(s.name)}" style="flex:1"><button id="ssGo" class="primary">搜尋</button><button id="ssSkip" class="ghost">略過這個</button></div>
    <div id="ssRes" class="ssres"><p class="hint">搜尋中…</p></div></div>`;
  const run = async () => {
    const q = $("#ssQ").value.trim(); if (!q) return;
    $("#ssRes").innerHTML = `<p class="hint">搜尋中…</p>`;
    let r; try { r = await api(`/api/collections/search?${new URLSearchParams({ q })}`); } catch (e) { $("#ssRes").innerHTML = `<p class="hint">${esc(e.message)}</p>`; return; }
    $("#ssRes").innerHTML = r.length ? r.map((c) => `<div class="ssitem ${c.id === s.tmdb_id ? "same" : ""}"><div class="sposter sm">${c.poster ? `<img class="ok" src="${c.poster}">` : ""}</div>
        <div class="body"><b>${esc(c.name)}</b> <span class="hint">TMDB ${c.id}${c.id === s.tmdb_id ? "（目前這個）" : ""}</span><div class="hint">${esc((c.overview || "").slice(0, 140))}</div></div>
        <button class="primary" data-id="${c.id}">選這個</button></div>`).join("") : `<p class="hint">TMDB 找不到。換個關鍵字，或輸入 TMDB 系列編號。</p>`;
    $$("#ssRes button").forEach((b) => (b.onclick = async () => {
      b.disabled = true;
      try {
        const r2 = await api(`/api/collections/${s.id}/scrape`, { method: "POST", body: { tmdb_id: +b.dataset.id } });
        toast(`已套用：${r2.name}（${r2.movies} 部電影的 NFO 已更新）`); pollTasks();
        const idn = r2.id; setsUi.cur = idn; setsUi.miss = {};
        openSetScrape(list, idx + 1);
      } catch (e) { toast(e.message, true); b.disabled = false; }
    }));
  };
  $("#ssGo").onclick = run; $("#ssQ").onkeydown = (e) => { if (e.key === "Enter") run(); };
  $("#ssSkip").onclick = () => openSetScrape(list, idx + 1);
  $("#ssEnd").onclick = () => { dlg.close(); loadSets(); };
  if (!dlg.open) dlg.showModal();
  run();
}

// ------------------------------------------------------------------ multi-select
function setSelecting(on) {
  state.selecting = on;
  if (!on) { state.sel.clear(); state.lastIdx = -1; }
  $("#grid").classList.toggle("selecting", on);
  $("#selMode").classList.toggle("on", on);
  if (!on) $$("#grid .item.sel").forEach((c) => { c.classList.remove("sel"); $(".ck", c).textContent = ""; });
  updateSelBar();
}
function toggleSel(i, range) {
  const ids = range && state.lastIdx >= 0
    ? state.items.slice(Math.min(i, state.lastIdx), Math.max(i, state.lastIdx) + 1).map((it) => it.id)
    : [state.items[i].id];
  const on = range && state.lastIdx >= 0 ? true : !state.sel.has(ids[0]);
  ids.forEach((id) => (on ? state.sel.add(id) : state.sel.delete(id)));
  state.lastIdx = i;
  $$("#grid .item").forEach((c) => { const s = state.sel.has(+c.dataset.id); c.classList.toggle("sel", s); $(".ck", c).textContent = s ? "✓" : ""; });
  updateSelBar();
}
function updateSelBar() {
  $("#selBar").hidden = !state.selecting;
  if (!state.selecting) return;
  const n = state.sel.size;
  $("#selCount").textContent = `已選 ${n}`;
  ["#selSeq", "#selAuto", "#selActs"].forEach((s) => ($(s).disabled = !n));
}
const selectedItems = () => state.items.filter((it) => state.sel.has(it.id)); // keeps on-screen order
const selIds = () => selectedItems().map((it) => it.id);
$("#selMode").onclick = () => setSelecting(!state.selecting);
$("#selExit").onclick = () => setSelecting(false);
$("#selAll").onclick = () => { state.items.forEach((it) => state.sel.add(it.id)); renderGrid(); };
$("#selNone").onclick = () => { state.sel.clear(); state.lastIdx = -1; renderGrid(); };
async function setIgnored(ids, ignored) {
  try {
    await api(`/api/${kindApi()}/ignore`, { method: "POST", body: { ids, ignored } });
    toast(ignored ? `已忽略 ${ids.length} 項（不會再出現在未刮削，也不會被批次刮削）` : `已取消忽略 ${ids.length} 項`);
  } catch (e) { toast(e.message, true); }
  state.sel.clear(); loadLibrary();
}
async function flags(ids, body, label, kind = kindApi()) {
  try { const r = await api(`/api/${kind}/flags`, { method: "POST", body: { ids, ...body } }); toast(`${label}：${r.count} 項`); }
  catch (e) { toast(e.message, true); }
  loadLibrary();
}
async function startBatch(body, label) {
  try { await api(`/api/${kindApi()}/scrape-batch`, { method: "POST", body }); toast(label); setSelecting(false); pollTasks(); }
  catch (e) { toast(e.message, true); }
}
$("#selAuto").onclick = async () => {
  const ids = selIds(), opts = await askOptions(kindApi(), "自動刮削所選的 " + ids.length + " 項");
  if (opts) startBatch({ ids, opts }, `已開始自動刮削 ${ids.length} 項（低分或同分的會標成待確認）`);
};
$("#selSeq").onclick = () => runSequence(selIds());
$("#selActs").onclick = (e) => {
  const k = kindApi(), ids = selIds(), its = selectedItems();
  const shows = k === "shows";
  openMenu(e.currentTarget, [
    ["用目前 TMDB 編號重刮（不搜尋）…", async () => {
      const opts = await askOptions(k, `用已知的 TMDB 編號重刮 ${ids.length} 項（沒有編號的會跳過）`);
      if (opts) startBatch({ ids, opts, by_id: true }, "已開始重刮");
    }],
    ["下載缺少的圖片", async () => { try { await api(`/api/${k}/download-missing-art`, { method: "POST", body: { ids } }); toast("已開始下載缺少的圖片"); pollTasks(); } catch (er) { toast(er.message, true); } }],
    ...(shows ? [["取得缺集資料（TMDB 完整集數清單）", async () => { await api("/api/shows/refresh-episode-lists", { method: "POST", body: { ids } }); toast("已開始取得缺集資料"); pollTasks(); }]] : []),
    ["—"],
    ["重新讀取硬碟（更新所選項目）", async () => { await api(`/api/${k}/rescan-batch`, { method: "POST", body: { ids } }); toast("已開始重新讀取"); pollTasks(); }],
    ["讀取媒體資訊（解析度、編碼、音軌、字幕）", async () => { try { await api("/api/mediainfo", { method: "POST", body: { kind: k, ids, force: true } }); toast("已開始讀取媒體資訊"); pollTasks(); } catch (er) { toast(er.message, true); } }],
    ["改名預覽…", () => openRenameBatch(k, ids)],
    ["批次編輯…", () => openBulkEdit(k, ids)],
    ["—"],
    ["標成已看", () => flags(ids, { watched: true }, "已標成已看")],
    ["標成未看", () => flags(ids, { watched: false }, "已標成未看")],
    ["鎖定（不刮削、不改名、不清除）", () => flags(ids, { locked: true }, "已鎖定")],
    ["解除鎖定", () => flags(ids, { locked: false }, "已解除鎖定")],
    [its.every((it) => it.ignored) ? "取消忽略" : "忽略（不刮）", () => setIgnored(ids, !its.every((it) => it.ignored))],
    ["—"],
    ["匯出 CSV", () => (location.href = `/api/${k}/export.csv?ids=${ids.join(",")}`)],
    ["從資料庫移除（檔案保留）", async () => {
      if (!confirmBox(`從媒體庫移除 ${ids.length} 項？檔案不會動，下次更新資料來源時會再出現。`)) return;
      await api(`/api/${k}/remove`, { method: "POST", body: { ids } }); toast("已移除"); setSelecting(false); loadLibrary();
    }],
    ["刪除（只刪資料與附屬檔，影片保留）…", () => deleteItems(k, ids)],
  ]);
};
async function deleteItems(k, ids, episodeIds) {
  const what = episodeIds ? `${episodeIds.length} 個集數` : `${ids.length} 項`;
  if (!confirmBox(`刪除 ${what}？\n\n只刪資料庫紀錄與附屬檔（NFO/圖片/字幕搬到資料來源底下的 .deletedByTMM）；影片本體絕對不動，仍留在原地。`)) return false;
  try {
    const r = await api(`/api/${k}/delete`, { method: "POST", body: { ids: ids || [], episode_ids: episodeIds || [] } });
    toast(`已刪除（影片保留），附屬檔已搬到 .deletedByTMM：${r.moved.length} 個`);
  } catch (e) { toast(e.message, true); return false; }
  setSelecting(false); loadLibrary(); return true;
}

// Sequential search & scrape (TMM "search & scrape selected"): one chooser per item, in order, with Back.
async function runSequence(ids, kind) {
  const k = kind || kindApi(), done = { scraped: 0, skipped: 0, ignored: 0 };
  let opts = null;
  for (let i = 0; i < ids.length; i++) {
    let it;
    try { it = await api(`/api/${k}/${ids[i]}`); } catch { continue; }
    const r = await openChooser(k, it, { i: i + 1, n: ids.length, opts, setOpts: (o) => (opts = o) });
    if (r === "stop") break;
    if (r === "back") { i = Math.max(-1, i - 2); continue; }
    done[r] = (done[r] || 0) + 1;
  }
  if ($("#chooser").open) $("#chooser").close();
  toast(`逐一刮削結束：刮削 ${done.scraped}、跳過 ${done.skipped}、忽略 ${done.ignored}`);
  setSelecting(false); loadLibrary();
}
let qTimer;
$("#q").oninput = (e) => { clearTimeout(qTimer); qTimer = setTimeout(() => { state.q = e.target.value; loadLibrary(); }, 250); };
$("#source").onchange = (e) => { state.source = e.target.value; saveUi({ source: state.source }); loadLibrary(); };

// ------------------------------------------------------------------ scrape options (TMM 「刮削以下項目」)
async function scrapeCatalog() {
  if (!state.opts) state.opts = await api("/api/scrape-options");
  return state.opts;
}
function optsHtml(cat, k, cur) {
  const fk = k === "shows" ? "shows" : "movies";
  const def = cat.defaults[fk];
  const v = cur || { language: cat.defaults.language, overwrite: true, fields: def.fields, art: def.art, episode_fields: def.episode_fields };
  const grp = (name, list, chosen, title) => `<fieldset class="ck-grp" data-g="${name}"><legend>${title}
      <a href="#" data-all="1">全選</a> <a href="#" data-all="0">全不選</a></legend>
      ${list.map(([key, l]) => `<label><input type="checkbox" value="${key}" ${chosen.includes(key) ? "checked" : ""}> ${esc(l)}</label>`).join("")}</fieldset>`;
  return `<div class="optbox">
    <div class="row"><label>語言 <select class="o-lang">${LANGS.map(([c, l]) => `<option value="${c}" ${c === v.language ? "selected" : ""}>${l}</option>`).join("")}</select></label>
      <label title="關掉 = TMM「不覆蓋已有資料」：已經有內容的欄位和已存在的圖片都保留，只補空的"><input type="checkbox" class="o-ow" ${v.overwrite ? "checked" : ""}> 覆蓋已有的資料和圖片</label></div>
    ${grp("fields", cat.fields[fk], v.fields, k === "shows" ? "劇集資料" : "資料")}
    ${k === "shows" ? grp("episode_fields", cat.fields.episodes, v.episode_fields || [], "單集資料") : ""}
    ${grp("art", cat.art[fk], v.art, "圖片")}
    ${cat.fanart_key_set ? "" : `<p class="hint">橫幅、透明圖、光碟圖、角色圖只有 fanart.tv 有：到設定頁填 fanart.tv 金鑰才抓得到。</p>`}
    <p class="hint">沒勾的欄位會保留 NFO 裡原本的內容。</p></div>`;
}
function wireOpts(root) {
  $$("a[data-all]", root).forEach((a) => (a.onclick = (e) => { e.preventDefault(); $$("input", a.closest("fieldset")).forEach((x) => (x.checked = a.dataset.all === "1")); }));
}
function readOpts(root) {
  const g = (n) => (root.querySelector(`fieldset[data-g="${n}"]`) ? $$(`fieldset[data-g="${n}"] input:checked`, root).map((x) => x.value) : undefined);
  return { language: $(".o-lang", root).value, overwrite: $(".o-ow", root).checked, fields: g("fields"), art: g("art"), episode_fields: g("episode_fields") };
}
async function askOptions(k, title) {
  const cat = await scrapeCatalog(), dlg = $("#optsDlg");
  $("#optsBody").innerHTML = `<div class="pad"><h3 style="margin-top:0">${esc(title)}</h3>${optsHtml(cat, k, null)}
    <div class="actions dfoot"><button class="primary" id="oGo">開始</button><button id="oCancel">取消</button></div></div>`;
  wireOpts($("#optsBody"));
  return new Promise((res) => {
    dlg.onclose = () => res(null);
    $("#oGo").onclick = () => { const o = readOpts($("#optsBody")); dlg.onclose = null; dlg.close(); res(o); };
    $("#oCancel").onclick = () => dlg.close();
    dlg.showModal();
  });
}

// ------------------------------------------------------------------ detail
async function openDetail(id, kind) {
  const k = kind || kindApi();
  let it;
  try { it = await api(`/api/${k}/${id}`); } catch (e) { return toast(e.message, true); }
  const dlg = $("#detail");
  const t = it.title || it.parsed_title;
  const tab = openDetail.tab && openDetail.id === id ? openDetail.tab : (k === "shows" ? "eps" : "info");
  openDetail.id = id;
  const tabs = k === "shows" ? [["eps", `集數 (${it.episodes.length})`], ["info", "資訊"], ["cast", "演員"], ["art", "圖片"]]
    : [["info", "資訊"], ["cast", "演員"], ["art", "圖片"], ["media", "媒體資訊"]];
  $("#detailBody").innerHTML = `
    <div class="dclosebar"><button class="dclose" onclick="this.closest('dialog').close()">✕</button></div>
    <div class="dhead" ${it.fanart ? `style="background-image:url('${img(it.fanart, 1280, (it.art_mt || {}).fanart)}')"` : ""}></div>
    <div class="dmain">
      <img class="p" src="${it.poster ? img(it.poster, 400, (it.art_mt || {}).poster || it.art_v) : ""}" alt="">
      <div class="dinfo">
        <h2>${esc(t)} ${it.year ? `<small>(${it.year})</small>` : ""} ${it.locked ? "🔒" : ""}</h2>
        <div class="sub">${esc(it.original_title || "")} ${it.edition ? "· " + esc(it.edition) : ""}
          ${it.rating ? "· ★ " + (+it.rating).toFixed(1) : ""} ${it.runtime ? "· " + it.runtime + " 分" : ""} ${it.mpaa ? "· " + esc(it.mpaa) : ""}
          ${it.tmdb_id ? `· <a href="https://www.themoviedb.org/${k === "shows" ? "tv" : "movie"}/${it.tmdb_id}" target="_blank" rel="noopener">TMDB ${it.tmdb_id}</a>` : ""}
          ${it.imdb_id ? `· <a href="https://www.imdb.com/title/${esc(it.imdb_id)}" target="_blank" rel="noopener">${esc(it.imdb_id)}</a>` : ""}
          ${it.special ? (() => { const [tv, s] = it.special.split("/"); const ep = +s.split("E")[1];
            return `· 電視劇特別篇 <a href="https://www.themoviedb.org/tv/${tv}/season/0/episode/${ep}" target="_blank" rel="noopener">TMDB ${tv} ${esc(s)}</a>`; })() : ""}</div>
        <span class="badge st-${it.status}" style="position:static">${STATUS[it.status]}</span>
        ${it.ignored ? `<span class="badge st-ignored" style="position:static">已忽略</span>` : ""}
        ${it.watched ? `<span class="badge st-scraped" style="position:static">已看過</span>` : ""}
        ${it.message ? `<div class="msgline">${esc(it.message)}</div>` : ""}
        <div class="path">${esc(k === "shows" ? it.dir : it.path)}</div>
        <div class="path" title="${esc((it.search_explain || []).join("\n"))}">搜尋用：${esc(it.search_title || "")} ${it.parsed_year ? "· 年份 " + it.parsed_year : ""}</div>
        <div class="actions">
          ${k === "shows" && it.tmdb_id
            ? `<button id="dSearch" title="換成另一部劇：重新搜尋，整部劇（劇集資料＋全部集數）都會重寫">重新對應整部劇…</button>
               <button id="dRescrape" title="同一部劇，整部重抓：劇集資料、圖片、全部集數都重寫（可選要抓哪些欄位）">整部重刮…</button>`
            : `<button class="primary" id="dSearch" title="上 TMDB 搜尋，你挑對的那一筆，再寫入 NFO 和圖片">搜尋並刮削</button>
               ${it.tmdb_id ? `<button id="dRescrape" title="不搜尋，直接用已知的 TMDB 編號重新抓（可選要抓哪些欄位）">用目前 TMDB ID 重刮…</button>` : ""}`}
          <button id="dEdit" title="手動修改各欄位（同 TMM 編輯視窗），寫回 NFO">編輯…</button>
          <button id="dRename" title="依設定頁的改名規則改檔名／資料夾名，會先給你預覽">改名…</button>
          <button id="dMore" class="ghost">更多 ▾</button>
        </div>
      </div>
    </div>
    <div class="dtabs">${tabs.map(([key, l]) => `<button data-t="${key}" class="${key === tab ? "on" : ""}">${l}</button>`).join("")}</div>
    <div id="dtab"></div>`;
  const showTab = (key) => {
    openDetail.tab = key;
    $$("#detailBody .dtabs button").forEach((b) => b.classList.toggle("on", b.dataset.t === key));
    const box = $("#dtab");
    if (key === "info") box.innerHTML = infoTab(it, k);
    if (key === "cast") box.innerHTML = castTab(it);
    if (key === "media") box.innerHTML = mediaTab(it);
    if (key === "art") artTab(box, it, k);
    if (key === "eps") episodesTab(box, it);
  };
  $$("#detailBody .dtabs button").forEach((b) => (b.onclick = () => showTab(b.dataset.t)));
  showTab(tab);
  $("#dSearch").onclick = () => openChooser(k, it);
  if ($("#dRescrape")) $("#dRescrape").onclick = async () => {
    const opts = await askOptions(k, k === "shows" ? `整部重刮：${t}（劇集資料、圖片、全部 ${it.episodes.length} 集）` : `用 TMDB ${it.tmdb_id} 重刮：${t}`);
    if (opts) doScrape(k, it.id, it.tmdb_id, opts);
  };
  $("#dEdit").onclick = () => openEdit(k, it);
  $("#dRename").onclick = () => openRenameBatch(k, [it.id]);
  $("#dMore").onclick = (e) => openMenu(e.currentTarget, [
    ["重新讀取硬碟（不連網）", async () => { await api(`/api/${k}/${it.id}/rescan`, { method: "POST" }); toast("已重新讀取硬碟上的檔案與 NFO"); openDetail(it.id, k); loadLibrary(); }],
    ["讀取媒體資訊", async () => { try { await api("/api/mediainfo", { method: "POST", body: { kind: k, ids: [it.id], force: true } }); toast("已開始讀取媒體資訊，完成後重新打開這個視窗"); pollTasks(); } catch (er) { toast(er.message, true); } }],
    ["下載缺少的圖片", async () => { try { await api(`/api/${k}/download-missing-art`, { method: "POST", body: { ids: [it.id] } }); toast("已開始下載"); pollTasks(); } catch (er) { toast(er.message, true); } }],
    [it.watched ? "標成未看" : "標成已看", async () => { await flags([it.id], { watched: !it.watched }, it.watched ? "已標成未看" : "已標成已看", k); openDetail(it.id, k); }],
    [it.locked ? "解除鎖定" : "鎖定（不刮削、不改名、不清除）", async () => { await flags([it.id], { locked: !it.locked }, it.locked ? "已解除鎖定" : "已鎖定", k); openDetail(it.id, k); }],
    [it.ignored ? "取消忽略" : "忽略（不刮）", async () => { await setIgnored([it.id], !it.ignored); openDetail(it.id, k); }],
    ["—"],
    ["刪除（只刪資料與附屬檔，影片保留）…", async () => { if (await deleteItems(k, [it.id])) dlg.close(); }],
  ]);
  if (!dlg.open) dlg.showModal();
}
const kv = (label, v) => (v && (!Array.isArray(v) || v.length) ? `<div class="kv"><span>${label}</span><div>${Array.isArray(v) ? v.map((x) => `<span class="tagc">${esc(x)}</span>`).join("") : esc(v)}</div></div>` : "");
function infoTab(it, k) {
  return `<div class="pad info">
    ${it.tagline ? `<p class="tagline">${esc(it.tagline)}</p>` : ""}
    <div class="plot">${esc(it.plot || "（沒有簡介）")}</div>
    <div class="kvs">
      ${kv(k === "shows" ? "首播" : "上映", it.premiered)}${kv("類型", it.genres)}${kv("分級", it.mpaa)}
      ${kv(k === "shows" ? "播出狀態" : "", k === "shows" ? it.aired_status : "")}
      ${kv("導演", it.directors)}${kv("編劇", it.writers)}${kv(k === "shows" ? "電視台" : "製作公司", it.studios)}${kv("國家", it.countries)}
      ${kv("電影集", it.collection)}${kv("標籤", it.tags)}${kv("排序用標題", it.sorttitle)}${kv("評分人數", it.votes)}
      ${kv("自評", it.userrating)}${kv("加入日期 (NFO)", it.dateadded)}
      ${it.trailer ? `<div class="kv"><span>預告片</span><div>${it.trailer.includes("video_id=") ? `<a href="https://www.youtube.com/watch?v=${esc(it.trailer.split("video_id=")[1])}" target="_blank" rel="noopener">YouTube</a>` : esc(it.trailer)}</div></div>` : ""}
      ${kv("NFO", it.nfo)}
    </div></div>`;
}
function castTab(it) {
  const a = it.actors || [];
  return `<div class="pad"><div class="cast">${a.length ? a.map((x) => `<div class="actor">${x.thumb ? `<img src="${esc(x.thumb.replace("/h632/", "/w185/"))}" loading="lazy">` : `<div class="noimg"></div>`}
    <b>${esc(x.name)}</b><span>${esc(x.role || "")}</span></div>`).join("") : `<p class="empty">NFO 裡沒有演員資料</p>`}</div></div>`;
}
function mediaTab(it) {
  const m = it.mi || {};
  if (!Object.keys(m).length) return `<div class="pad"><p class="empty">還沒讀取媒體資訊。按「更多 ▾ → 讀取媒體資訊」。</p></div>`;
  if (m.error) return `<div class="pad"><p class="msgline">讀取失敗：${esc(m.error)}</p></div>`;
  return `<div class="pad kvs">${kv("解析度", m.res && `${m.res}（${m.w}×${m.h}）`)}${kv("視訊編碼", m.vcodec)}${kv("HDR", m.hdr)}${kv("位元深度", m.bitdepth && m.bitdepth + " bit")}
    ${kv("影格率", m.fps)}${kv("音訊", m.acodec && `${m.acodec}${m.ach ? " · " + m.ach + " 聲道" : ""}`)}${kv("音軌語言", m.alangs)}
    ${kv("內嵌字幕", m.slangs)}${kv("外掛字幕", (it.subs || []).map((s) => s || "（無語言標記）"))}${kv("容器", m.container)}
    ${kv("長度", m.minutes && m.minutes + " 分")}${kv("位元率", m.bitrate && m.bitrate + " kbps")}${kv("大小", fmtSize(it.size))}</div>`;
}

// ---- artwork tab + chooser (TMM image chooser)
function artTab(box, it, k) {
  const types = k === "shows" ? SHOW_ART : MOVIE_ART, art = it.art || {};
  const seasons = k === "shows" ? [...new Set(it.episodes.map((e) => e.season))].filter((s) => s >= 0).sort((a, b) => a - b) : [];
  const tile = (key, label, path, season) => `<div class="atile" data-t="${key}" ${season != null ? `data-s="${season}"` : ""}>
      <div class="aimg ${key.includes("poster") || key === "keyart" ? "tall" : ""}">${path ? `<img src="${img(path, 300, (it.art_mt || {})[season != null ? `s${season}-poster` : key])}" loading="lazy">` : `<span>缺少</span>`}</div>
      <div class="row"><b>${label}</b><div class="spacer"></div><button class="ghost">${path ? "更換…" : "選擇…"}</button></div></div>`;
  box.innerHTML = `<div class="pad"><p class="hint">按「更換」從 TMDB／fanart.tv 的所有語言挑一張，或貼任何圖片網址（同 TMM 的圖片選擇）。檔名照 TMM 規則寫在影片旁邊。</p>
    <div class="arts">${types.map((t) => tile(t, ART_LABEL[t], art[t])).join("")}</div>
    ${seasons.length ? `<h4>季海報</h4><div class="arts">${seasons.map((sn) => tile("season_poster", seasonName(sn), art[`s${sn}-poster`], sn)).join("")}</div>` : ""}</div>`;
  $$(".atile button", box).forEach((b) => (b.onclick = () => {
    const tl = b.closest(".atile");
    openArtChooser(k, it, tl.dataset.t, tl.dataset.s != null ? +tl.dataset.s : null);
  }));
}
async function openArtChooser(k, it, type, season) {
  const dlg = $("#artDlg");
  const title = `${season != null ? seasonName(season) + " " : ""}${ART_LABEL[type] || "季海報"}`;
  $("#artBody").innerHTML = `<div class="pad"><div class="row"><h3 style="margin:0">選擇${esc(title)}</h3><div class="spacer"></div>
      <button class="ghost" onclick="this.closest('dialog').close()">✕</button></div>
    <div class="srow" style="margin-top:12px"><input id="artUrl" placeholder="或貼上圖片網址 https://…"><button id="artUrlGo">用這個網址</button></div>
    <div class="row hint"><label>語言：<select id="artLang"><option value="">全部</option></select></label><span id="artCnt"></span></div>
    <div id="artList" class="artgrid"><p class="empty">讀取中…</p></div></div>`;
  dlg.showModal();
  const save = async (src) => {
    $("#artList").innerHTML = `<p class="empty">下載中…</p>`;
    try {
      await api(`/api/${k}/${it.id}/artwork`, { method: "POST", body: { type, src, season } });
      toast("已更換"); dlg.close(); openDetail(it.id, k); loadLibrary();
    } catch (e) { toast(e.message, true); dlg.close(); }
  };
  $("#artUrlGo").onclick = () => { const u = $("#artUrl").value.trim(); if (u) save(u); };
  if (!it.tmdb_id) { $("#artList").innerHTML = `<p class="empty">還沒對到 TMDB，只能貼網址。</p>`; return; }
  let opts;
  try { opts = (await api(`/api/${k}/${it.id}/artwork-options?${new URLSearchParams({ type, ...(season != null ? { season } : {}) })}`)).options; }
  catch (e) { $("#artList").innerHTML = `<p class="empty">${esc(e.message)}</p>`; return; }
  const langs = uniq(opts.map((o) => o.lang || "無文字"));
  $("#artLang").innerHTML = `<option value="">全部（${opts.length}）</option>` + langs.map((l) => `<option>${esc(l)}</option>`).join("");
  const draw = () => {
    const want = $("#artLang").value;
    const list = opts.filter((o) => !want || (o.lang || "無文字") === want);
    $("#artList").innerHTML = list.length ? list.map((o, i) => `<div class="aopt ${type.includes("poster") || type === "keyart" ? "tall" : ""}" data-i="${opts.indexOf(o)}">
        <img src="${esc(o.preview)}" loading="lazy"><div class="hint">${esc(o.lang || "無文字")} · ${o.w ? `${o.w}×${o.h}` : ""} · ${esc(o.source)}${o.votes ? ` · ${(+o.votes).toFixed(1)}` : ""}</div></div>`).join("")
      : `<p class="empty">沒有候選圖片${type.match(/banner|clearart|discart|characterart/) ? "（這類圖只有 fanart.tv 有，要在設定填金鑰）" : ""}</p>`;
    $$("#artList .aopt").forEach((el) => (el.onclick = () => save(opts[+el.dataset.i].src)));
  };
  $("#artLang").onchange = draw;
  draw();
}

// ---- season editor (TMM 「編輯所選季」): title + plot go into tvshow.nfo, artwork via the image chooser
const SEASON_ART = [["season_poster", "季海報", "poster"], ["season_banner", "季橫幅", "banner"], ["season_landscape", "季風景圖", "landscape"]];
function openSeasonEdit(it, sn) {
  const dlg = $("#miscDlg"), sm = (it.season_meta || {})[sn] || {}, art = it.art || {};
  const n = it.episodes.filter((e) => e.season === sn).length;
  $("#miscBody").innerHTML = `<form class="pad editform"><div class="row"><h3 style="margin:0">編輯：${esc(it.title || it.parsed_title)} · ${seasonName(sn)}（${n} 集）</h3><div class="spacer"></div>
      <button type="button" class="ghost" onclick="this.closest('dialog').close()">✕</button></div>
    <p class="hint">標題與簡介寫進劇集的 tvshow.nfo（&lt;namedseason&gt;、&lt;seasonplot&gt;）。留空 = 清除。重刮整部劇時，「季名稱／季簡介」有勾才會被 TMDB 的內容蓋掉。</p>
    <div class="egrid"><label>季標題</label><input name="name" value="${esc(sm.name || "")}" placeholder="例如：第一季 · 死神代理人篇">
      <label>季簡介</label><textarea name="plot" rows="6">${esc(sm.plot || "")}</textarea></div>
    <div class="actions dfoot"><button class="primary" type="submit">儲存標題／簡介</button></div>
    <h4>圖片</h4>
    <div class="arts">${SEASON_ART.map(([type, label, key]) => {
      const path = art[`s${sn}-${key}`];
      return `<div class="atile" data-t="${type}"><div class="aimg ${key === "poster" ? "tall" : ""}">${path ? `<img src="${img(path, 300, (it.art_mt || {})[`s${sn}-${key}`])}">` : `<span>缺少</span>`}</div>
        <div class="row"><b>${label}</b><div class="spacer"></div><button type="button" class="ghost">${path ? "更換…" : "選擇…"}</button></div></div>`;
    }).join("")}</div>
    <p class="hint">季背景圖：TMDB 和 fanart.tv 都沒有，TMM 也抓不到，所以不提供。橫幅、風景圖來自 fanart.tv（要在設定填金鑰）。</p></form>`;
  const f = $("#miscBody form");
  f.onsubmit = async (e) => {
    e.preventDefault();
    try {
      await api(`/api/shows/${it.id}/season/${sn}`, { method: "PUT", body: { name: f.elements.name.value, plot: f.elements.plot.value } });
      toast("已儲存"); dlg.close(); openDetail(it.id, "shows");
    } catch (er) { toast(er.message, true); }
  };
  $$(".atile", f).forEach((t) => ($("button", t).onclick = () => { dlg.close(); openArtChooser("shows", it, t.dataset.t, sn); }));
  dlg.showModal();
}
// ---- episodes tab (TMM season tree + missing episodes + episode editor)
function episodesTab(box, it) {
  const showMissing = ui().showMissing || { on: false, specials: false, future: false };
  const bySeason = new Map();
  const add = (sn, row) => { if (!bySeason.has(sn)) bySeason.set(sn, []); bySeason.get(sn).push(row); };
  it.episodes.forEach((e) => add(e.season, { ...e, kind: "file" }));
  if (showMissing.on) (it.missing_episodes || []).forEach((m) => {
    if (m.season === 0 && !showMissing.specials) return;
    if (m.future && !showMissing.future) return;
    add(m.season, { ...m, kind: "dummy" });
  });
  const seasons = [...bySeason.keys()].sort((a, b) => (a < 0) - (b < 0) || a - b);
  const anyMissing = it.episodes.some((e) => e.status !== "scraped");
  const missingTotal = it.episodes.filter((e) => e.status !== "scraped").length;
  const missAired = (it.missing_episodes || []).filter((m) => m.season > 0 && !m.future).length;
  box.innerHTML = `<div class="eps">
    <div class="epbar">
      <b>${seasons.filter((s) => s >= 0).length} 季 · ${it.episodes.length} 個檔案</b>
      <label class="hint">集數對應 TMDB 的方式：<select id="epOrder" title="檔案的季/集要怎麼對到 TMDB 的集（同 TMM 的集數順序）"><option>讀取中…</option></select></label><span class="hint" title="選單裡的 TheTVDB 等名稱只是 TMDB 上網友整理的編法，資料都來自 TMDB">ⓘ</span>
      <button id="epPreview" class="ghost" title="先看每個檔案會對到 TMDB 哪一集，不寫入任何東西（TMM「比較」）" ${it.tmdb_id ? "" : "disabled"}>比對預覽</button>
      <div class="spacer"></div>
      <button id="epMissing" class="primary" ${missingTotal && it.tmdb_id ? "" : "disabled"}>刮未刮的 ${missingTotal} 集</button>
      <button id="epChecked" disabled>刮勾選的集數 (0)</button>
      <button id="epActs" class="ghost" disabled>勾選的 ▾</button>
    </div>
    <div class="epbar2 hint">
      <label><input type="checkbox" id="mOn" ${showMissing.on ? "checked" : ""}> 顯示缺集${it.missing_episodes ? `（已播出缺 ${missAired} 集）` : ""}</label>
      <label><input type="checkbox" id="mSp" ${showMissing.specials ? "checked" : ""}> 含特別篇</label>
      <label><input type="checkbox" id="mFu" ${showMissing.future ? "checked" : ""}> 含未播出</label>
      <button class="ghost" id="mRefresh" ${it.tmdb_id ? "" : "disabled"} title="從 TMDB 重新抓完整集數清單（不改任何檔案）">更新缺集資料</button>
      <span>只刮集數不會動到劇集資料、海報和其他已刮的集數 · 按集數那列的「⋯」可以手動指定它是 TMDB 哪一集</span>
    </div>` +
    seasons.map((sn) => {
      const list = bySeason.get(sn).sort((a, b) => a.episode - b.episode);
      const files = list.filter((e) => e.kind === "file"), dummies = list.length - files.length;
      const done = files.filter((e) => e.status === "scraped").length;
      const open = sn < 0 || (anyMissing ? done < files.length : seasons.length === 1) || (showMissing.on && dummies);
      const sp = (it.art || {})[`s${sn}-poster`];
      return `<details class="season" ${open ? "open" : ""} data-season="${sn}">
        <summary>${sp ? `<img class="sp" src="${img(sp, 80, (it.art_mt || {})[`s${sn}-poster`])}">` : ""}<b>${seasonName(sn)}</b>${((it.season_meta || {})[sn] || {}).name ? ` <span class="sname">${esc(it.season_meta[sn].name)}</span>` : ""}
          <span class="${done < files.length ? "warn" : "okc"}">已刮 ${done}/${files.length}</span>${dummies ? `<span class="warn">缺 ${dummies} 集</span>` : ""}
          ${sn < 0 ? `<span class="hint">檔名看不出集數：刮削時用集名比對，或按「⋯」手動指定</span>` : ""}
          ${sn >= 0 ? `<button class="ghost seasonedit" data-s="${sn}" title="編輯這一季的標題、簡介和圖片">編輯季</button>` : ""}
          <label class="sall" title="勾選這一季全部集數"><input type="checkbox" class="seasonck"> 全選此季</label></summary>
        <table><tr><th class="ckc"></th><th>集</th><th>標題</th><th>播出</th><th>狀態</th><th title="這個檔案對到 TMDB 的哪一集">對應 TMDB</th><th>檔案</th><th></th></tr>` +
        list.map((e) => e.kind === "dummy"
          ? `<tr class="dummy"><td></td><td>${e.episode}</td><td>${esc(e.title)}</td><td>${esc(e.aired || "")}</td>
              <td><span class="badge inl st-ignored">${e.future ? "未播出" : "缺少"}</span></td><td class="mono">${se(e.season, e.episode)}</td><td></td><td></td></tr>`
          : `<tr class="${e.status !== "scraped" ? "miss" : ""}"><td class="ckc"><input type="checkbox" class="epck" value="${e.id}"></td>
            <td>${e.season < 0 ? "?" : e.episodes.join(",")}</td><td>${esc(e.title || "")}${e.watched ? ` <span class="okc" title="已看過">✓</span>` : ""}</td><td>${esc(e.aired || "")}</td>
            <td><span class="badge inl st-${e.status}">${STATUS[e.status] || e.status}</span></td>
            <td class="mono" style="white-space:nowrap">${e.match === "找不到" ? `<span class="warnc">找不到</span>`
              : e.tmdb_se ? esc(e.tmdb_se) + (e.match === "集名" ? ` <span class="warnc" title="檔名集數對不到，改用集名比對">集名</span>` : e.match === "手動" ? ` <span class="okc" title="手動指定">手動</span>` : "") : ""}
              ${e.manual_se && e.match !== "手動" ? `<span class="okc" title="已手動指定，下次刮這一集時套用">→${esc(e.manual_se)}</span>` : ""}</td>
            <td class="mono">${esc(e.path.split(/[\\/]/).pop())}</td><td><button class="ghost epedit" data-id="${e.id}" title="這一集：指定 TMDB 集、改集數、已看、刪除">⋯</button></td></tr>`).join("") + `</table></details>`;
    }).join("") + `</div>`;
  const checked = () => $$(".epck:checked", box).map((x) => +x.value);
  const refresh = () => { const n = checked().length; $("#epChecked").disabled = !n || !it.tmdb_id; $("#epChecked").textContent = `刮勾選的集數 (${n})`; $("#epActs").disabled = !n; };
  $$(".epck", box).forEach((c) => (c.onchange = refresh));
  $$(".seasonck", box).forEach((c) => {
    c.onclick = (e) => e.stopPropagation();
    c.onchange = () => { $$(".epck", c.closest("details")).forEach((x) => (x.checked = c.checked)); refresh(); };
  });
  const run = async (ids, label) => {
    toast(`刮削 ${label}…`);
    try {
      const r = await api(`/api/shows/${it.id}/scrape-episodes`, { method: "POST", body: { episode_ids: ids } });
      toast(`完成：${r.count} 集${r.item.message ? "（" + r.item.message + "）" : ""}`);
    } catch (e) { toast(e.message, true); }
    openDetail(it.id, "shows"); loadLibrary();
  };
  $("#epMissing").onclick = () => run(null, "未刮的集數");
  $("#epChecked").onclick = () => run(checked(), `${checked().length} 集`);
  $("#epActs").onclick = (e) => openMenu(e.currentTarget, [
    ["標成已看", async () => { await api("/api/shows/flags", { method: "POST", body: { episode_ids: checked(), watched: true } }); openDetail(it.id, "shows"); }],
    ["標成未看", async () => { await api("/api/shows/flags", { method: "POST", body: { episode_ids: checked(), watched: false } }); openDetail(it.id, "shows"); }],
    ["刪除這些集數（影片保留，只刪資料與附屬檔）…", async () => { if (await deleteItems("shows", null, checked())) openDetail(it.id, "shows"); }],
  ]);
  const saveMiss = (patch) => { saveUi({ showMissing: { ...showMissing, ...patch } }); episodesTab(box, it); };
  $("#mOn").onchange = (e) => saveMiss({ on: e.target.checked });
  $("#mSp").onchange = (e) => saveMiss({ specials: e.target.checked, on: true });
  $("#mFu").onchange = (e) => saveMiss({ future: e.target.checked, on: true });
  $("#mRefresh").onclick = async () => {
    try { const r = await api(`/api/shows/${it.id}/tmdb-episodes?refresh=true`); toast(`TMDB 共 ${r.episodes.length} 集`); saveUi({ showMissing: { ...showMissing, on: true } }); openDetail(it.id, "shows"); }
    catch (e) { toast(e.message, true); }
  };
  $$(".epedit", box).forEach((b) => (b.onclick = () => openEpisode(it, it.episodes.find((e) => e.id === +b.dataset.id))));
  $$(".seasonedit", box).forEach((b) => (b.onclick = (e) => { e.preventDefault(); e.stopPropagation(); openSeasonEdit(it, +b.dataset.s); }));
  $("#epPreview").onclick = () => openMatchPreview(it, $("#epOrder").value);
  api(`/api/shows/${it.id}/episode-orders`).then((r) => {
    const sel = $("#epOrder");
    if (!sel) return;
    sel.innerHTML = r.options.map((o) => `<option value="${esc(o.value)}" ${o.value === r.current ? "selected" : ""}>${esc(o.label)}</option>`).join("");
    sel.onchange = async () => {
      try {
        await api(`/api/shows/${it.id}/ep-order`, { method: "PUT", body: { order: sel.value } });
        toast("已改集數比對方式。要套用到已刮的集數：勾選後「刮勾選的集數」或「整部重刮」", false, ["先看比對預覽", () => openMatchPreview(it, sel.value)]);
      } catch (e) { toast(e.message, true); }
    };
  }).catch(() => { const sel = $("#epOrder"); if (sel) sel.innerHTML = `<option>無法讀取</option>`; });
}
async function openMatchPreview(it, order, tmdbId) {
  const dlg = $("#miscDlg");
  $("#miscBody").innerHTML = `<div class="pad"><h3 style="margin-top:0">比對預覽</h3><p class="empty">比對中…</p></div>`;
  if (!dlg.open) dlg.showModal();
  let r, best;
  try {
    const p = new URLSearchParams({ order: order || "" }); if (tmdbId) p.set("tmdb_id", tmdbId);
    r = await api(`/api/shows/${it.id}/match-preview?${p}`);
  } catch (e) { $("#miscBody").innerHTML = `<div class="pad"><p class="msgline">${esc(e.message)}</p></div>`; return; }
  $("#miscBody").innerHTML = `<div class="pad"><div class="row"><h3 style="margin:0">比對預覽（不會寫入任何東西）</h3><div class="spacer"></div>
      <button id="mpBest" class="ghost" title="試遍每一種順序，選檔案集數對上最多的（TMM 自動選集數群組）">找最吻合的順序</button>
      <button class="ghost" onclick="this.closest('dialog').close()">✕</button></div>
    <p class="hint">${r.matched} / ${r.rows.length} 個檔案對得到。相似度 = 檔名裡的集名和 TMDB 集名的相似程度（檔名沒寫集名就是空的）。</p>
    <div id="mpBestOut"></div>
    <div><table><tr><th>檔案</th><th>檔名季/集</th><th>對到</th><th>TMDB 集名</th><th>方式</th><th>相似度</th></tr>
    ${r.rows.map((x) => `<tr class="${x.tmdb_se ? "" : "miss"}"><td class="mono">${esc(x.file)}</td><td class="mono">${x.season < 0 ? "?" : se(x.season, x.episode)}</td>
      <td class="mono">${esc(x.tmdb_se || "—")}</td><td>${esc(x.tmdb_title || "")}</td><td>${esc(x.how)}</td>
      <td class="${x.similarity != null && x.similarity < 0.5 ? "warnc" : ""}">${x.similarity ?? ""}</td></tr>`).join("")}</table></div></div>`;
  $("#mpBest").onclick = async () => {
    $("#mpBestOut").innerHTML = `<p class="hint">試算中…</p>`;
    try {
      const p = tmdbId ? `?tmdb_id=${tmdbId}` : "";
      best = await api(`/api/shows/${it.id}/best-order${p}`);
      const opts = (await api(`/api/shows/${it.id}/episode-orders${p}`)).options;
      const lab = (v) => (opts.find((o) => o.value === v) || {}).label || v;
      $("#mpBestOut").innerHTML = `<div class="msgline">最吻合：${esc(lab(best.best))}（${best.matched} 個檔案用集數對上）
        <button class="primary" id="mpUse">改用這個</button></div>
        <div class="hint">${Object.entries(best.counts).map(([k, n]) => `${esc(lab(k).split("（")[0])}：${n}`).join(" · ")}</div>`;
      $("#mpUse").onclick = async () => {
        await api(`/api/shows/${it.id}/ep-order`, { method: "PUT", body: { order: best.best } });
        toast("已改用最吻合的順序"); openMatchPreview(it, best.best, tmdbId); if (!tmdbId) openDetail(it.id, "shows");
      };
    } catch (e) { $("#mpBestOut").innerHTML = `<p class="msgline">${esc(e.message)}</p>`; }
  };
}
// TMM episode editor + episode chooser: assign a file to any TMDB episode by hand
async function openEpisode(show, e) {
  const dlg = $("#epDlg");
  const fname = e.path.split(/[\\/]/).pop();
  $("#epBody").innerHTML = `<div class="pad"><div class="row"><h3 style="margin:0">單集：${esc(fname)}</h3><div class="spacer"></div>
      <button class="ghost" onclick="this.closest('dialog').close()">✕</button></div>
    <div class="kvs" style="margin:10px 0">${kv("目前對應", e.tmdb_se ? `${e.tmdb_se}（${e.match}）` : "還沒刮")}${kv("標題", e.title)}${kv("手動指定", e.manual_se)}</div>
    <div class="row" style="gap:12px;flex-wrap:wrap">
      <label>檔案的季 <input id="eS" type="number" style="width:80px" value="${e.season < 0 ? "" : e.season}"></label>
      <label>集 <input id="eE" type="number" style="width:80px" value="${e.season < 0 ? "" : e.episode}"></label>
      <button id="eSaveNum" title="改這個檔案自己的季/集（例如檔名寫錯）">儲存季/集</button>
      <label><input type="checkbox" id="eW" ${e.watched ? "checked" : ""}> 已看過</label>
      <div class="spacer"></div>
      ${e.manual_se ? `<button id="eClear" class="ghost">清除手動指定</button>` : ""}
      <button id="eDel" class="ghost">刪除（只刪資料與附屬檔，影片保留）…</button>
    </div>
    <div class="ctabs" id="eTabs"><button class="on" data-t="nfo" title="自己填這一集的標題、簡介、播出日…，寫成這個檔案的 NFO；可以先從別集複製再微調">NFO 編輯</button>
      <button data-t="tmdb" title="指定這個檔案對應 TMDB 的哪一集，並從 TMDB 刮這一集">對應 TMDB</button></div>
    <div id="eTabBody"></div></div>`;
  dlg.showModal();
  const reload = () => { dlg.close(); openDetail(show.id, "shows"); loadLibrary(); };
  $("#eSaveNum").onclick = async () => {
    try { await api(`/api/episodes/${e.id}`, { method: "PUT", body: { season: $("#eS").value, episode: $("#eE").value } }); toast("已儲存"); reload(); }
    catch (er) { toast(er.message, true); }
  };
  $("#eW").onchange = async (ev) => { await api(`/api/episodes/${e.id}`, { method: "PUT", body: { watched: ev.target.checked } }); toast("已更新"); };
  if ($("#eClear")) $("#eClear").onclick = async () => { await api(`/api/episodes/${e.id}`, { method: "PUT", body: { manual_se: "" } }); toast("已清除手動指定"); reload(); };
  $("#eDel").onclick = async () => { if (await deleteItems("shows", null, [e.id])) reload(); };

  // ---- tab: hand-made NFO (copy another episode's fields, then adjust)
  const showNfo = async () => {
    const others = (show.episodes || []).filter((x) => x.id !== e.id).sort((x, y) => x.season - y.season || x.episode - y.episode);
    $("#eTabBody").innerHTML = `<form id="eNfo"><p class="hint" style="margin:10px 0">${e.nfo ? "改這個檔案現有的 NFO（只動下面這些欄位，其他內容原樣保留）" : "這個檔案還沒有 NFO，儲存時會在影片旁建立一個"}。</p>
      <div class="egrid">
        <label>從別集複製</label><div class="row"><select id="eCopy" style="flex:1"><option value="">— 選一集，把它的內容帶進來再改 —</option>
          ${others.map((x) => `<option value="${x.id}">${se(x.season, x.episode)}　${esc(x.title || x.path.split(/[\\/]/).pop())}</option>`).join("")}</select></div>
        <label>標題</label><div><input name="title" type="text"></div>
        <label>集簡介</label><div><textarea name="plot" rows="5"></textarea></div>
        <label>播出日</label><div><input name="aired" type="date"></div>
        <label>片長 (分鐘)</label><div><input name="runtime" type="number" min="0" step="1"></div>
        <label>評分 (0-10)</label><div><input name="rating" type="number" min="0" max="10" step="0.1"></div>
        <label>導演</label><div>${editInput("directors", "list", [], { suggest: [] })}</div>
        <label>編劇</label><div>${editInput("writers", "list", [], { suggest: [] })}</div>
      </div>
      <div class="actions dfoot"><button class="primary" type="submit">寫入 NFO</button><span class="hint" id="eNfoMsg"></span></div></form>`;
    const f = $("#eNfo");
    wireChips(f);
    const fill = (d, skipTitle) => {
      f.elements.title.value = d.title || ""; f.elements.plot.value = d.plot || "";
      f.elements.aired.value = /^\d{4}-\d{2}-\d{2}$/.test(d.aired || "") ? d.aired : "";
      f.elements.runtime.value = d.runtime ?? ""; f.elements.rating.value = d.rating ?? "";
      setChips(f, "directors", d.directors || []); setChips(f, "writers", d.writers || []);
    };
    try { fill(await api(`/api/episodes/${e.id}/nfo-data`)); } catch (er) { toast(er.message, true); }
    $("#eCopy").onchange = async (ev) => {
      if (!ev.target.value) return;
      try {
        const d = await api(`/api/episodes/${ev.target.value}/nfo-data`);
        fill(d); $("#eNfoMsg").textContent = `已從 ${ev.target.selectedOptions[0].textContent.split("　")[0]} 帶入，改完按「寫入 NFO」`;
        f.elements.title.focus(); f.elements.title.select();
      } catch (er) { toast(er.message, true); }
    };
    f.onsubmit = async (ev) => {
      ev.preventDefault();
      const body = { title: f.elements.title.value, plot: f.elements.plot.value, aired: f.elements.aired.value, runtime: f.elements.runtime.value,
        rating: f.elements.rating.value, directors: f.elements.directors.value.split(", ").filter(Boolean), writers: f.elements.writers.value.split(", ").filter(Boolean) };
      try { await api(`/api/episodes/${e.id}/nfo`, { method: "PUT", body }); toast("已寫入 NFO"); reload(); }
      catch (er) { toast(er.message, true); }
    };
  };

  // ---- tab: pick the TMDB episode
  let tmdbList = null;
  const showTmdb = async () => {
    $("#eTabBody").innerHTML = `<h4>指定成 TMDB 的哪一集（點一下就套用並刮這一集）</h4>
      <div class="srow"><input id="eFilter" placeholder="篩選：集名、S01E05、播出日…"></div>
      <div id="eList" class="eplist"><p class="empty">${show.tmdb_id ? "讀取 TMDB 集數清單…" : "這部劇還沒對到 TMDB，先刮削整部劇。"}</p></div>`;
    if (!show.tmdb_id) return;
    if (!tmdbList) {
      try { tmdbList = (await api(`/api/shows/${show.id}/tmdb-episodes`)).episodes; } catch (er) { $("#eList").innerHTML = `<p class="empty">${esc(er.message)}</p>`; return; }
    }
    const cur = e.tmdb_se;
    const draw = () => {
      const q = $("#eFilter").value.trim().toLowerCase();
      const rows = tmdbList.filter((x) => !q || `${se(x.season, x.episode)} ${x.title} ${x.aired}`.toLowerCase().includes(q));
      $("#eList").innerHTML = `<table><tr><th>季/集</th><th>集名</th><th>播出</th></tr>${rows.map((x) => {
        const key = se(x.season, x.episode);
        return `<tr class="pick ${key === cur ? "cur" : ""}" data-se="${key}"><td class="mono">${key}</td><td>${esc(x.title)}</td><td>${esc(x.aired)}</td></tr>`;
      }).join("")}</table>`;
      $$("#eList tr.pick").forEach((tr) => (tr.onclick = async () => {
        $("#eList").innerHTML = `<p class="empty">套用 ${tr.dataset.se} 並刮削這一集…</p>`;
        try {
          await api(`/api/episodes/${e.id}`, { method: "PUT", body: { manual_se: tr.dataset.se } });
          await api(`/api/shows/${show.id}/scrape-episodes`, { method: "POST", body: { episode_ids: [e.id] } });
          toast(`已指定為 ${tr.dataset.se} 並刮削`);
        } catch (er) { toast(er.message, true); }
        reload();
      }));
    };
    $("#eFilter").oninput = draw;
    draw();
    const curRow = $("#eList tr.cur"); if (curRow) curRow.scrollIntoView({ block: "center" });
  };
  const tab = (t) => { $$("#eTabs button").forEach((b) => b.classList.toggle("on", b.dataset.t === t)); return t === "nfo" ? showNfo() : showTmdb(); };
  $$("#eTabs button").forEach((b) => (b.onclick = () => tab(b.dataset.t)));
  tab("nfo");
}

async function doScrape(k, id, tmdbId, opts) {
  toast("刮削中…");
  try {
    const r = await api(`/api/${k}/${id}/scrape`, { method: "POST", body: { tmdb_id: tmdbId ?? null, opts: opts || null } });
    toast(r.result === "scraped" ? "完成" : `結果：${STATUS[r.result] || r.result} ${r.item.message || ""}`, r.result !== "scraped");
  } catch (e) { toast(e.message, true); }
  if ($("#chooser").open) $("#chooser").close();
  openDetail(id, k); loadLibrary();
}

// ------------------------------------------------------------------ edit (TMM edit dialog) + bulk edit
// type: text | area | year | date | rating (0-10) | number | cert (rating-system combo) | combo (free text + library values) |
//       status (select) | list (chips with suggestions)
const EDIT_FIELDS = {
  movies: [["title", "片名"], ["original_title", "原文片名"], ["sorttitle", "排序用片名"], ["year", "年份", "year"], ["premiered", "上映日", "date"],
    ["edition", "版本", "combo"], ["collection", "電影集", "combo"], ["tagline", "標語"], ["plot", "劇情簡介", "area"], ["mpaa", "分級", "cert"],
    ["genres", "類型", "list"], ["tags", "標籤", "list"], ["studios", "製作公司", "list"], ["countries", "國家", "list"],
    ["directors", "導演", "list"], ["writers", "編劇", "list"], ["userrating", "自評 (0-10)", "rating"],
    ["tmdb_id", "TMDB 編號", "number"], ["imdb_id", "IMDb 編號"]],
  shows: [["title", "劇名"], ["original_title", "原文劇名"], ["sorttitle", "排序用劇名"], ["year", "首播年份", "year"], ["premiered", "首播日", "date"],
    ["aired_status", "播出狀態", "status"], ["tagline", "標語"], ["plot", "劇情簡介", "area"], ["mpaa", "分級", "cert"], ["genres", "類型", "list"],
    ["tags", "標籤", "list"], ["studios", "電視台", "list"], ["countries", "國家", "list"], ["userrating", "自評 (0-10)", "rating"],
    ["tmdb_id", "TMDB 編號", "number"], ["imdb_id", "IMDb 編號"]],
};
const CERTS = ["US:G", "US:PG", "US:PG-13", "US:R", "US:NC-17", "US:TV-Y", "US:TV-Y7", "US:TV-G", "US:TV-PG", "US:TV-14", "US:TV-MA",
  "TW:普遍級", "TW:保護級", "TW:輔12級", "TW:輔15級", "TW:限制級", "JP:G", "JP:PG12", "JP:R15+", "JP:R18+", "DE:FSK 0", "DE:FSK 6", "DE:FSK 12", "DE:FSK 16", "DE:FSK 18"];
const AIRED_STATUS = ["Continuing", "Returning Series", "In Production", "Ended", "Canceled"];
const uniqSorted = (a) => [...new Set(a.filter(Boolean))].sort((x, y) => String(x).localeCompare(String(y)));
// values already used in the library (suggestions for genres, studios, certifications ...)
const libValues = (key) => uniqSorted((state.all || []).flatMap((it) => (Array.isArray(it[key]) ? it[key] : [it[key]])));
const dlist = (id, vals) => `<datalist id="${id}">${vals.map((v) => `<option value="${esc(v)}">`).join("")}</datalist>`;
// one editable value cell of the edit forms, by field type
function editInput(key, type, v, extra = {}) {
  const val = type === "list" ? (v || []).join(", ") : v ?? "";
  if (type === "area") return `<textarea name="${key}" rows="${extra.rows || 5}">${esc(val)}</textarea>`;
  if (type === "list") {
    const sug = extra.suggest || libValues(key);
    return `<div class="tags edit chips" data-chips="${key}">${(v || []).map(tagHtml).join("")}<input class="tagin" list="dl_${key}" placeholder="輸入後按 Enter，或從清單選"></div>
      <input type="hidden" name="${key}" value="${esc(val)}">${dlist("dl_" + key, sug)}`;
  }
  if (type === "status") {
    const opts = AIRED_STATUS.includes(val) || !val ? AIRED_STATUS : [val, ...AIRED_STATUS];
    return `<select name="${key}"><option value="">（未設定）</option>${opts.map((o) => `<option ${o === val ? "selected" : ""}>${esc(o)}</option>`).join("")}</select>`;
  }
  if (type === "date")
    return /^\d{4}-\d{2}-\d{2}$/.test(val) || !val ? `<input name="${key}" type="date" value="${esc(val)}">`
      : `<input name="${key}" type="text" value="${esc(val)}" placeholder="YYYY-MM-DD">`;
  if (type === "year") return `<input name="${key}" type="number" min="1870" max="2100" step="1" value="${esc(val)}" placeholder="例：2024">`;
  if (type === "rating") return `<input name="${key}" type="number" min="0" max="10" step="0.1" value="${esc(val)}" placeholder="0～10">`;
  if (type === "number") return `<input name="${key}" type="number" min="0" step="1" value="${esc(val)}">`;
  if (type === "cert" || type === "combo") {
    const sug = type === "cert" ? uniqSorted([...libValues("mpaa"), ...CERTS]) : libValues(key);
    return `<input name="${key}" type="text" list="dl_${key}" value="${esc(val)}" autocomplete="off">${dlist("dl_" + key, sug)}`;
  }
  return `<input name="${key}" type="text" value="${esc(val)}">`;
}
// chips (tag) editors: Enter / comma / leaving the box adds, ✕ removes, Backspace on an empty box removes the last one;
// the hidden input next to it keeps the comma-separated value the forms submit
function wireChips(root) {
  $$(".chips", root).forEach((box) => {
    const hid = box.nextElementSibling, inp = $(".tagin", box);
    const sync = () => { hid.value = $$(".tag", box).map((t) => t.dataset.v).join(", "); hid.dispatchEvent(new Event("input", { bubbles: true })); };
    const add = (raw) => {
      raw.split(/[,，、]/).map((s) => s.trim()).filter(Boolean).forEach((v) => {
        if (!$$(".tag", box).some((t) => t.dataset.v === v)) inp.insertAdjacentHTML("beforebegin", tagHtml(v));
      });
      inp.value = ""; sync();
    };
    box.onclick = (e) => { const x = e.target.closest(".tag i"); if (x) { x.parentNode.remove(); sync(); } else inp.focus(); };
    inp.onkeydown = (e) => {
      if (e.key === "Enter" || e.key === ",") { e.preventDefault(); if (inp.value.trim()) add(inp.value); }
      else if (e.key === "Backspace" && !inp.value) { const t = $$(".tag", box).pop(); if (t) { t.remove(); sync(); } }
    };
    inp.onchange = () => { if (inp.value.trim()) add(inp.value); };
    inp.onblur = () => { if (inp.value.trim()) add(inp.value); };
  });
}
// replace every chips editor of a form with new values (copy from another episode / item)
function setChips(root, key, values) {
  const box = $(`.chips[data-chips="${key}"]`, root); if (!box) return;
  $$(".tag", box).forEach((t) => t.remove());
  values.forEach((v) => $(".tagin", box).insertAdjacentHTML("beforebegin", tagHtml(v)));
  box.nextElementSibling.value = values.join(", ");
}
function openEdit(k, it) {
  const dlg = $("#editDlg");
  $("#editBody").innerHTML = `<form class="pad editform"><div class="row"><h3 style="margin:0">編輯：${esc(it.title || it.parsed_title)}</h3><div class="spacer"></div>
      <button type="button" class="ghost" onclick="this.closest('dialog').close()">✕</button></div>
    <p class="hint">只會改你動過的欄位，寫回 NFO（沒有 NFO 會新建一個）。類型、標籤等清單欄位輸入後按 Enter 加入。</p>
    <div class="egrid">${EDIT_FIELDS[k].map(([key, l, type]) => {
      return `<label>${l}</label><div>${editInput(key, type, it[key])}</div>`;
    }).join("")}</div>
    <div class="actions dfoot"><button class="primary" type="submit">儲存</button><button type="button" onclick="this.closest('dialog').close()">取消</button></div></form>`;
  const f = $("#editBody form");
  wireChips(f);
  f.onsubmit = async (e) => {
    e.preventDefault();
    const ch = {};
    EDIT_FIELDS[k].forEach(([key, , type]) => {
      const el = f.elements[key], orig = type === "list" ? (it[key] || []).join(", ") : String(it[key] ?? "");
      if (el.value !== orig) ch[key] = el.value;
    });
    if (!Object.keys(ch).length) return dlg.close();
    try { await api(`/api/${k}/${it.id}`, { method: "PUT", body: ch }); toast("已儲存"); dlg.close(); openDetail(it.id, k); loadLibrary(); }
    catch (er) { toast(er.message, true); }
  };
  dlg.showModal();
}
function openBulkEdit(k, ids) {
  const dlg = $("#editDlg");
  const setF = EDIT_FIELDS[k].filter(([key, , t]) => t !== "list" && !["title", "original_title", "plot", "tmdb_id", "imdb_id", "sorttitle"].includes(key));
  const listF = EDIT_FIELDS[k].filter(([, , t]) => t === "list");
  $("#editBody").innerHTML = `<form class="pad editform"><div class="row"><h3 style="margin:0">批次編輯 ${ids.length} 項</h3><div class="spacer"></div>
      <button type="button" class="ghost" onclick="this.closest('dialog').close()">✕</button></div>
    <p class="hint">同 TMM 批次編輯：勾選要套用的欄位。清單欄位可「加入」或「移除」（逗號分隔），不會動到其他值。鎖定的項目會跳過。</p>
    <div class="egrid">${setF.map(([key, l, type]) => `<label><input type="checkbox" data-use="${key}"> ${l}</label>
      <input name="${key}" type="${["number", "year", "rating"].includes(type) ? "number" : "text"}" step="any" placeholder="設成這個值（空白 = 清除）">`).join("")}
    ${listF.map(([key, l]) => `<label>${l}</label><div class="row"><input name="add_${key}" placeholder="加入…" style="flex:1"><input name="rm_${key}" placeholder="移除…" style="flex:1"></div>`).join("")}</div>
    <div class="actions dfoot"><button class="primary" type="submit">套用到 ${ids.length} 項</button><button type="button" onclick="this.closest('dialog').close()">取消</button></div></form>`;
  const f = $("#editBody form");
  $$("input[name]", f).forEach((i) => (i.oninput = () => { const c = $(`[data-use="${i.name}"]`, f); if (c) c.checked = true; }));
  f.onsubmit = async (e) => {
    e.preventDefault();
    const set = {}, add = {}, remove = {};
    $$("[data-use]:checked", f).forEach((c) => (set[c.dataset.use] = f.elements[c.dataset.use].value));
    listF.forEach(([key]) => {
      if (f.elements["add_" + key].value.trim()) add[key] = f.elements["add_" + key].value;
      if (f.elements["rm_" + key].value.trim()) remove[key] = f.elements["rm_" + key].value;
    });
    try { const r = await api(`/api/${k}/bulk-edit`, { method: "POST", body: { ids, set, add, remove } }); toast(`已修改 ${r.count} 項`); dlg.close(); loadLibrary(); }
    catch (er) { toast(er.message, true); }
  };
  dlg.showModal();
}

// ------------------------------------------------------------------ chooser (TMM search dialog)
// seq = {i, n, opts, setOpts} when called from runSequence: resolves to "scraped" | "skipped" | "ignored" | "stop" | "back".
function openChooser(k, it, seq) {
  const dlg = $("#chooser");
  const where = esc(k === "shows" ? it.dir : it.path);
  const lang = (seq && seq.opts && seq.opts.language) || state.settings?.language || "zh-TW";
  $("#chooserBody").innerHTML = (seq ? `<div class="seqhead"><b>${seq.i} / ${seq.n}</b>
      <span class="mono" style="flex:1;min-width:0">${where}</span>
      <button id="cback" ${seq.i > 1 ? "" : "disabled"}>← 上一項</button><button id="cskip">跳過</button><button id="cign">忽略此項</button><button class="ghost" id="cstop">停止</button></div>` : "") +
    `<div class="pad">
    ${k === "movies" ? `<div class="ctabs"><button class="on" data-m="movie">電影</button>
      <button data-m="special" title="這部其實是某部電視劇的特別篇／OVA（TMDB 第 0 季）">電視劇特別篇 (OVA/SP)</button></div>` : ""}
    <div class="srow"><input id="cq" value="${esc(it.search_title)}" placeholder="標題，或 tmdb:603 / tt0133093 / 網址">
    <input id="cy" type="number" style="width:100px" placeholder="${k === "shows" ? "首播年份" : "年份"}" value="${it.parsed_year || ""}"
      title="只帶檔名裡解析到的年份；電視劇是首播年份（例如 2011 版全職獵人 vs 1999 版）">
    <select id="clang" title="搜尋與刮削的語言（同 TMM 對話框的語言選單）">${LANGS.map(([c, l]) => `<option value="${c}" ${c === lang ? "selected" : ""}>${l}</option>`).join("")}</select>
    <button class="primary" id="cgo">搜尋</button>${state.settings?.llm_enabled && state.settings?.llm_resolved_ok ? `<button id="cai" title="AI 上網查資料並核對 TMDB，找可刮的候選（含特別篇）——只找身分，寫入仍走 TMDB 刮削">AI 協助搜尋</button><button id="cai2" title="AI 上網爬完整 metadata 草稿（含劇情與圖片），預覽確認後直接寫入 NFO（約 2～4 分鐘）">AI 刮削</button>` : ""}${seq ? "" : `<button onclick="this.closest('dialog').close()">取消</button>`}</div>
    ${(it.search_explain || []).length ? `<details class="explain"><summary>搜尋字怎麼來的？</summary>
      <ol>${it.search_explain.map((l) => `<li>${esc(l)}</li>`).join("")}</ol>
      <div class="hint">不對就直接改上面的字再按搜尋。分數＝TMDB 結果和搜尋字的相似度（0～1，同年份加分），綠色＝達到自動配對門檻。</div></details>` : ""}
    <details class="explain" id="copts"><summary>刮削選項（要抓哪些欄位和圖片、要不要覆蓋）</summary><div id="coptsBody"><p class="hint">讀取中…</p></div></details>
    <div class="chsplit"><div class="results" id="cres"></div><div class="cdet" id="cdet"><p class="empty">← 左邊是搜尋結果清單（TMDB 或 AI 草稿）。<br>點任意一筆，右邊顯示劇情/海報預覽；<br>滿意就按右邊的「刮削這一筆」寫入（或在清單雙擊該筆直接刮）。<br>AI 刮削模式時，右邊改顯示草稿摘要。</p></div></div></div>`;
  let finish = () => {};
  const result = new Promise((res) => (finish = (v) => { dlg.onclose = null; res(v); }));
  dlg.onclose = () => finish("stop");
  let mode = "movie";
  // scrape options (kept for the whole sequence)
  scrapeCatalog().then((cat) => {
    $("#coptsBody").innerHTML = optsHtml(cat, k, seq && seq.opts);
    wireOpts($("#coptsBody")); $(".o-lang", $("#coptsBody")).value = $("#clang").value;
  });
  const curOpts = () => {
    if (!$("#coptsBody .optbox")) return null;
    const o = readOpts($("#coptsBody")); o.language = $("#clang").value;
    if (seq) seq.setOpts(o);
    return o;
  };
  const afterScrape = async (r) => {
    if (!seq) {
      toast(r.result === "scraped" ? "完成" : `結果：${STATUS[r.result] || r.result} ${r.item.message || ""}`, r.result !== "scraped");
      dlg.close(); openDetail(it.id, k); loadLibrary(); return;
    }
    if (r.result !== "scraped") toast(`${it.search_title}：${STATUS[r.result] || r.result} ${r.item.message || ""}`, true);
    finish("scraped");
  };
  const scrapeId = async (tmdbId) => {
    $("#cdet").innerHTML = `<p class="empty">刮削中…</p>`;
    try {
      if (k === "shows" && $("#cord") && $("#cord").value) await api(`/api/shows/${it.id}/ep-order`, { method: "PUT", body: { order: $("#cord").value } });
      afterScrape(await api(`/api/${k}/${it.id}/scrape`, { method: "POST", body: { tmdb_id: tmdbId, opts: curOpts() } }));
    } catch (e) { toast(`${it.search_title}：${e.message}`, true); if (seq) finish("scraped"); }
  };
  const showDetails = async (c) => {
    $$("#cres .res").forEach((x) => x.classList.toggle("on", +x.dataset.id === c.tmdb_id));
    $("#cdet").innerHTML = `<p class="empty">讀取詳細資料…</p>`;
    let d;
    try { d = await api(`/api/tmdb/${k}/${c.tmdb_id}/details?language=${$("#clang").value}`); } catch (e) { $("#cdet").innerHTML = `<p class="empty">${esc(e.message)}</p>`; return; }
    $("#cdet").innerHTML = `<div class="row" style="align-items:flex-start;gap:12px">${d.poster ? `<img src="${d.poster}" class="dp">` : ""}<div style="flex:1;min-width:0">
        <h3 style="margin:0">${esc(d.title)} ${d.date ? `<small>(${esc(d.date.slice(0, 4))})</small>` : ""}</h3>
        <div class="hint">${esc(d.original_title || "")} · TMDB ${c.tmdb_id}${d.imdb_id ? " · " + esc(d.imdb_id) : ""}${d.runtime ? ` · ${d.runtime} 分` : ""}
          ${d.seasons ? ` · ${d.seasons} 季 ${d.episodes} 集` : ""}${d.status ? " · " + esc(d.status) : ""}${d.rating ? ` · ★ ${(+d.rating).toFixed(1)}` : ""}</div>
        ${c.in_library ? `<div class="msgline">⚠ 這部已經在媒體庫裡了（另一個項目）</div>` : ""}
        ${d.tagline ? `<p class="tagline">${esc(d.tagline)}</p>` : ""}<div class="tags">${d.genres.map((g) => `<span>${esc(g)}</span>`).join("")}</div>
        <button class="primary" id="cpick" style="margin-top:8px">刮削這一筆</button></div></div>
      ${k === "shows" ? `<div class="row hint" style="margin-top:8px">集數對應 TMDB 的方式：<select id="cord"><option value="">讀取中…</option></select><span class="hint" title="選單裡的 TheTVDB 等名稱只是 TMDB 上網友整理的編法，資料都來自 TMDB">ⓘ</span>
        <button class="ghost" id="ccmp" title="看本機每個檔案會對到這部劇的哪一集（TMM「比較」）">比較本機檔案</button></div>` : ""}
      <p class="plot">${esc(d.overview || "（沒有簡介）")}</p>
      ${d.directors.length ? `<div class="hint">導演：${esc(d.directors.join("、"))}</div>` : ""}
      <div class="cast small">${d.cast.map((x) => `<div class="actor">${x.photo ? `<img src="${x.photo}" loading="lazy">` : `<div class="noimg"></div>`}<b>${esc(x.name)}</b><span>${esc(x.role || "")}</span></div>`).join("")}</div>`;
    $("#cpick").onclick = () => scrapeId(c.tmdb_id);
    if (k === "shows") {
      api(`/api/shows/${it.id}/episode-orders?tmdb_id=${c.tmdb_id}`).then((r) => {
        $("#cord").innerHTML = r.options.map((o) => `<option value="${esc(o.value)}" ${o.value === r.current ? "selected" : ""}>${esc(o.label)}</option>`).join("");
      }).catch(() => {});
      $("#ccmp").onclick = () => openMatchPreview(it, $("#cord").value, c.tmdb_id);
    }
  };
  // ---- TV special mode: pick the parent show, then its season-0 episode
  const runSpecial = async () => {
    $("#cres").innerHTML = `<p class="empty">搜尋劇集中…</p>`;
    try {
      const r = await api(`/api/tmdb/search-tv?${new URLSearchParams({ q: $("#cq").value })}`);
      $("#cres").innerHTML = r.results.length
        ? `<p class="hint" style="margin:0">先選原作劇集，再選是第幾集特別篇：</p>` + r.results.map((c) => `
          <div class="res" data-tv="${c.tmdb_id}">${c.poster ? `<img src="${c.poster}" loading="lazy">` : `<div class="noimg"></div>`}
            <div><b>${esc(c.title)}</b> ${c.year ? `(${c.year})` : ""}
            <div class="sub" style="color:var(--muted)">${esc(c.original_title)}</div><div class="ov">${esc(c.overview)}</div></div></div>`).join("")
        : `<p class="empty">找不到劇集，試試原作劇名（例如「櫻桃小丸子」而不是「小丸子第二期特別篇1」）</p>`;
      $$("#cres .res").forEach((el) => (el.onclick = () => showSpecials(+el.dataset.tv)));
    } catch (e) { $("#cres").innerHTML = `<p class="empty">${esc(e.message)}</p>`; }
  };
  const showSpecials = async (tvId) => {
    $("#cres").innerHTML = `<p class="empty">讀取特別篇清單…</p>`;
    try {
      const r = await api(`/api/tmdb/tv/${tvId}/specials?${new URLSearchParams({ q: it.search_title || "" })}`);
      const close = r.episodes.some((e) => (e.score ?? 0) >= 0.6);
      const eps = close ? [...r.episodes].sort((a, b) => (b.score ?? 0) - (a.score ?? 0)) : r.episodes;
      $("#cres").innerHTML = `<div class="row" style="gap:8px"><button id="cback2" class="ghost">← 換一部劇</button>
          <b>${esc(r.name)}</b><span class="hint">特別篇（第 0 季）共 ${r.episodes.length} 集，${close
            ? `依和「${esc(it.search_title)}」的相似度排序` : `沒有名稱相近的，依集數排列，請看標題／日期／簡介挑`}</span></div>` +
        (eps.length ? eps.map((e) => `
          <div class="res" data-ep="${e.episode}">${e.still ? `<img class="wide" src="${e.still}" loading="lazy">` : `<div class="noimg wide"></div>`}
            <div><b>SP${String(e.episode).padStart(2, "0")}　${esc(e.name)}</b> ${e.air_date ? `<span class="hint">${esc(e.air_date)}</span>` : ""}
            ${e.score != null ? `<span class="score ${e.score >= (state.settings?.scraper_threshold || .75) ? "hi" : "lo"}">${e.score}</span>` : ""}
            <div class="ov">${esc(e.overview)}</div></div></div>`).join("")
          : `<p class="empty">這部劇在 TMDB 沒有特別篇（第 0 季）。可以換一部，或回「電影」分頁，或忽略這一項。</p>`);
      $("#cback2").onclick = runSpecial;
      $$("#cres .res").forEach((el) => (el.onclick = async () => {
        $("#cres").innerHTML = `<p class="empty">刮削中…</p>`;
        try {
          afterScrape(await api(`/api/movies/${it.id}/scrape-special`, { method: "POST", body: { tv_id: tvId, episode: +el.dataset.ep } }));
        } catch (e) { toast(e.message, true); showSpecials(tvId); }
      }));
    } catch (e) { $("#cres").innerHTML = `<p class="empty">${esc(e.message)}</p>`; }
  };
  const seriesGuess = (s) => (s || "").replace(/(OVA|OAD|SP|特別篇|特別編|番外篇?|劇場版|第[一二三四五六七八九十\d]+[期季部])/gi, " ")
    .replace(/[\d\s:：\-_.]+$/, "").replace(/\s+/g, " ").trim() || s;
  if (k === "movies") {
    $$("#chooserBody .ctabs button").forEach((b) => (b.onclick = () => {
      if (b.dataset.m === mode) return;
      mode = b.dataset.m;
      $$("#chooserBody .ctabs button").forEach((x) => x.classList.toggle("on", x === b));
      $("#cy").hidden = mode === "special";
      if ($("#cai")) $("#cai").hidden = mode === "special";
      // 特別篇 AI 刮削可用 (認母劇+S00集號); cai2 不隱藏
      if (typeof clearBusyBtn === "function") clearBusyBtn();
      $("#cdet").hidden = mode === "special";
      $("#cq").placeholder = mode === "special" ? "原作劇名" : "標題，或 tmdb:603 / tt0133093 / 網址";
      $("#cq").value = mode === "special" ? seriesGuess(it.search_title) : it.search_title;
      (mode === "special" ? runSpecial : run)();
    }));
  }
  // ---- AI 刮削 (獨立手動功能): 爬網產草稿 -> 預覽確認 -> 寫 NFO+圖片。集數不處理。
  let aiDraft = null;
  const confBadge = (c) => {
    if (c == null) return "";
    const cls = c >= 0.8 ? "okc" : c >= 0.5 ? "warnc" : "errc";
    return `<span class="aibadge2 ${cls}">信心 ${(+c).toFixed(2)}</span>`;
  };
  const fieldRow = (label, key, val, opts = {}) => {
    const wide = opts.wide ? ' class="wide"' : "";
    const ta = opts.ta ? `<textarea id="af-${key}" data-f="${key}" rows="${opts.rows || 3}">${esc(val)}</textarea>`
      : `<input id="af-${key}" data-f="${key}" value="${esc(val)}" ${opts.type || ""} placeholder="${esc(opts.ph || "")}">`;
    return `<div class="afrow"${wide}><span>${esc(label)}</span><div class="afctl">${ta}</div></div>`;
  };
  const listText = (key) => { const el = $(`#af-${key}`); return el ? el.value : ""; };
  const renderAiPreview = (r) => {
    const d = r.draft || {}, art = r.art || {};
    const multi = (key, label) => fieldRow(label, key, (d[key] || []).join("、"), { ph: "多筆用頓號分隔" });
    const actors = (d.actors || []).map((a, i) =>
      `<div class="arow"><input data-actor="${i}-name" value="${esc(a.name)}" placeholder="演員"><input data-actor="${i}-role" value="${esc(a.role || "")}" placeholder="角色"><button type="button" class="ghost armdel" data-i="${i}" title="移除">✕</button></div>`).join("") ||
      `<p class="hint">（AI 沒有找到演員資料）</p>`;
    const artTile = (key, label) => {
      const cands = (r.art_candidates || []).filter((c) => c.kind === key && c.url);
      const primary = art[key] || (cands[0] && cands[0].url) || "";
      const first = cands.find((c) => c.url === primary) || cands[0];
      const alts = cands.filter((c) => c.url !== primary).slice(0, 4);
      let host = "";
      try { host = primary ? new URL(primary).hostname : ""; } catch (e) {}
      const swap = alts.length ? `<div class="row" style="flex-wrap:wrap;gap:4px;margin-top:4px">${alts.map((c, i) =>
        `<button type="button" class="ghost art-choose" data-k="${key}" data-u="${esc(c.url)}" title="${esc(c.source || c.url)}" style="padding:2px 6px;font-size:11px">換候選 ${i + 1}</button>`).join("")}</div>` : "";
      return `<div class="atile aiart"><div class="aimg ${key === "poster" ? "tall" : ""}" id="aimg-${key}">${primary ? `<img src="${esc(primary)}" loading="lazy" onerror="this.parentNode.textContent='圖片載入失敗'">` : `<span>沒有找到${esc(label)}</span>`}</div>
        <label class="hint"><input type="checkbox" id="aart-${key}" ${primary ? "checked" : ""}> ${esc(label)}</label>
        <input id="aurl-${key}" value="${esc(primary)}" placeholder="圖片網址（可貼新網址)" spellcheck="false" style="width:100%">
        <div class="hint mono">${esc(host)}${first && first.source ? ` · 來源：${esc(first.source)}` : ""}</div>${swap}</div>`;
    };
    const sp = r.special || {};
    const spHead = r.mode === "special" ? `<span class="hint">特別篇：母劇「${esc(sp.show_title || "")}」${sp.episode_hint ? ` · 暫定集號 S00E${String(sp.episode_hint).padStart(2, "0")}` : ""} · 集名「${esc(sp.episode_title || "（未定）")}」${sp.episode_hint_basis ? `（依據：${esc(sp.episode_hint_basis)}）` : ""}。寫入時會先對 TMDB 第 0 季清單，無對齊才用本草稿。</span>` : "";
    $("#cres").innerHTML = `<div class="aihead"><b>${r.mode === "special" ? "AI 特別篇刮削草稿" : "AI 刮削草稿"}</b> ${confBadge(r.confidence)} <span class="aibadge">AI</span>
      ${k === "shows" ? `<span class="hint">只寫劇集主 NFO（tvshow.nfo），集數不處理（沿用檔名解析的編號）</span>` : ""}${spHead}</div>
      ${r.note ? `<p class="hint" style="margin:4px 0">${esc(r.note)}</p>` : ""}
      ${(r.warnings || []).length ? `<p class="msgline">⚠ ${r.warnings.map(esc).join("；")}</p>` : ""}
      <div class="aigrid">
        ${fieldRow("標題", "title", d.title || "", { wide: true })}
        ${fieldRow("原始標題", "original_title", d.original_title || "")}
        <div class="afrow"><span>年份／日期</span><div class="afctl row"><input id="af-year" data-f="year" value="${esc(d.year ?? "")}" style="width:90px" placeholder="1994"><input id="af-premiered" data-f="premiered" value="${esc(d.premiered || "")}" placeholder="YYYY-MM-DD"></div></div>
        ${fieldRow("標語", "tagline", d.tagline || "")}
        ${fieldRow("劇情簡介", "plot", d.plot || "", { wide: true, ta: true, rows: 5 })}
        ${multi("genres", "類型")}
        ${multi("countries", "國家")}
        ${multi("studios", "製作公司")}
        ${multi("directors", "導演")}
        ${multi("writers", "編劇")}
        <div class="afrow"><span>分級</span><div class="afctl"><input id="af-mpaa" data-f="mpaa" value="${esc(d.mpaa || "")}" placeholder="PG-13 / TV-MA / 保護級"></div></div>
        ${k === "movies" ? fieldRow("片長（分）", "runtime", d.runtime ?? "", { type: 'inputmode="numeric"' }) : ""}
        ${k === "shows" ? fieldRow("播出狀態", "status", d.status || "", { ph: "Ended / Returning Series" }) : ""}
        ${multi("tags", "標籤")}
        <div class="afrow wide"><span>演員</span><div class="afctl"><div id="aActors">${actors}</div>
          <button type="button" class="ghost" id="aActorAdd">＋ 加一位演員</button></div></div>
        ${d.rating != null ? `<div class="afrow wide"><span>評分</span><div class="afctl row"><label><input type="checkbox" id="af-rating-on" checked> 寫入評分</label>
          <input id="af-rating" data-f="rating" value="${esc(d.rating)}" style="width:90px"><span class="hint">來源：<a href="${esc(d.rating_source || "#")}" target="_blank" rel="noopener">${esc(d.rating_source || "")}</a></span></div></div>` : ""}
        <div class="afrow wide"><span>圖片</span><div class="afctl"><div class="arts" style="margin:0">${artTile("poster", "海報")}${artTile("fanart", "背景圖")}${artTile("clearlogo", "透明標誌")}</div></div></div>
        ${(r.sources || []).length ? `<details class="explain" style="margin:0"><summary>查證來源（${r.sources.length}）</summary><ol>${r.sources.map((u) => `<li><a href="${esc(u)}" target="_blank" rel="noopener">${esc(u)}</a></li>`).join("")}</ol></details>` : ""}
        ${(r.trace || []).length ? `<details class="explain" style="margin:0"><summary>AI 查了什麼（${r.trace.length} 步）</summary><ol>${r.trace.map((l) => `<li>${esc(l)}</li>`).join("")}</ol></details>` : ""}
        <div class="aifoot"><label class="hint"><input type="checkbox" id="aOverwrite" checked> 覆蓋既有資料</label>
          <span class="spacer"></span><button type="button" id="aCancel">取消</button>
          <button type="button" class="primary" id="aWrite">寫入 NFO</button></div>
      </div>`;
    // 右側詳情區: AI 預覽時顯示草稿摘要 (不再留 TMDB 選擇器的說明空框)
    const mid = $("#cdet");
    if (mid) {
      const sumArt = art.poster || (r.art_candidates || []).find((c) => c.kind === "poster")?.url || "";
      mid.innerHTML = `<div class="aisum"><div class="row" style="align-items:flex-start;gap:12px">
        ${sumArt ? `<img src="${esc(sumArt)}" class="dp">` : ""}
        <div style="flex:1;min-width:0"><h3 style="margin:0">AI 草稿摘要</h3>
        <div class="hint">${esc(d.title || "")} ${d.year ? `(${esc(d.year)})` : ""} · ${esc(d.original_title || "")}</div>
        <p class="plot">${esc((d.plot || "").slice(0, 420))}</p>
        <div class="hint">欄位在左側編輯，右下「寫入 NFO」才會寫檔。集數不處理。</div></div></div></div>`;
    }
    $$("#cres .art-choose").forEach((b) => (b.onclick = () => {
      const k2 = b.dataset.k, u = b.dataset.u;
      const inp = $(`#aurl-${k2}`), box2 = $(`#aimg-${k2}`);
      if (inp) inp.value = u;
      if (box2) box2.innerHTML = `<img src="${esc(u)}" loading="lazy" onerror="this.parentNode.textContent='圖片載入失敗'">`;
      const ck = $(`#aart-${k2}`); if (ck) ck.checked = true;
    }));
    const box = $(".aigrid", $("#cres"));
    const keepScroll = () => { const y = box.scrollTop; return y; };
    const restoreScroll = (y) => { box.scrollTop = y; };
    $("#aActorAdd").onclick = () => {
      const i = $$("#aActors .arow").length;
      $("#aActors").insertAdjacentHTML("beforeend", `<div class="arow"><input data-actor="${i}-name" placeholder="演員"><input data-actor="${i}-role" placeholder="角色"><button type="button" class="ghost armdel" data-i="${i}" title="移除">✕</button></div>`);
    };
    $$("#aActors .armdel").forEach((b) => (b.onclick = () => b.closest(".arow").remove()));
    $("#aCancel").onclick = () => { aiDraft = null; clearBusyBtn(); run(); };
    $("#aWrite").onclick = async () => {
      const g = (id) => { const el = $(id); return el ? el.value.trim() : ""; };
      const split = (id) => g(id).split(/[、,，]/).map((x) => x.trim()).filter(Boolean);
      const isSpecial = r.mode === "special";
      const draft = {
        type: k === "movies" ? "movie" : "tv",
        ...(isSpecial ? { special: r.special || {}, show_title: r.special?.show_title || "", episode_title: r.special?.episode_title || "", episode_hint: r.special?.episode_hint ?? null, episode_hint_basis: r.special?.episode_hint_basis || "" } : {}),
        confidence: r.confidence, note: r.note || "",
        title: g("#af-title"), original_title: g("#af-original_title"), tagline: g("#af-tagline") || null,
        plot: g("#af-plot"), year: g("#af-year") ? +g("#af-year") : null, premiered: g("#af-premiered") || null,
        runtime: g("#af-runtime") ? +g("#af-runtime") : null, certification: g("#af-mpaa") || null,
        genres: split("#af-genres"), countries: split("#af-countries"), studios: split("#af-studios"),
        directors: split("#af-directors"), writers: split("#af-writers"), tags: split("#af-tags"),
        status: g("#af-status") || null,
        actors: $$("#aActors .arow").map((row) => ({ name: $("[data-actor$='-name']", row)?.value.trim() || "", role: $("[data-actor$='-role']", row)?.value.trim() || "" })).filter((a) => a.name),
        rating: $("#af-rating-on")?.checked ? (+g("#af-rating") || null) : null,
        rating_source: $("#af-rating") && d.rating != null ? (d.rating_source || "") : null,
        art: {
          poster: $("#aart-poster")?.checked ? g("#aurl-poster") : null,
          fanart: $("#aart-fanart")?.checked ? g("#aurl-fanart") : null,
          clearlogo: $("#aart-clearlogo")?.checked ? g("#aurl-clearlogo") : null,
        },
        sources: r.sources || [],
      };
      const y = keepScroll();
      $("#aWrite").disabled = true; $("#aWrite").textContent = "寫入中…";
      try {
        const res = await api(`/api/${k}/${it.id}/ai-scrape-write`, { method: "POST",
          body: { draft, mode: isSpecial ? "special" : "", opts: { ...curOpts(), overwrite: $("#aOverwrite").checked }, confirm: true } });
        toast(isSpecial ? "已用 AI 特別篇刮削寫入 NFO" : "已用 AI 刮削寫入 NFO（含圖片下載）");
        afterScrape({ result: res.result, item: res.item });
      } catch (e) {
        toast(e.message, true);
        $("#aWrite").disabled = false; $("#aWrite").textContent = "寫入 NFO";
        restoreScroll(y);
      }
    };
    box.scrollTop = 0;
  };
  // 搜尋列三按鈕 (搜尋/AI協助搜尋/AI刮削) 行為一致: 按下高亮 .on + 其餘停用,
  // 執行中不可重複觸發; 結束 (成功/錯誤/取消預覽) 才解除高亮還原.
  const setBusyBtn = (activeId) => {
    ["#cgo", "#cai", "#cai2"].forEach((id) => {
      const b = $(id);
      if (!b) return;
      const on = id === activeId;
      b.classList.toggle("on", on);
      b.disabled = !on && !!activeId;
      if (on) b.classList.add("busy"); else b.classList.remove("busy");
    });
  };
  const clearBusyBtn = () => setBusyBtn(null);
  const aiScrape = async () => {
    const isSpecial = mode === "special";
    setBusyBtn("#cai2");
    $("#cres").innerHTML = `<p class="empty">${isSpecial ? "AI 正在認母劇與特別篇集數、上網查資料…" : "AI 正在上網查資料、找圖片…"}（約 2～4 分鐘）</p>`;
    try {
      const p = new URLSearchParams({ q: isSpecial ? seriesGuess($("#cq").value) : $("#cq").value });
      if (isSpecial) p.set("mode", "special");
      aiDraft = await api(`/api/${k}/${it.id}/ai-scrape-draft?${p}`, { method: "POST" });
      renderAiPreview(aiDraft);
    } catch (e) {
      $("#cres").innerHTML = `<p class="empty">${esc(e.message)}</p>`;
      clearBusyBtn();
    }
  };
  // 普通搜尋失敗時的提示 (多語系走 i18n 字典): 明確區分旁邊兩個 AI 按鈕, 不再自動猜關鍵字。
  const noResultHint = () => {
    const hasAi = state.settings?.llm_enabled && state.settings?.llm_resolved_ok;
    if (!hasAi) return `<p class="empty">沒有結果，換個關鍵字試試，或直接輸入 TMDB/IMDb 編號</p>`;
    return `<div class="hint" style="margin:6px 0 10px">
      <b>TMDB 沒有結果。</b>可用旁邊兩個 AI 功能：<br>
      ・<b>AI 協助搜尋</b>：AI 上網查證後找 TMDB 候選（含電視劇特別篇 S00 集數）。<br>
      ・<b>AI 刮削</b>：AI 上網爬完整資料（劇情與圖片）產草稿，預覽確認後直接寫入 NFO。<br>
      也可以改關鍵字（試短母劇名）或輸入 TMDB/IMDb 編號再搜尋。</div>
      <p class="empty">沒有結果</p>`;
  };
  const run = async (useAi) => {
    if (mode === "special") return runSpecial();
    setBusyBtn(useAi === true ? "#cai" : "#cgo");
    try {
      const p = new URLSearchParams({ q: $("#cq").value, language: $("#clang").value });
      if ($("#cy").value) p.set("year", $("#cy").value);
      if (useAi === true) {
        if (state.settings?.llm_agent === false) {
          $("#cres").innerHTML = `<p class="empty">AI 功能需要開啟「讓 AI 上網查資料」（設定頁 → AI 搜尋輔助）</p>`;
          clearBusyBtn(); return;
        }
        $("#cres").innerHTML = `<p class="empty">AI 正在上網查資料、核對 TMDB…（可能要 30～60 秒）</p>`;
      } else {
        $("#cres").innerHTML = `<p class="empty">搜尋中…</p>`;
      }
      const r = await api(useAi === true ? `/api/${k}/${it.id}/ai-search?${p}` : `/api/${k}/${it.id}/search?${p}`);
      const thr = state.settings?.scraper_threshold || .75;
      const traceNote = r.trace ? `<details class="explain" style="margin:0 0 6px"><summary>AI 查了什麼（${r.trace.length} 步）</summary><ol>${r.trace.map((l) => `<li>${esc(l)}</li>`).join("")}</ol></details>
        ${r.note ? `<p class="hint" style="margin:0 0 6px">${esc(r.note)}</p>` : ""}` : "";
      const aiNote = traceNote;
      const spBlock = (r.specials || []).map((s) => `
        <div class="res" data-sptv="${s.tv_id}" data-spep="${s.episode}"><div class="noimg wide"></div>
          <div><b>${esc(s.tv_title)}　SP${String(s.episode).padStart(2, "0")}　${esc(s.name || "")}</b> <span class="aibadge">AI</span> ${s.air_date ? `<span class="hint">${esc(s.air_date)}</span>` : ""}
          ${s.reason ? `<div class="aireason">AI：${esc(s.reason)}</div>` : ""}<div class="sub" style="color:var(--muted)">電視劇特別篇（第 0 季）· TMDB ${s.tv_id}</div>
          <div class="ov">${esc(s.overview)}</div></div></div>`).join("");
      $("#cres").innerHTML = aiNote + spBlock + (r.results.length ? r.results.map((c) => `
        <div class="res" data-id="${c.tmdb_id}">${c.poster ? `<img src="${c.poster}" loading="lazy">` : `<div class="noimg"></div>`}
          <div><b>${esc(c.title)}</b> ${c.year ? `(${c.year})` : ""} <span class="score ${c.score >= thr ? "hi" : "lo"}">${c.score}</span>
          ${c.via_ai ? `<span class="aibadge" title="這筆是 AI 找到的">AI</span>` : ""}
          ${c.reason ? `<div class="aireason">AI：${esc(c.reason)}</div>` : ""}
          ${c.in_library ? `<span class="warnc" title="這部已經在媒體庫裡（另一個項目）">⚠ 已在媒體庫</span>` : ""}
          <div class="sub" style="color:var(--muted)">${esc(c.original_title)} · ${c.tmdb_id}</div><div class="ov">${esc(c.overview)}</div></div></div>`).join("")
        : (r.specials || []).length ? "" : noResultHint());
      // 特別篇卡: 點一下 -> 右側預覽 (showDetails 走 TV 路徑); 雙擊/按鈕 -> 直接 scrape-special。
      // (原本 onclick 直接刮 + confirm, 且被下面 .res 綁定覆蓋成 showDetails(undefined) -> 右側空白、雙擊無效)
      const scrapeSpecial = async (tvId, ep) => {
        $("#cres").innerHTML = `<p class="empty">刮削中…</p>`;
        try { afterScrape(await api(`/api/movies/${it.id}/scrape-special`, { method: "POST", body: { tv_id: +tvId, episode: +ep } })); }
        catch (er) { toast(er.message, true); run(); }
      };
      const showSpecialDetail = (s) => {
        $$("#cres .res").forEach((x) => x.classList.toggle("on", x.dataset.sptv === String(s.tv_id) && x.dataset.spep === String(s.episode)));
        $("#cdet").innerHTML = `<div class="row" style="align-items:flex-start;gap:12px">
          <div style="flex:1;min-width:0"><h3 style="margin:0 0 4px">${esc(s.tv_title || "")}　SP${String(s.episode).padStart(2, "0")}</h3>
          <div class="sub">${esc(s.name || "")} ${s.air_date ? `(${esc(s.air_date)})` : ""} <span class="aibadge">AI</span></div>
          <p class="plot">${esc(s.overview || "（無簡介）")}</p>
          ${s.reason ? `<div class="aireason">AI：${esc(s.reason)}</div>` : ""}
          <div class="hint">電視劇特別篇（第 0 季）· TMDB ${esc(s.tv_id)}</div>
          <div class="actions"><button class="primary sp-scrape" data-tv="${esc(s.tv_id)}" data-ep="${esc(s.episode)}">刮削這一筆</button></div></div></div>`;
        const b = $("#cdet .sp-scrape");
        if (b) b.onclick = () => scrapeSpecial(b.dataset.tv, b.dataset.ep);
      };
      $$("#cres [data-sptv]").forEach((el) => {
        const s = (r.specials || []).find((x) => String(x.tv_id) === el.dataset.sptv && String(x.episode) === el.dataset.spep);
        el.onclick = () => { if (s) showSpecialDetail(s); };
        el.ondblclick = () => scrapeSpecial(el.dataset.sptv, el.dataset.spep);
      });
      $$("#cres .res[data-id]").forEach((el) => {
        const c = r.results.find((x) => x.tmdb_id === +el.dataset.id);
        el.onclick = () => showDetails(c);
        el.ondblclick = () => scrapeId(c.tmdb_id);
      });
      if (r.results.length) showDetails(r.results[0]);
      clearBusyBtn();
    } catch (e) { $("#cres").innerHTML = `<p class="empty">${esc(e.message)}</p>`; clearBusyBtn(); }
  };
  $("#cgo").onclick = () => run();
  if ($("#cai")) $("#cai").onclick = () => run(true);
  if ($("#cai2")) $("#cai2").onclick = () => aiScrape();
  $("#clang").onchange = () => { if ($("#coptsBody .o-lang")) $("#coptsBody .o-lang").value = $("#clang").value; run(); };
  $("#cq").onkeydown = (e) => { if (e.key === "Enter") run(); };
  if (seq) {
    $("#cskip").onclick = () => finish("skipped");
    $("#cstop").onclick = () => finish("stop");
    $("#cback").onclick = () => finish("back");
    $("#cign").onclick = async () => {
      try { await api(`/api/${k}/ignore`, { method: "POST", body: { ids: [it.id], ignored: true } }); } catch (e) { toast(e.message, true); }
      finish("ignored");
    };
    result.then((v) => { if (v === "stop" && dlg.open) dlg.close(); });
  }
  if (!dlg.open) dlg.showModal();
  run();
  return result;
}

// ------------------------------------------------------------------ rename (TMM rename preview, many items) + undo
async function openRenameBatch(k, ids) {
  const dlg = $("#renameDlg");
  $("#renameBody").innerHTML = `<div class="pad"><h3 style="margin-top:0">改名預覽</h3><p class="empty">計算中…</p></div>`;
  dlg.showModal();
  let r;
  try { r = await api(`/api/${k}/rename-preview`, { method: "POST", body: { ids } }); } catch (e) { dlg.close(); return toast(e.message, true); }
  const changed = r.items.filter((x) => x.ops.length || x.dir_op), bad = r.items.filter((x) => x.error);
  const ok = changed.filter((x) => !x.error);
  const base = (p) => p.split(/[\\/]/).slice(-3).join("/");
  const draw = () => {
    const hide = $("#rHide") ? $("#rHide").checked : true;
    const list = r.items.filter((x) => !hide || x.ops.length || x.dir_op || x.error);
    $("#rList").innerHTML = list.length ? list.map((x) => `<div class="ritem ${x.error ? "bad" : ""}"><b>${esc(x.title)}</b>
      ${x.error ? `<div class="msgline">${esc(x.error)}</div>` : ""}
      ${x.dir_op ? `<div class="mono">📁 ${esc(x.dir_op[0])}<br>→ ${esc(x.dir_op[1])}</div>` : ""}
      ${x.ops.length ? `<table><tr><th>原檔名</th><th>新檔名</th></tr>${x.ops.map(([a, b]) => `<tr><td class="mono">${esc(base(a))}</td><td class="mono">${esc(base(b))}</td></tr>`).join("")}</table>`
        : x.dir_op || x.error ? "" : `<div class="hint">已符合規則，不用改</div>`}</div>`).join("") : `<p class="empty">全部都已符合改名規則。</p>`;
  };
  $("#renameBody").innerHTML = `<div class="pad"><div class="row"><h3 style="margin:0">改名預覽</h3><div class="spacer"></div>
      <label class="hint"><input type="checkbox" id="rHide" checked> 隱藏不用改的</label>
      <button class="ghost" onclick="this.closest('dialog').close()">✕</button></div>
    <p class="hint">${r.items.length} 項中 ${ok.length} 項會改名${bad.length ? `，<span class="warnc">${bad.length} 項有問題（會跳過）</span>` : ""}。改完可以「復原上次改名」。</p>
    <div id="rList" class="rlist"></div>
    <div class="actions dfoot"><button class="danger" id="rgo" ${ok.length ? "" : "disabled"}>確認改名 (${ok.length} 項)</button>
    <button onclick="this.closest('dialog').close()">取消</button></div></div>`;
  $("#rHide").onchange = draw;
  draw();
  $("#rgo").onclick = async () => {
    $("#rgo").disabled = true;
    try {
      const res = await api(`/api/${k}/rename-apply`, { method: "POST", body: { ids: ok.map((x) => x.id) } });
      toast(`改名完成：${res.renamed} 項${res.errors.length ? `，${res.errors.length} 項失敗：${res.errors[0]}` : ""}`, !!res.errors.length, ["復原", undoRename]);
    } catch (e) { toast(e.message, true); }
    dlg.close(); loadLibrary();
    if ($("#detail").open && openDetail.id) openDetail(openDetail.id, k);
  };
}
async function undoRename() {
  try {
    const h = await api("/api/rename/history");
    if (!h.available) return toast("沒有可以復原的改名");
    if (!confirmBox(`復原上次改名（${new Date(h.time * 1000).toLocaleString()}，${h.count} 個檔案／資料夾）？`)) return;
    const r = await api("/api/rename/undo", { method: "POST" });
    toast(`已復原 ${r.restored} 個${r.errors.length ? `，${r.errors.length} 個失敗` : ""}`, !!r.errors.length);
  } catch (e) { toast(e.message, true); }
  loadLibrary();
}

// ------------------------------------------------------------------ toolbar: scan, batch, more
$("#scanBtn").onclick = async () => {
  const kind = state.view === "shows" ? "tv" : state.view === "movies" ? "movie" : "all";
  const r = await api("/api/scan", { method: "POST", body: { kind } });
  toast(r.length ? "開始掃描" : "掃描已在進行中");
  pollTasks();
};
$("#scanMore").onclick = (e) => {
  const s = state.settings || {};
  const items = [];
  (s.movie_sources || []).forEach((src) => items.push([`電影：${src}`, () => scanOne("movie", src)]));
  (s.tv_sources || []).forEach((src) => items.push([`電視劇：${src}`, () => scanOne("tv", src)]));
  items.push(["—"], ["全部（電影＋電視劇）", async () => { await api("/api/scan", { method: "POST", body: { kind: "all" } }); toast("開始掃描"); pollTasks(); }]);
  openMenu(e.currentTarget, items);
};
async function scanOne(kind, source) {
  const r = await api("/api/scan", { method: "POST", body: { kind, source } });
  toast(r.length ? `開始掃描 ${source}` : "掃描已在進行中"); pollTasks();
}
$("#batchNew").onclick = async () => {
  const opts = await askOptions(kindApi(), `刮削所有未刮削的${kindApi() === "shows" ? "電視劇（已對到 TMDB 的只補新集數）" : "電影"}`);
  if (opts) startBatch({ only: "new", opts }, "已開始批次刮削");
};
$("#libMore").onclick = (e) => {
  const k = kindApi();
  openMenu(e.currentTarget, [
    ["重試「待確認」的項目（自動）", async () => { const o = await askOptions(k, "重試待確認"); if (o) startBatch({ only: "review", opts: o }, "已開始重試待確認"); }],
    ["逐一挑選「待確認」的項目", async () => {
      const ids = state.all.filter((it) => it.status === "review" && !it.ignored).map((it) => it.id);
      ids.length ? runSequence(ids) : toast("沒有待確認的項目");
    }],
    ["—"],
    ...(k === "movies" ? [["寫入所有電影集的 NFO／圖片", async () => { try { await api("/api/collections/write", { method: "POST", body: { ids: null } }); toast("已開始寫入電影集檔案"); pollTasks(); } catch (er) { toast(er.message, true); } }]] : []),
    ["讀取媒體資訊（新的或改過的檔案）", async () => { try { await api("/api/mediainfo", { method: "POST", body: { kind: k } }); toast("已開始讀取媒體資訊"); pollTasks(); } catch (er) { toast(er.message, true); } }],
    ["匯出目前清單 CSV", () => (location.href = `/api/${k}/export.csv?ids=${state.items.map((it) => it.id).join(",")}`)],
    ["復原上次改名", undoRename],
  ]);
};

// ------------------------------------------------------------------ tasks (+ TMM smart scrape: review items -> chooser)
let lastRunning = 0, pollH;
const seenDone = new Set();
async function pollTasks() {
  clearTimeout(pollH);
  let tasks = [];
  try { tasks = await api("/api/tasks"); } catch { /* server restarting */ }
  state.tasks = tasks;
  const running = tasks.filter((t) => t.status === "running");
  const strip = $("#taskStrip");
  strip.hidden = !running.length;
  strip.innerHTML = running.map(progHtml).join("");
  $("#taskBadge").hidden = !running.length; $("#taskBadge").textContent = running.length;
  if (state.view === "tasks") renderTasks();
  if (lastRunning && running.length < lastRunning && (state.view === "movies" || state.view === "shows")) loadLibrary();
  for (const t of tasks) {
    if (t.status !== "running" && !seenDone.has(t.id)) {
      seenDone.add(t.id);
      const ids = (t.result && t.result.review_ids) || [];
      if (lastRunning && ids.length) smartNotice(t, ids);
    }
  }
  lastRunning = running.length;
  pollH = setTimeout(pollTasks, running.length ? 1500 : 8000);
}
function smartNotice(t, ids) {
  const n = $("#notice"), kind = t.result.kind;
  n.innerHTML = `<b>${esc(t.name)} 完成</b>：${ids.length} 項需要你挑選正確的結果（分數不夠或兩筆同分）
    <button class="primary" id="nGo">逐一挑選</button><button class="ghost" id="nX">稍後</button>`;
  n.hidden = false;
  $("#nX").onclick = () => (n.hidden = true);
  $("#nGo").onclick = () => { n.hidden = true; if (state.view !== kind) setView(kind); runSequence(ids, kind); };
}
function progHtml(t) {
  const pct = t.total ? Math.round((t.done / t.total) * 100) : 0;
  return `<div class="prog"><b>${esc(t.name)}</b><div class="bar"><i style="width:${t.total ? pct : 30}%"></i></div>
    <span>${t.done}${t.total ? "/" + t.total : ""}</span><span class="msg">${esc(t.message)}</span>
    ${t.status === "running" ? `<button class="ghost" onclick="cancelTask(${t.id})">停止</button>` : ""}</div>`;
}
window.cancelTask = async (id) => { await api(`/api/tasks/${id}/cancel`, { method: "POST" }); pollTasks(); };
function renderTasks() {
  const tasks = state.tasks || [];
  $("#taskList").innerHTML = tasks.length ? tasks.map((t) => `<div class="task">
    <div class="h">${progHtml(t)}<span class="badge st-${t.status === "done" ? "scraped" : t.status === "running" ? "new" : "error"}" style="position:static">${t.status}</span></div>
    ${t.result ? `<div class="mono" style="color:var(--muted)">${esc(JSON.stringify({ ...t.result, review_ids: undefined }))}</div>` : ""}
    ${t.result && (t.result.review_ids || []).length ? `<button class="ghost" data-rv="${t.id}">逐一挑選 ${t.result.review_ids.length} 項待確認</button>` : ""}
    ${t.errors.length ? `<details><summary>${t.errors.length} 項需處理</summary>${t.errors.map((e) => `<div>${esc(e)}</div>`).join("")}</details>` : ""}
  </div>`).join("") : `<p class="empty">目前沒有任務</p>`;
  $$("[data-rv]").forEach((b) => (b.onclick = () => { const t = tasks.find((x) => x.id === +b.dataset.rv); setView(t.result.kind); runSequence(t.result.review_ids, t.result.kind); }));
}

// ------------------------------------------------------------------ settings
const COUNTRIES = [["TW", "台灣"], ["US", "美國"], ["JP", "日本"], ["HK", "香港"], ["CN", "中國"], ["KR", "韓國"], ["GB", "英國"], ["DE", "德國"]];
const IMG_SIZES = [["original", "原始尺寸（最大）"], ["w1280", "w1280"], ["w780", "w780"], ["w500", "w500（最省空間）"]];
const ART_LANGS = [["", "跟刮削語言相同"], ["zh", "中文"], ["en", "English"], ["ja", "日本語"], ["ko", "한국어"]];
const MOVIE_TOKENS = [["title", "片名"], ["originalTitle", "原文片名"], ["year", "年份"], ["edition", "版本（導演版等）"],
  ["videoFormat", "解析度 1080p"], ["videoCodec", "視訊編碼"], ["audioCodec", "音訊 DTS"], ["audioChannels", "聲道 6ch"],
  ["certification", "分級"], ["collection", "電影集"], ["genre", "第一個類型"], ["decade", "年代 2010s"], ["title;first", "片名首字"],
  ["imdb", "IMDb 編號"], ["tmdb", "TMDB 編號"]];
const EP_TOKENS = [["showTitle", "劇名"], ["title", "單集標題"], ["seasonNr", "季 1"], ["seasonNr2", "季 01"],
  ["episodeNr", "集 1"], ["episodeNr2", "集 01"], ["showYear", "首播年份"], ["airedDate", "播出日"], ["showOriginalTitle", "原文劇名"]];
const SHOW_TOKENS = [["showTitle", "劇名"], ["showYear", "首播年份"], ["showOriginalTitle", "原文劇名"], ["showTitle;first", "劇名首字"], ["showTmdb", "TMDB 編號"]];
const SEASON_TOKENS = [["seasonNr", "季 1"], ["seasonNr2", "季 01"], ["showTitle", "劇名"]];
const RENAME_HELP = `點下面的按鈕把欄位插到游標處，其他文字原樣保留。` +
  `寫成 \${ - ,edition,} 代表「有版本才加上『 - 版本』，沒有就整段省略」，避免留下多餘的 - 或空括號。`;
// [key, label, type, hint, extra]
const FIELDS = [
  ["h", "TMDB"],
  ["tmdb_key", "API Key", "password", "v3 API Key 或 v4 Read Access Token（themoviedb.org → 設定 → API）"],
  ["language", "刮削語言", "select", "", LANGS],
  ["fallback_language", "備用語言", "select", "簡介是空的、或單集標題只有「第 5 集」時，改用這個語言的內容（TMM 的語言備援）", [["", "不使用"], ...LANGS]],
  ["certification_country", "分級國家", "select", "", COUNTRIES],
  ["genre_language", "NFO 類型語言", "select", "TMM nfoLanguage：類型 (genre) 用哪個語言寫進 NFO", [["", "跟刮削語言相同"], ...LANGS]],
  ["create_outline", "寫入大綱 (outline)", "bool", "用簡介當 NFO 的 <outline>（TMM createOutline）"],
  ["certification_style", "分級寫法", "select", "TMM certificationStyle。大：US:PG-13 / US:Rated PG-13（Kodi 皮膚用字串比對，最好讀）", [["LARGE", "大：US:PG-13 / US:Rated PG-13"], ["MEDIUM", "中：US: PG-13"], ["SHORT", "短：PG-13"]]],
  ["movieset_data_folder", "電影集資料夾", "dir", "TMM movieSetDataFolder。設了：電影集的 NFO 和圖片寫到「資料夾/電影集名/」（Kodi 格式）；留空：圖片寫成 movieset-poster.jpg 放進各部電影的資料夾，不寫 NFO"],
  ["h", "圖片"],
  ["art_language", "圖片語言", "select", "海報、標誌優先用這個語言（TMM imageScraperLanguages）", ART_LANGS],
  ["fanart_without_text", "背景圖優先無文字", "bool", "TMM「偏好沒有文字的背景圖」"],
  ["image_size", "下載圖片尺寸", "select", "", IMG_SIZES],
  ["fanart_key", "fanart.tv 金鑰", "password", "選填。橫幅、透明圖、光碟圖、角色圖、季橫幅只有 fanart.tv 有（fanart.tv → 個人資料 → API Key）"],
  ["h", "AI 搜尋輔助（選填）"],
  ["llm_enabled", "啟用", "bool", "啟用下面兩種 AI 功能（搜尋視窗的「AI 協助搜尋」與「AI 刮削」）；檔名和路徑會送到下面的服務"],
  ["llm_agent", "讓 AI 上網查資料", "bool", "兩個 AI 功能都靠上網查證：協助搜尋找 TMDB 候選（含特別篇集）、AI 刮削產完整草稿。關掉的話兩個按鈕都不會動作"],
  ["llm_search_provider", "網路搜尋服務", "select", "AI 上網用的搜尋引擎。免金鑰那個直接可用；Brave、Tavily 要填金鑰；SearXNG 填自架網址", [["free", "免金鑰（Bing／DuckDuckGo）"], ["brave", "Brave Search"], ["tavily", "Tavily"], ["searxng", "SearXNG（自架）"]]],
  ["llm_search_key", "搜尋服務金鑰", "password", "只有 Brave、Tavily 需要"],
  ["llm_search_url", "SearXNG 網址", "text", "例：http://localhost:8080（要開啟 JSON 輸出）"],
  ["llm_cfg", "服務與模型", "llm", ""],
  ["llm_timeout", "逾時（秒）", "number", "推理型模型會想幾秒到十幾秒，建議 60"],
  ["h", "預設刮削項目（刮削時的選項視窗會先勾這些，TMM「刮削以下項目」）"],
  ["movie_fields", "電影資料", "checks", "", "fields.movies"],
  ["movie_art", "電影圖片", "checks", "", "art.movies"],
  ["show_fields", "劇集資料", "checks", "", "fields.shows"],
  ["show_art", "劇集圖片", "checks", "", "art.shows"],
  ["episode_fields", "單集資料", "checks", "", "fields.episodes"],
  ["h", "自動配對"],
  ["scraper_threshold", "配對門檻", "range", "最佳候選分數低於此值就標成「待確認」，不自動寫入（TMM 預設 0.75）；兩筆同分也會待確認"],
  ["concurrency", "同時請求數", "select", "太高可能被 TMDB 限流", [1, 2, 3, 4, 6, 8].map((n) => [n, String(n)])],
  ["h", "資料來源"],
  ["movie_sources", "電影來源", "dirs", "按「瀏覽…」從容器看得到的資料夾挑選"],
  ["tv_sources", "電視劇來源", "dirs"],
  ["movie_skip", "電影略過資料夾", "tags", "資料夾名稱完全相同就略過"],
  ["tv_skip", "電視劇略過資料夾", "tags"],
  ["video_ext", "影片副檔名", "tags", "含點，例如 .mkv"],
  ["bad_words", "badWord 正則", "regex", "一行一條，解析片名前會先移除符合的部分"],
  ["h", "電影改名（會先給你預覽，改完可以復原）"],
  ["movie_rename_path_enabled", "改電影資料夾名", "bool", "TMM：新資料夾放在資料來源底下（資料來源/資料夾格式）"],
  ["movie_rename_path", "電影資料夾格式", "template", RENAME_HELP, { kind: "movie", tokens: MOVIE_TOKENS }],
  ["movie_rename_file_enabled", "改電影檔名", "bool", "關掉就只改資料夾，不動檔名"],
  ["movie_rename_file", "電影檔名格式", "template", "", { kind: "movie", tokens: MOVIE_TOKENS }],
  ["h", "電視劇改名"],
  ["tv_rename_show_folder_enabled", "改劇集資料夾名", "bool", "TMM：資料來源/劇集資料夾格式"],
  ["tv_rename_show_folder", "劇集資料夾格式", "template", "", { kind: "show", tokens: SHOW_TOKENS }],
  ["tv_rename_season_folder_enabled", "整理到季資料夾", "bool", "每集搬進「Season 1」這類資料夾"],
  ["tv_rename_season_folder", "季資料夾格式", "template", "", { kind: "season", tokens: SEASON_TOKENS }],
  ["tv_special_season_name", "第 0 季叫 Specials", "bool"],
  ["episode_rename_file_enabled", "改單集檔名", "bool"],
  ["episode_rename_file", "單集檔名格式", "template", "", { kind: "episode", tokens: EP_TOKENS }],
  ["multi_episode_style", "一個檔案多集", "select", "例如 S01E01E02 這種檔案的命名", [["REPEAT", "重複：S01E01 S01E02"], ["EXTEND", "延伸：S01E01E02"], ["RANGE", "範圍：S01E01-E02"]]],
  ["h", "改名字元處理"],
  ["rename_colon", "冒號換成", "text", "檔名不能有冒號；TMM 預設「-」（A: B → A - B），空白 = 拿掉"],
  ["rename_first_char", "首字為數字時", "text", "${title;first} 遇到數字開頭時用這個字（TMM 預設 #）"],
  ["rename_space", "空白換成", "text", "空白 = 保留空白；例如填 _ 或 ."],
  ["rename_ascii", "轉成 ASCII", "bool", "把重音字母等轉成英文字母（中文會被移除，一般不要開）"],
];

function fieldHtml([k, label, type, hint, extra], v) {
  let input;
  if (type === "select") {
    const opts = extra.some(([o]) => String(o) === String(v)) ? extra : [[v, String(v)], ...extra]; // keep unknown imported values
    input = `<select name="${k}">${opts.map(([o, l]) => `<option value="${esc(o)}" ${String(o) === String(v) ? "selected" : ""}>${esc(l)}</option>`).join("")}</select>`;
  } else if (type === "range") {
    input = `<div class="row"><input type="range" name="${k}" min="0.5" max="1" step="0.01" value="${esc(v)}" style="flex:1">
      <b class="rv" style="width:42px;text-align:right">${(+v).toFixed(2)}</b></div>`;
  } else if (type === "bool") {
    input = `<label class="switch"><input type="checkbox" name="${k}" ${v ? "checked" : ""}><span></span></label>`;
  } else if (type === "dirs") {
    input = `<div class="dirlist" data-k="${k}">${(v || []).map((p) => dirRow(p)).join("")}</div>
      <div class="row"><button type="button" class="browse" data-k="${k}">瀏覽…</button></div>`;
  } else if (type === "dir") {
    input = `<div class="row"><input type="text" name="${k}" value="${esc(v || "")}" placeholder="（留空 = 不使用）" style="flex:1"><button type="button" class="browse1" data-k="${k}">瀏覽…</button></div>`;
  } else if (type === "tags") {
    input = `<div class="tags edit" data-k="${k}">${(v || []).map(tagHtml).join("")}
      <input class="tagin" placeholder="輸入後按 Enter"></div>`;
  } else if (type === "llm") {
    input = `<div class="llmbox">
      <div class="row"><label class="hint" style="flex:none">啟用模型</label><select id="llmActive" title="目前啟用的供應商／模型（全站共用，儲存後自動切到新模型）" style="flex:1"></select></div>
      <div class="row"><select id="llmProv"></select><span class="hint">選擇範本後填金鑰</span></div>
      <div class="row" id="llmUrlRow"><input type="text" id="llmUrl" placeholder="服務網址（OpenAI 相容，會呼叫 /chat/completions 與 /models）" spellcheck="false" style="flex:1"></div>
      <div class="hint" id="llmFixedUrl" hidden></div>
      <div class="row"><input type="password" id="llmKey" placeholder="API 金鑰" autocomplete="off" style="flex:1"></div>
      <div class="row"><input type="text" id="llmModelFilter" placeholder="🔎 篩選模型清單…" style="flex:1"></div>
      <div class="row"><button type="button" id="llmLoad" title="用這把金鑰向服務查有哪些可以用的模型">⇩ 自動偵測模型 (Auto-fill)</button>
        <button type="button" class="primary" id="llmSave">儲存並啟用</button></div>
      <div class="llmlist" id="llmModelList"><p class="hint">請先填 API Key 並點擊自動偵測</p></div>
      <div class="hint" id="llmNote"></div></div>`;
  } else if (type === "regex") {
    input = `<textarea name="${k}" spellcheck="false">${esc((v || []).join("\n"))}</textarea>`;
  } else if (type === "checks") {
    const [g, kk] = extra.split("."), list = (state.opts || { fields: {}, art: {} })[g][kk] || [];
    input = `<div class="checks" data-k="${k}">${list.map(([key, l]) => `<label><input type="checkbox" value="${key}" ${(v || []).includes(key) ? "checked" : ""}> ${esc(l)}</label>`).join("")}</div>`;
  } else if (type === "template") {
    input = `<input type="text" name="${k}" value="${esc(v)}" spellcheck="false" data-kind="${extra.kind}">
      <div class="tokens">${extra.tokens.map(([t, l]) => `<button type="button" data-t="${t}" title="插入 \${${t}}">＋${l}</button>`).join("")}</div>
      <div class="hint pv" data-for="${k}">改名後範例：…</div>`;
  } else {
    input = `<input type="${type}" name="${k}" value="${esc(v)}" ${type === "password" ? 'placeholder="尚未設定" autocomplete="off"' : ""}>`;
  }
  return `<label>${label}</label><div>${input}</div>${hint ? `<div class="hint">${esc(hint)}</div>` : ""}`;
}
const dirRow = (p) => `<div class="dirrow"><span class="mono">${esc(p)}</span><button type="button" class="ghost rm" title="移除">✕</button></div>`;
const tagHtml = (t) => `<span class="tag" data-v="${esc(t)}">${esc(t)}<i title="移除">✕</i></span>`;

async function loadSettings() {
  await scrapeCatalog().catch(() => {});
  const s = (state.settings = await api("/api/settings"));
  const llmProviders = await api("/api/llm/providers").catch(() => []);
  const f = $("#settingsForm");
  const LP = window.I18N ? I18N.pref() : "auto";
  const langRow = window.I18N ? `<h3>介面語言</h3><label>介面語言</label><div><select id="uiLang">
      <option value="auto" ${LP === "auto" ? "selected" : ""}>跟隨系統語言</option>
      ${I18N.LANGS.map(([c, n]) => `<option value="${c}" ${LP === c ? "selected" : ""}>${n}</option>`).join("")}</select></div>
      <div class="hint">切換後會重新載入頁面</div>` : "";
  const tmdbAlert = tmdbMissing() ? `<div class="tmdb-alert">⚠ 尚未設定 TMDB API Key：沒有金鑰就無法搜尋與刮削。請在下方「API Key」欄位貼上金鑰並儲存（themoviedb.org → 設定 → API）。</div>` : "";
  f.innerHTML = langRow + tmdbAlert + FIELDS.map((d) => (d[0] === "h" ? `<h3>${d[1]}</h3>` : fieldHtml(d, s[d[0]]))).join("") +
    `<div class="bar"><button class="primary" type="submit">儲存</button>
    <button type="button" id="testKey">測試 TMDB</button>
    <button type="button" id="testLlm">測試 AI</button>
    <button type="button" id="importTmm" ${s.tmm_import_available ? "" : "disabled"} title="${esc(s.tmm_import_dir)}">從 TMM 匯入設定</button></div>`;

  wireLlm(f, s, llmProviders);
  if ($("#uiLang")) $("#uiLang").onchange = (e) => I18N.set(e.target.value);
  $$("input[type=range]", f).forEach((r) => (r.oninput =() => ($(".rv", r.parentNode).textContent = (+r.value).toFixed(2))));
  f.onclick = (e) => {
    const rm = e.target.closest(".dirrow .rm"); if (rm) rm.parentNode.remove();
    const tg = e.target.closest(".tag i"); if (tg) tg.parentNode.remove();
    const br = e.target.closest(".browse");
    if (br) pickDir().then((p) => {
      if (!p) return;
      const list = $(`.dirlist[data-k="${br.dataset.k}"]`, f);
      if ($$(".mono", list).some((x) => x.textContent === p)) return toast("已經在清單裡了");
      list.insertAdjacentHTML("beforeend", dirRow(p));
    });
    const b1 = e.target.closest(".browse1");
    if (b1) pickDir().then((p) => { if (p) f.elements[b1.dataset.k].value = p; });
    const tok = e.target.closest(".tokens button");
    if (tok) {
      const inp = tok.closest("div").parentNode.querySelector("input[type=text]");
      const at = inp.selectionStart ?? inp.value.length;
      inp.value = inp.value.slice(0, at) + "${" + tok.dataset.t + "}" + inp.value.slice(inp.selectionEnd ?? at);
      inp.focus(); preview(inp);
    }
  };
  $$(".tagin", f).forEach((inp) => (inp.onkeydown = (e) => {
    if (e.key !== "Enter") return;
    e.preventDefault();
    const v = inp.value.trim(); if (!v) return;
    if (!$$(".tag", inp.parentNode).some((t) => t.dataset.v === v)) inp.insertAdjacentHTML("beforebegin", tagHtml(v));
    inp.value = "";
  }));
  const SAMPLE = { movie: "以《全面啟動》1080p DTS 為例", episode: "以《灌籃高手》第 1 季第 1 集為例", show: "以《灌籃高手》1993 為例", season: "以第 1 季為例" };
  const preview = async (inp) => {
    const pv = $(`.pv[data-for="${inp.name}"]`, f);
    try {
      const r = await api("/api/settings/rename-sample", { method: "POST", body: { template: inp.value, kind: inp.dataset.kind } });
      pv.textContent = "改名後範例：" + (r.result || "（空白）") + "  ← " + SAMPLE[inp.dataset.kind];
    } catch (e) { pv.textContent = "預覽失敗：" + e.message; }
  };
  $$("input[data-kind]", f).forEach((inp) => { inp.oninput = () => preview(inp); preview(inp); });

  f.onsubmit = async (e) => {
    e.preventDefault();
    const body = {};
    for (const [k, , type] of FIELDS) {
      if (k === "h") continue;
      if (type === "llm") { Object.assign(body, f._llm.collect()); continue; }
      if (type === "dirs") body[k] = $$(`.dirlist[data-k="${k}"] .mono`, f).map((x) => x.textContent);
      else if (type === "tags") body[k] = $$(`.tags[data-k="${k}"] .tag`, f).map((x) => x.dataset.v);
      else if (type === "checks") body[k] = $$(`.checks[data-k="${k}"] input:checked`, f).map((x) => x.value);
      else if (type === "regex") body[k] = f.elements[k].value.split("\n").map((x) => x.trim()).filter(Boolean);
      else if (type === "bool") body[k] = f.elements[k].checked;
      else if (type === "range" || k === "concurrency" || k === "llm_timeout") body[k] = +f.elements[k].value;
      else body[k] = f.elements[k].value;
    }
    try { state.settings = await api("/api/settings", { method: "PUT", body }); state.opts = null; syncTmdbWarn(); toast("已儲存"); loadSettings(); } catch (err) { toast(err.message, true); }
  };
  $("#testKey").onclick = async () => {
    const typed = f.elements.tmdb_key.value;
    try {
      const r = await api("/api/settings/test-tmdb", { method: "POST", body: { key: typed.startsWith("•") ? "" : typed } });
      toast(`TMDB 連線成功：${r.sample}`);
    } catch (e) { toast(e.message, true); }
  };
  $("#testLlm").onclick = async () => {
    toast("測試中…");
    try {
      const r = await api("/api/settings/test-llm", { method: "POST", body: f._llm.test() });
      toast(`AI 連線成功：${r.reply}`);
    } catch (e) { toast(e.message, true); }
  };
  $("#importTmm").onclick = async () => {
    if (!confirmBox("用 TMM 的 movies.json / tvShows.json 覆蓋目前的來源、改名、刮削項目等設定？")) return;
    try { const r = await api("/api/settings/import-tmm", { method: "POST" }); toast("已匯入：" + r.imported.join(", ")); state.opts = null; syncTmdbWarn(); loadSettings(); } catch (e) { toast(e.message, true); }
  };
}

// ---- AI provider block (docgraphical logic, tmm-web CSS):
// presets -> (Cloud: fixed endpoint / Local: editable URL) -> Auto-fill models
// -> pick ONE model -> Save & Activate (server-side current). Saved list:
// test / delete. Active selector mirrors server truth.
function wireLlm(f, s, data) {
  const presets = (data && data.presets) || [];
  const saved0 = (data && data.providers) || [];
  const cur0 = (data && data.current) || {};
  let fetched = [];
  let picked = "";
  const sel = $("#llmProv"), act = $("#llmActive"), listBox = $("#llmModelList");
  const presetOf = () => presets.find((p) => p.id === sel.value) || presets[0] || { id: "custom", name: "自訂", base_url: "" };
  // Active = 唯一日常入口 (optgroup 分組, 照 docgraphical loadProvActiveModel)。
  // 已儲存供應商不再額外列一塊清單 — 同供應商重存即覆蓋只留一個模型, 列著也沒意義。
  const renderActive = (providers, current) => {
    act.innerHTML = "";
    for (const p of providers) {
      const g = document.createElement("optgroup");
      g.label = (p.available === false ? "⚠ " : "") + (p.label || p.id);
      for (const m of (p.models || [])) {
        const o = document.createElement("option");
        o.value = `${p.id}:${m}`;
        o.textContent = m;
        g.appendChild(o);
      }
      act.appendChild(g);
    }
    if (!act.querySelector("option")) act.innerHTML = `<option value="">（尚未設定供應商）</option>`;
    const want = current.provider && current.model ? `${current.provider}:${current.model}` : "";
    if (want && [...act.querySelectorAll("option")].some((o) => o.value === want)) act.value = want;
    else if (saved0.length) { /* 保持首選, 與 server current 對齊由後端決定 */ }
  };
  const refreshActive = async () => {
    const d = await api("/api/llm/providers").catch(() => null);
    if (d) renderActive(d.providers || [], d.current || {});
  };
  const renderModels = () => {
    const q = ($("#llmModelFilter").value || "").toLowerCase();
    const show = fetched.filter((m) => !q || m.toLowerCase().includes(q)).slice(0, 300);
    listBox.innerHTML = show.length
      ? show.map((m) => `<label class="llmmi"><input type="radio" name="llmPick" value="${esc(m)}" ${m === picked ? "checked" : ""}> ${esc(m)}</label>`).join("")
      : `<p class="hint">請先填 API Key 並點擊自動偵測</p>`;
    $$("input[name=llmPick]", listBox).forEach((r) => (r.onchange = () => (picked = r.value)));
  };
  const applyPreset = () => {
    const p = presetOf();
    const saved = saved0.find((x) => x.id === p.id);
    $("#llmUrl").value = (saved && saved.base) || p.base_url || "";
    $("#llmKey").value = "";
    $("#llmKey").placeholder = saved ? "（已儲存，留空保留）" : (p.keyMode === "require" ? "API 金鑰 *" : "API 金鑰（可選/留空）");
    const fixed = p.urlMode === "fixed";
    $("#llmUrlRow").style.display = fixed ? "none" : "";
    const fu = $("#llmFixedUrl");
    fu.hidden = !fixed;
    if (fixed) fu.innerHTML = `🌐 官方端點：<code>${esc(p.base_url)}</code>`;
    fetched = []; picked = (saved && saved.models && saved.models[0]) || p.model || "";
    if (picked) fetched = [picked];
    renderModels();
  };
  const grp = (label) => `<optgroup label="${esc(label)}">`;
  sel.innerHTML = `${grp("🌐 常見雲端服務商 (僅需 API Key)")}${presets.filter((p) => p.category === "Cloud").map((p) => `<option value="${esc(p.id)}">${esc(p.name)}</option>`).join("")}</optgroup>` +
    `${grp("🖥️ 本地與自建 (需指定 Base URL)")}${presets.filter((p) => p.category !== "Cloud").map((p) => `<option value="${esc(p.id)}">${esc(p.name)}</option>`).join("")}</optgroup>`;
  const curPreset = presets.find((p) => p.id === cur0.provider);
  if (curPreset) sel.value = curPreset.id;
  sel.onchange = applyPreset;
  applyPreset();
  renderActive(saved0, cur0);
  refreshActive();
  act.onchange = async () => {
    const [provider, model] = act.value.split(/:(.*)/s).filter((x, i) => i < 2);
    if (!provider) return;
    try { await api("/api/llm/active", { method: "POST", body: { provider, model } }); toast(`已啟用 ${provider} / ${model}`); }
    catch (e) { toast(e.message, true); }
  };
  $("#llmModelFilter").oninput = renderModels;
  $("#llmLoad").onclick = async () => {
    const base = $("#llmUrl").value.trim() || presetOf().base_url;
    if (!base) { $("#llmNote").textContent = "❌ Base URL 不可為空"; return; }
    $("#llmNote").textContent = "…偵測中";
    try {
      const r = await api("/api/llm/providers/models", { method: "POST", body: { base, key: $("#llmKey").value } });
      fetched = r.models || [];
      if (!picked || !fetched.includes(picked)) picked = fetched[0] || "";
      renderModels();
      $("#llmNote").textContent = fetched.length ? `✅ 已取得 ${fetched.length} 個可用模型，勾選一個再儲存（只會收錄勾選的那一個）` : "❌ 沒有模型（服務可能不提供清單，請確認網址與金鑰）";
    } catch (e) { $("#llmNote").textContent = `❌ ${e.message}`; }
  };
  $("#llmSave").onclick = async () => {
    const p = presetOf();
    const base = $("#llmUrl").value.trim() || p.base_url;
    if (!base) { $("#llmNote").textContent = "❌ Base URL 不可為空"; return; }
    if (!picked) { $("#llmNote").textContent = "❌ 請先自動偵測並勾選一個模型"; return; }
    try {
      const r = await api("/api/llm/providers", { method: "POST",
        body: { label: p.name, base, key: $("#llmKey").value, models: [picked] } });
      await api("/api/llm/active", { method: "POST", body: { provider: r.provider.id, model: picked } }).catch(() => {});
      try { localStorage.setItem("tmmweb-llm-model", JSON.stringify({ provider: r.provider.id, model: picked })); } catch (e) {}
      toast(`✅ 已儲存並啟用 ${r.provider.id} → ${picked}`);
      refreshActive();
    } catch (e) { $("#llmNote").textContent = `❌ ${e.message}`; }
  };
  f._llm = {
    collect: () => ({}),  // providers/active persist immediately via their own APIs
    test: () => {
      const d = (rResolvedCache || {});
      return { provider: d.provider || cur0.provider || sel.value, base_url: d.base || presetOf().base_url,
               model: d.model || picked || presetOf().model, key: "" };
    },
  };
  let rResolvedCache = (data && data.resolved) || null;
  api("/api/llm/providers").then((d) => { rResolvedCache = d.resolved || rResolvedCache; }).catch(() => {});
}

// Folder picker over the container's mounted folders. Resolves to the chosen path or null.
function pickDir() {
  const dlg = $("#dirDlg");
  return new Promise((resolve) => {
    let cur = "";
    const go = async (path) => {
      let r;
      try { r = await api(`/api/fs/dirs?${new URLSearchParams({ path })}`); } catch (e) { return toast(e.message, true); }
      cur = r.path;
      $("#dirBody").innerHTML = `<div class="pad">
        <h3 style="margin-top:0">選擇資料夾</h3>
        <div class="row" style="margin-bottom:10px"><span class="mono" style="flex:1">${esc(cur || "（容器掛載的根目錄）")}</span></div>
        <div class="dirpick">
          ${r.parent !== null ? `<div class="dp up" data-p="${esc(r.parent)}">⬆ 上一層</div>` : ""}
          ${r.dirs.map((d) => `<div class="dp" data-p="${esc(d.path)}">📁 ${esc(d.name)}</div>`).join("") || `<p class="empty">沒有子資料夾</p>`}
        </div>
        <div class="actions dfoot"><button class="primary" id="dpOk" ${cur ? "" : "disabled"}>選擇這個資料夾</button>
          <button id="dpCancel">取消</button></div></div>`;
      $$("#dirBody .dp").forEach((el) => (el.onclick = () => go(el.dataset.p)));
      $("#dpOk").onclick = () => { dlg.onclose = null; dlg.close(); resolve(cur); };
      $("#dpCancel").onclick = () => dlg.close();
    };
    dlg.onclose = () => resolve(null);
    go("");
    dlg.showModal();
  });
}

// keep the frozen filter bar exactly under the (sticky) top bar, whatever its height
const ro = new ResizeObserver(() => {
  document.documentElement.style.setProperty("--toph", $(".top").offsetHeight + "px");
  document.documentElement.style.setProperty("--libh", $(".libhead").offsetHeight + "px"); // list header sticks below it
});
ro.observe($(".top")); ro.observe($(".libhead"));

// saved view state lives in the settings -> load them before the first library render
api("/api/settings").then((s) => { state.settings = s; syncTmdbWarn(); }).catch(() => {}).finally(() => { setView("movies"); pollTasks(); checkForUpdateBanner(); });
