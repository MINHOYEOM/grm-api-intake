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

  // [조항 읽기 2026-12-16] 지적사례 페이지 '조항 내용' 블록(partials/clause_read_block.html).
  // A 문장 짝 강조: 한 줄(.cr-row) 안에서 같은 data-s 문장을 국문·원문 양쪽에 함께 칠한다.
  //   문장 수가 어긋난 줄은 서버가 data-s 를 달지 않는다 → 그 줄 전체를 칠한다.
  // E 항목 주소 복사: 버튼은 클립보드가 있을 때만 보인다. 문구는 블록의 data-cr-copied 가 준다.
  var root = document.getElementById("clause-text");
  if (!root) return;

  if (root.querySelector(".cr-body[data-cr-pair='1']")) {
    var lit = [];
    var clear = function () {
      for (var i = 0; i < lit.length; i++) lit[i].classList.remove("on");
      lit = [];
    };
    var light = function (els) {
      clear();
      for (var i = 0; i < els.length; i++) { els[i].classList.add("on"); lit.push(els[i]); }
    };
    var onOver = function (event) {
      var row = event.target.closest && event.target.closest(".cr-row");
      if (!row || !root.contains(row)) { clear(); return; }
      var s = event.target.closest(".cr-s");
      if (s && row.contains(s)) {
        light(row.querySelectorAll(".cr-s[data-s='" + s.getAttribute("data-s") + "']"));
      } else if (event.target.closest(".cr-c") && !row.querySelector(".cr-s")) {
        light([row]);
      } else {
        clear();
      }
    };
    root.addEventListener("mouseover", onOver);
    root.addEventListener("mouseleave", clear);
  }

  var done = root.getAttribute("data-cr-copied") || "";
  if (navigator.clipboard && window.isSecureContext) {
    var btns = root.querySelectorAll(".cr-cp[data-cr-anchor]");
    for (var i = 0; i < btns.length; i++) {
      (function (btn) {
        btn.hidden = false;
        var label = btn.innerHTML;
        btn.addEventListener("click", function () {
          var url = location.origin + location.pathname + "#" + btn.getAttribute("data-cr-anchor");
          navigator.clipboard.writeText(url).then(function () {
            if (!done) return;
            btn.textContent = done;
            btn.classList.add("done");
            setTimeout(function () { btn.innerHTML = label; btn.classList.remove("done"); }, 1600);
          }, function () {});
        });
      })(btns[i]);
    }
  }
})();
