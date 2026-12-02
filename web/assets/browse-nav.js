/* [찾아보기 B+ 2026-12-02] 찾아보기 탭 상태 · 경로 줄 · 메뉴의 마지막 탭 기억.
   - /browse/ : 보이는 입구·탭만 고른다(내용은 전부 서버 렌더 — JS 가 없으면 전부 펼쳐 보인다).
     상태는 주소 해시(#find/firm)에 남아 뒤로가기가 같은 탭으로 돌아온다. 탭 전환은 replaceState
     (기록을 어지럽히지 않는다).
   - 항목 쪽 : 서버가 준 data-* 로 기존 빵부스러기의 '찾아보기' 뒤에 '입구 › 탭' 을 붙인다.
   - 모든 쪽 : 상단 '찾아보기' 메뉴를 마지막으로 본 탭(이 브라우저의 localStorage)으로 연다.
   네트워크 호출 없음. 개별 주소는 건드리지 않는다. */
(function () {
  "use strict";

  var _t = function (s, v) {
    var d = window.GRM_I18N, r = (d && Object.prototype.hasOwnProperty.call(d, s)) ? d[s] : s;
    return v ? r.replace(/\{(\w+)\}/g, function (m, k) {
      if (k === "s" && !Object.prototype.hasOwnProperty.call(v, "s")) {
        var pn = v.n;
        return (pn === 1 || pn === "1") ? "" : "s";
      }
      return Object.prototype.hasOwnProperty.call(v, k) ? String(v[k]) : m; }) : r;
  };
  var KEY = "grm-browse-tab";
  var RE = /^[a-z]+\/[a-z]+$/;
  function load() { try { var v = localStorage.getItem(KEY); return v && RE.test(v) ? v : ""; } catch (e) { return ""; } }
  function save(h) { try { if (RE.test(h)) localStorage.setItem(KEY, h); } catch (e) {} }
  var me = document.currentScript || document.querySelector('script[src*="browse-nav.js"]');

  /* 1) 상단 메뉴 — 마지막 탭으로 */
  var last = load();
  if (last) {
    var nm = document.querySelectorAll('#navmenu a[href$="browse/index.html"]');
    for (var i = 0; i < nm.length; i++) nm[i].setAttribute("href", nm[i].getAttribute("href") + "#" + last);
  }

  /* 2) 항목 쪽 경로 줄 */
  var th = me && me.getAttribute("data-hash");
  if (th) {
    save(th);
    var scope = document.body;
    var links = scope.querySelectorAll("a[href]");
    for (var j = 0; j < links.length; j++) {
      var href = links[j].getAttribute("href");
      if (!/(^|\/)browse\/(index\.html)?$/.test(href.split("#")[0])) continue;
      if (links[j].closest("#navmenu,footer,header")) continue;
      var base = href.split("#")[0];
      function mk(text, h) {
        var a = document.createElement("a");
        a.setAttribute("href", base + "#" + h);
        a.textContent = text;
        return a;
      }
      function sep() { var s = document.createElement("i"); s.innerHTML = "&rsaquo;"; return s; }
      var anchor = links[j];
      var seq = [sep(), mk(me.getAttribute("data-door"), me.getAttribute("data-door-hash")), sep(), mk(me.getAttribute("data-tab"), th)];
      for (var k = seq.length - 1; k >= 0; k--) anchor.parentNode.insertBefore(seq[k], anchor.nextSibling);
      break;
    }
  }

  /* 3) /browse/ — 입구·탭 고르기 */
  var root = document.getElementById("bw");
  if (!root) return;
  var panes = root.querySelectorAll(".bw-pane");
  var doors = root.querySelectorAll(".bw-door");
  function firstTab(door) {
    var p = root.querySelector('.bw-pane[data-door="' + door + '"] .bw-tabs a');
    return p ? p.getAttribute("data-tab") : "";
  }
  function valid(h) {
    if (!RE.test(h)) return false;
    var q = h.split("/");
    return !!root.querySelector('.bw-panel[data-door="' + q[0] + '"][data-tab="' + q[1] + '"]');
  }
  function apply(h) {
    if (!valid(h)) h = (function () {
      var d = doors.length ? doors[0].getAttribute("data-door") : "";
      return d ? d + "/" + firstTab(d) : "";
    })();
    if (!h) return;
    var parts = h.split("/");
    root.classList.add("bw-js");
    for (var a = 0; a < doors.length; a++)
      doors[a].classList.toggle("on", doors[a].getAttribute("data-door") === parts[0]);
    for (var b = 0; b < panes.length; b++)
      panes[b].classList.toggle("is-off", panes[b].getAttribute("data-door") !== parts[0]);
    var tabs = root.querySelectorAll(".bw-tabs a");
    for (var c = 0; c < tabs.length; c++) {
      var pd = tabs[c].closest(".bw-pane").getAttribute("data-door");
      tabs[c].classList.toggle("on", pd === parts[0] && tabs[c].getAttribute("data-tab") === parts[1]);
    }
    var pl = root.querySelectorAll(".bw-panel");
    for (var d = 0; d < pl.length; d++)
      pl[d].classList.toggle("is-off", pl[d].getAttribute("data-door") + "/" + pl[d].getAttribute("data-tab") !== h);
    return h;
  }
  function current() { return (location.hash || "").replace(/^#/, ""); }
  function init() {
    var h = current();
    if (!valid(h)) h = load();
    var used = apply(h);
    if (used) save(used);
  }
  root.addEventListener("click", function (e) {
    var a = e.target.closest("a.bw-door, .bw-tabs a");
    if (!a || !root.contains(a)) return;
    var h = a.getAttribute("href").replace(/^#/, "");
    if (!RE.test(h)) return;
    if (a.classList.contains("bw-door")) {
      var sv = load();
      var keep = sv && sv.split("/")[0] === h.split("/")[0] && valid(sv);
      if (keep) h = sv;
    }
    e.preventDefault();
    if (apply(h)) {
      save(h);
      try { history.replaceState(null, "", "#" + h); } catch (err) { location.hash = h; }
    }
  });
  window.addEventListener("hashchange", function () { var u = apply(current()); if (u) save(u); });
  init();
})();
