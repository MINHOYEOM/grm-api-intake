// site-promo.js 를 최소 DOM 대역 위에서 돌려 결과를 JSON 으로 낸다(test_render.py WebSitePromoTest 전용).
// 사용: node promo_harness.js <ko|en> <지금 ISO 시각> <localStorage JSON> [pathname]
"use strict";
const fs = require("fs"), path = require("path");
const [lang, nowIso, storeJson, pathname] = process.argv.slice(2);
const assets = path.join(__dirname, "..", "assets");
const cfg = JSON.parse(fs.readFileSync(path.join(assets, "site-promo.json"), "utf8"));
const code = fs.readFileSync(path.join(assets, "site-promo.js"), "utf8");
const realNow = new Date(nowIso).getTime();
const store = JSON.parse(storeJson || "{}");
// PROMO_VIEW="0,1,0,1" — 카드가 화면 안에 있는지(1·0). 첫 값은 놓일 때, 뒤 값은 스크롤할 때마다의 상태.
const views = (process.env.PROMO_VIEW || "0").split(",").map(Number), winL = {}, seen = [];
let inView = views[0];
function Node_(tag) {
  this.tag = tag; this.children = []; this.attrs = {}; this.className = ""; this.parentNode = null;
  this._text = ""; this.listeners = {}; this.classList = { remove() {}, add() {} }; this.offsetWidth = 1; this.style = {};
}
Node_.prototype.appendChild = function (c) { c.parentNode = this; this.children.push(c); return c; };
Node_.prototype.removeChild = function (c) { this.children = this.children.filter((x) => x !== c); c.parentNode = null; return c; };
Node_.prototype.setAttribute = function (k, v) { this.attrs[k] = String(v); };
Node_.prototype.addEventListener = function (t, f) { (this.listeners[t] = this.listeners[t] || []).push(f); };
Node_.prototype.querySelector = function () { return null; };
Node_.prototype.getBoundingClientRect = function () { return inView ? { top: 300, bottom: 720, height: 420 } : { top: 2000, bottom: 2420, height: 420 }; };
Object.defineProperty(Node_.prototype, "firstChild", { get() { return this.children[0] || null; } });
Object.defineProperty(Node_.prototype, "textContent", { set(v) { this._text = String(v); this.children = []; }, get() { return this._text + this.children.map((c) => c.textContent).join(""); } });
const body = new Node_("body"), head = new Node_("head"), main = new Node_("main");
// PROMO_HOST="ct-body"|"fd-body" — 본문 단이 따로 있는 화면. 비면 <main> 만 있는 화면, "none" 은 <main> 도 없는 화면.
const hostCls = process.env.PROMO_HOST || "";
let col = null;
if (hostCls && hostCls !== "none") { col = new Node_("div"); col.className = "wrap " + hostCls; main.appendChild(col); main.appendChild(new Node_("div")); }
const pick = (sel) => {
  if (hostCls === "none") return null;
  for (const s of sel.split(",").map((x) => x.trim())) {
    if (s === "main") return main;
    if (col && s === "main ." + hostCls) return col;
  }
  return null;
};
const timers = [];
const sandbox = {
  console, Date: Object.assign(function () { return new (Function.prototype.bind.apply(Date, [null].concat([].slice.call(arguments))))(); }, { now: () => realNow }),
  Promise, JSON, parseInt, String, Array, Math,
  document: {
    documentElement: { lang, scrollTop: 0 }, head, body,
    createElement: (t) => new Node_(t), createTextNode: (s) => { const n = new Node_("#text"); n._text = s; return n; },
    addEventListener() {}, removeEventListener() {}, getElementById: () => null, querySelector: pick, querySelectorAll: () => [],
  },
  location: { pathname: pathname || (lang === "en" ? "/en/clauses/" : "/clauses/") },
  window: null,
  fetch: () => Promise.resolve({ ok: true, json: () => Promise.resolve(cfg) }),
  setTimeout: (f, ms) => { timers.push({ f, ms }); return timers.length; }, clearTimeout() {},
};
sandbox.Date.prototype = Date.prototype;
sandbox.window = {
  localStorage: { getItem: (k) => (k in store ? store[k] : null), setItem: (k, v) => { store[k] = v; } },
  GRM_RUM_UI: (_kind, _node, id) => seen.push(id),
  addEventListener(t, f) { (winL[t] = winL[t] || []).push(f); },
  removeEventListener(t, f) { winL[t] = (winL[t] || []).filter((g) => g !== f); }, pageYOffset: 0, innerHeight: 800, innerWidth: 1280, matchMedia: () => ({ matches: false }),
};
sandbox.window.document = sandbox.document;
require("vm").runInNewContext(code, sandbox);
setTimeout(() => {
  const slot = col || main.children[0] || null, pop = slot ? slot.children[slot.children.length - 1] || null : null;
  // scheduled = 이 방문에 카드가 놓이는가(1·0). overlay = 본문 밖(body)에 떠 붙은 것의 수.
  const out = { scheduled: pop ? 1 : 0, timers: timers.length, rendered: false, overlay: body.children.length };
  views.slice(1).forEach((v) => { inView = v; (winL.scroll || []).slice().forEach((f) => f()); });
  out.seen = seen.slice();
  if (pop) {
    out.rendered = true; out.tag = pop.tag; out.role = pop.attrs.role || null; out.label = pop.attrs["aria-label"];
    out.hostClass = slot.className; out.style = pop.style;
    const hrefs = [], texts = [];
    (function walk(n) { if (n.tag === "a") hrefs.push(n.href); if (n._text) texts.push(n._text); n.children.forEach(walk); })(pop);
    out.hrefs = hrefs; out.text = pop.textContent;
    // 오늘 하루 보지 않기 / 다시 보지 않기 눌러 보기
    const later = pop.children.filter((c) => c.className === "later")[0];
    out.laterButtons = later.children.map((b) => b.textContent);
    later.children[+(process.env.PROMO_CLICK || -1)] && later.children[+process.env.PROMO_CLICK].listeners.click[0]();
    out.afterClickRemoved = slot.children.length === 0;
    out.store = store;
  }
  console.log(JSON.stringify(out));
}, 20);
