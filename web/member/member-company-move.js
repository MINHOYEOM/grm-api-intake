/* 회원 화면 — 이 브라우저에 둔 회사를 계정으로 옮긴다(GRM_MEMBER_COMPANY=1 일 때만 싣는다. member-company-source.js 다음).
   local 방식(member-company-local.js)이 "grm-mc-local:" + 회원 번호 칸에 둔 회사를, 회원이 화면에서 '계정에 저장'을 눌렀을 때만
   서버 등록으로 옮기고 그 칸을 비운다. 누르지 않으면 옮기지도 지우지도 않는다. '저장하지 않고 지우기'는 칸만 비운다.
   옮길 때는 칸에 적힌 회사 줄을 그대로 믿지 않고 회사 찾기(member_firm_search)로 같은 업체 키를 다시 찾아 등록한다.
   칸의 '확인함' 기록(notes)은 옮기지 않는다(12-30 화면에서 뺐다). */
(function (root) {
  "use strict";
  var S = root.GRM_MEMBER_SOURCE;
  if (!S || S.local) return;
  var PREFIX = "grm-mc-local:", uid = "", onSession = S.onSession;
  function key() { return uid ? PREFIX + uid : ""; }
  function read() {
    var k = key();
    if (!k) return null;
    try {
      var v = JSON.parse(root.localStorage.getItem(k) || "null"), c = v && v.company;
      return c && typeof c.id === "string" && c.id && typeof c.name === "string" && c.name ? c : null;
    } catch (e) { return null; }
  }
  function drop() {
    var k = key();
    if (!k) return Promise.reject(new Error("member: local"));
    try { root.localStorage.removeItem(k); } catch (e) { return Promise.reject(new Error("member: local")); }
    return Promise.resolve(null);
  }
  S.onSession = function (cb) {
    onSession(function (u) { uid = u && u.id ? String(u.id) : ""; cb(u); });
  };
  // 옮길 회사가 있으면 화면에 보일 이름만 돌려준다.
  S.pendingLocal = function () { var c = read(); return c ? { id: c.id, name: c.name, name_en: typeof c.name_en === "string" ? c.name_en : "" } : null; };
  S.moveLocal = function () {
    var c = read();
    if (!c) return Promise.reject(new Error("member: local"));
    return S.searchCompanies(c.name).then(function (rows) {
      var hit = (rows || []).filter(function (x) { return x.id === c.id; })[0];
      if (!hit) throw new Error("member: company");
      return S.saveRegistration(hit.id);
    }).then(function (r) { return drop().then(function () { return r; }, function () { return r; }); });
  };
  S.dropLocal = drop;
})(typeof window === "undefined" ? globalThis : window);
