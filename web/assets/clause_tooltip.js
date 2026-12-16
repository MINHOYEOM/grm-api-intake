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

  let active;
  let pinned = false;
  let leaveTimer;

  function hide() {
    clearTimeout(leaveTimer);
    if (active) active.tooltip.hidden = true;
    active = undefined;
    pinned = false;
  }

  function position() {
    if (!active) return;
    const { button, tooltip } = active;
    const anchor = button.getBoundingClientRect();
    if (anchor.bottom < 0 || anchor.top > window.innerHeight) {
      hide();
      return;
    }
    const box = tooltip.getBoundingClientRect();
    const rightEdge = document.documentElement.clientWidth - box.width - 8;
    const left = Math.max(8, Math.min(anchor.left, rightEdge));
    const below = anchor.bottom + 6;
    const above = anchor.top - box.height - 6;
    const top = below + box.height <= window.innerHeight - 8 ? below : Math.max(8, above);
    tooltip.style.left = left + "px";
    tooltip.style.top = top + "px";
  }

  function show(term, pin = false) {
    if (active !== term) hide();
    clearTimeout(leaveTimer);
    active = term;
    pinned ||= pin;
    term.tooltip.hidden = false;
    position();
  }

  function queueHide(term) {
    clearTimeout(leaveTimer);
    leaveTimer = setTimeout(() => {
      if (active === term && !pinned && document.activeElement !== term.button) hide();
    }, 180);
  }

  function enhance(link, index) {
    const button = document.createElement("button");
    const tooltip = document.createElement("span");
    const term = { button, tooltip };
    tooltip.id = "clause-term-definition-" + (index + 1);
    tooltip.className = "ct-tool-tip";
    tooltip.lang = link.closest("[lang]").lang;
    tooltip.setAttribute("role", "tooltip");
    tooltip.textContent = link.dataset.clauseDefinition;
    // [조항 읽기 2026-12-16] 툴팁 안에 용어 페이지 링크 — 문구는 페이지가 data-ct-more 로 준다(없으면 링크 없음).
    const href = link.getAttribute("href");
    if (more && href) {
      const go = document.createElement("a");
      go.className = "ct-tool-more";
      go.href = href;
      go.textContent = more + " \u2192";
      tooltip.append(document.createElement("br"), go);
    }
    tooltip.hidden = true;
    document.body.append(tooltip);

    button.type = "button";
    button.className = "ct-term";
    button.textContent = link.textContent;
    button.setAttribute("aria-describedby", tooltip.id);
    button.addEventListener("focus", () => show(term));
    // 포커스가 툴팁 안(‘용어 페이지로’ 링크)으로 옮겨 가면 닫지 않는다 — 버튼·툴팁 양쪽을 벗어날 때만 닫는다.
    const leaving = (event) => {
      const to = event.relatedTarget;
      if (to && (to === button || tooltip.contains(to))) return;
      if (active === term) hide();
    };
    button.addEventListener("blur", leaving);
    tooltip.addEventListener("focusout", leaving);
    button.addEventListener("pointerenter", (event) => {
      if (event.pointerType === "mouse" && !pinned) show(term);
    });
    button.addEventListener("pointerleave", () => queueHide(term));
    // 마우스 클릭(뜻은 이미 hover 로 봤다)·키보드 Enter 는 용어 페이지로, 터치는 첫 탭에 뜻을 고정한다(툴팁 안 링크로 이동).
    let lastPointer = "";
    button.addEventListener("pointerdown", (event) => { lastPointer = event.pointerType; });
    button.addEventListener("click", (event) => {
      const touch = lastPointer === "touch" || lastPointer === "pen";
      lastPointer = "";
      if (href && !touch && !event.ctrlKey && !event.metaKey && !event.shiftKey) {
        window.location.href = href;
        return;
      }
      if (active === term && pinned) hide();
      else show(term, true);
    });
    tooltip.addEventListener("pointerenter", () => clearTimeout(leaveTimer));
    tooltip.addEventListener("pointerleave", () => queueHide(term));
    link.replaceWith(button);
    // 툴팁을 버튼 바로 뒤에 둔다(화면 위치는 fixed) — 키보드 Tab 이 버튼 다음에 툴팁 안 링크로 간다.
    if (tooltip.querySelector("a")) button.after(tooltip);
  }

  const links = document.querySelectorAll(".ct-text a[data-clause-definition]");
  if (!links.length) return;
  const moreHost = document.querySelector("[data-ct-more]");
  const more = moreHost ? moreHost.getAttribute("data-ct-more") : "";
  links.forEach(enhance);
  document.addEventListener("pointerdown", (event) => {
    if (active && !active.button.contains(event.target) && !active.tooltip.contains(event.target)) hide();
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && active) hide();
  });
  window.addEventListener("resize", position);
  window.addEventListener("scroll", position, { passive: true });
})();
