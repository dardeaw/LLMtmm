"use strict";
// UI language. The app's source text is Traditional Chinese; other languages are applied by translating the DOM in place
// from a per-language dictionary (static/i18n/<lang>.json: source fragment -> translation). Setting: localStorage
// "tmmweb_lang" = auto | zh-Hant | zh-Hans | en | ja | ko | es | fr | de ("auto" follows the browser/system language).
(function () {
  const LANGS = [["zh-Hant", "繁體中文"], ["zh-Hans", "简体中文"], ["en", "English"], ["ja", "日本語"],
    ["ko", "한국어"], ["es", "Español"], ["fr", "Français"], ["de", "Deutsch"]];
  const store = (k, v) => { try { return v === undefined ? localStorage.getItem(k) : localStorage.setItem(k, v); } catch (e) { return null; } };
  function detect() {
    for (const l of (navigator.languages && navigator.languages.length ? navigator.languages : [navigator.language || "en"])) {
      const x = String(l).toLowerCase();
      if (/^zh(-(tw|hk|mo|hant)|$)/.test(x) && !/hans|cn|sg/.test(x)) return "zh-Hant";
      if (x.startsWith("zh")) return "zh-Hans";
      for (const c of ["ja", "ko", "es", "fr", "de", "en"]) if (x === c || x.startsWith(c + "-")) return c;
    }
    return "en";
  }
  const pref = () => { const v = store("tmmweb_lang"); return LANGS.some(([c]) => c === v) ? v : "auto"; };
  const lang = pref() === "auto" ? detect() : pref();
  const I = { LANGS, lang, pref, detect, current: lang,
    set(v) { store("tmmweb_lang", v); location.reload(); }, tr: (s) => s };
  window.I18N = I;
  document.documentElement.lang = lang === "zh-Hant" ? "zh-Hant" : lang;
  if (lang === "zh-Hant") return;

  const SPACED = !["zh-Hans", "ja"].includes(lang);
  document.documentElement.classList.add("i18n-wait");
  const done = () => document.documentElement.classList.remove("i18n-wait");
  const CJK = /[㐀-鿿]/;                       // Chinese letters only (full-width punctuation is not "text")
  const OPEN_END = /[：:「《（(\s]$/, OPEN_START = /^[」》）)：:、，。\s]/;  // dynamic data (a title, a path) may follow / precede these
  let re = null, dict = null;

  // Translate one string. Every Chinese fragment must be a known key, except dynamic data (titles, names...) sitting
  // BETWEEN two known fragments; otherwise the string is user data and is left untouched.
  function tr(s) {
    if (!dict || !s || !CJK.test(s)) return s;
    if (dict[s] !== undefined) return dict[s];
    const m = [];
    for (const x of s.matchAll(re)) m.push([x.index, x[0]]);
    if (!m.length) return s;
    let out = "", pos = 0;
    for (let i = 0; i < m.length; i++) {
      const [at, key] = m[i];
      const gap = s.slice(pos, at);
      if (i === 0 && CJK.test(gap) && !OPEN_START.test(key)) return s;   // leading Chinese that is not a known fragment
      let piece = dict[key];
      // two translated fragments that were adjacent in Chinese (no space needed there) need a space in Latin-script languages
      if (SPACED && gap === "" && /[A-Za-z0-9)À-ɏ.!?]$/.test(out) && /^[A-Za-z(À-ɏ]/.test(piece)) piece = " " + piece;
      out += gap + piece; pos = at + key.length;
    }
    if (CJK.test(s.slice(pos)) && !OPEN_END.test(m[m.length - 1][1])) return s;  // trailing unknown Chinese
    return out;
  }
  I.tr = tr;

  const SKIP = new Set(["SCRIPT", "STYLE", "TEXTAREA", "INPUT", "CODE", "PRE"]);
  const ATTRS = ["title", "placeholder", "aria-label", "alt"];
  const skipEl = (el) => !el || SKIP.has(el.tagName) || (el.closest && el.closest(".mono,[data-notr]"));
  function node(n) {
    if (n.nodeType === 3) {
      const p = n.parentNode; if (!p || skipEl(p)) return;
      const t = n.nodeValue, r = tr(t); if (r !== t) n.nodeValue = r;
    } else if (n.nodeType === 1) {
      if (SKIP.has(n.tagName) && n.tagName !== "INPUT" && n.tagName !== "TEXTAREA") return;
      attrs(n);
      for (let c = n.firstChild; c; c = c.nextSibling) node(c);
    }
  }
  function attrs(el) {
    for (const a of ATTRS) { const v = el.getAttribute && el.getAttribute(a); if (v && CJK.test(v)) { const r = tr(v); if (r !== v) el.setAttribute(a, r); } }
  }
  function start() {
    node(document.body); document.title = tr(document.title);
    new MutationObserver((ms) => {
      for (const m of ms) {
        if (m.type === "characterData") node(m.target);
        else if (m.type === "attributes") attrs(m.target);
        else m.addedNodes.forEach(node);
      }
    }).observe(document.body, { childList: true, subtree: true, characterData: true, attributes: true, attributeFilter: ATTRS });
    for (const f of ["alert", "confirm", "prompt"]) {
      const o = window[f].bind(window);
      window[f] = (msg, ...rest) => o(tr(String(msg ?? "")), ...rest);
    }
  }

  fetch(`/static/i18n/${lang}.json`).then((r) => r.json()).then((d) => {
    dict = d;
    const keys = Object.keys(d).filter((k) => k && CJK.test(k) && typeof d[k] === "string").sort((a, b) => b.length - a.length);
    re = new RegExp(keys.map((k) => k.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("|"), "g");
    const go = () => { start(); done(); };
    document.readyState === "loading" ? document.addEventListener("DOMContentLoaded", go) : go();
  }).catch(done);
})();
