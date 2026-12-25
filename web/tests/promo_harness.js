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
function Node_(tag) {
  this.tag = tag; this.children = []; this.attrs = {}; this.className = ""; this.parentNode = null;
  this._text = ""; this.listeners = {}; this.classList = { remove() {}, add() {} }; this.offsetWidth = 1; this.style = {};
}
Node_.prototype.appendChild = function (c) { c.parentNode = this; this.children.push(c); return c; };
Node_.prototype.removeChild = function (c) { this.children = this.children.filter((x) => x !== c); c.parentNode = null; return c; };
Node_.prototype.setAttribute = function (k, v) { this.attrs[k] = String(v); };
Node_.prototype.addEventListener = function (t, f) { (this.listeners[t] = this.listeners[t] || []).push(f); };
Node_.prototype.querySelector = function () { return null; };
Object.defineProperty(Node_.prototype, "firstChild", { get() { return this.children[0] || null; } });
Object.defineProperty(Node_.prototype, "textContent", { set(v) { this._text = String(v); this.children = []; }, get() { return this._text + this.children.map((c) => c.textContent).join(""); } });
const body = new Node_("body"), head = new Node_("head");
const timers = [];
// PROMO_BOX="보임,안보임,…"(1·0) — 화면에 구독 칸이 있는 페이지. 첫 값은 카드가 뜰 때, 뒤 값은 스크롤할 때마다의 상태.
const boxSteps = (process.env.PROMO_BOX || "").split(",").filter(Boolean).map(Number), winL = {};
let boxOn = boxSteps[0];
const box = { getBoundingClientRect: () => (boxOn ? { top: 300, bottom: 420, height: 120 } : { top: -200, bottom: -80, height: 120 }) };
const sandbox = {
  console, Date: Object.assign(function () { return new (Function.prototype.bind.apply(Date, [null].concat([].slice.call(arguments))))(); }, { now: () => realNow }),
  Promise, JSON, parseInt, String, Array, Math,
  document: {
    documentElement: { lang, scrollTop: 0 }, head, body,
    createElement: (t) => new Node_(t), createTextNode: (s) => { const n = new Node_("#text"); n._text = s; return n; },
    addEventListener() {}, removeEventListener() {}, getElementById: () => null, querySelectorAll: () => (boxSteps.length ? [box] : []),
  },
  location: { pathname: pathname || (lang === "en" ? "/en/clauses/" : "/clauses/") },
  window: null,
  fetch: () => Promise.resolve({ ok: true, json: () => Promise.resolve(cfg) }),
  setTimeout: (f, ms) => { timers.push({ f, ms }); return timers.length; }, clearTimeout() {},
};
sandbox.Date.prototype = Date.prototype;
sandbox.window = {
  localStorage: { getItem: (k) => (k in store ? store[k] : null), setItem: (k, v) => { store[k] = v; } },
  addEventListener(t, f) { (winL[t] = winL[t] || []).push(f); },
  removeEventListener(t, f) { winL[t] = (winL[t] || []).filter((g) => g !== f); }, pageYOffset: 0, innerHeight: 800, innerWidth: +(process.env.PROMO_WIDTH || 1280), matchMedia: () => ({ matches: false }),
};
sandbox.window.document = sandbox.document;
require("vm").runInNewContext(code, sandbox);
setTimeout(() => {
  const out = { scheduled: timers.length, delay: timers[0] ? timers[0].ms : null, rendered: false };
  if (timers.length) {
    timers[0].f();
    const state = () => (body.children[0] ? (body.children[0].style.visibility === "hidden" ? "aside" : "shown") : "none");
    if (boxSteps.length) {
      out.steps = [state()];
      boxSteps.slice(1).forEach((v) => { boxOn = v; (winL.scroll || []).slice().forEach((f) => f()); out.steps.push(state()); });
    }
    const pop = body.children[0];
    if (pop) {
      out.rendered = true; out.role = pop.attrs.role; out.label = pop.attrs["aria-label"];
      const hrefs = [], texts = [];
      (function walk(n) { if (n.tag === "a") hrefs.push(n.href); if (n._text) texts.push(n._text); n.children.forEach(walk); })(pop);
      out.hrefs = hrefs; out.text = pop.textContent;
      // 오늘 하루 보지 않기 / 다시 보지 않기 눌러 보기
      const later = pop.children.filter((c) => c.className === "later")[0];
      out.laterButtons = later.children.map((b) => b.textContent);
      later.children[+(process.env.PROMO_CLICK || -1)] && later.children[+process.env.PROMO_CLICK].listeners.click[0]();
      out.afterClickRemoved = body.children.length === 0;
      out.store = store;
    }
  }
  console.log(JSON.stringify(out));
}, 20);
