/* 회원 화면 — 회사 선택을 이 브라우저에만 둔다(GRM_MEMBER_COMPANY=local). member-company-source.js 다음, 화면 앞에 싣는다.
   등록·바꾸기·해제와 '확인함'은 localStorage 의 회원별 칸 하나에만 쓴다. 서버의 회원 저장 함수
   (member_item_*·member_note_*·member_alert_*·member_data_clear)는 부르지 않는다 — 부르는 길 자체를 아래에서 바꿔 둔다.
   회사 찾기·제품·시그널은 저장·기록하지 않는 읽기 함수(member_firm_search·member_firm_sites·member_foreign_*·mfds_permit_*·member_signal_list(p_entp_key))로 읽는다.
   칸 이름은 "grm-mc-local:" + 로그인한 회원 번호다. 같은 PC 의 다른 계정은 다른 칸을 본다. 계정 삭제(reactions.js)는 이 칸을 지운다.
   로그아웃하면 칸은 남지만 화면은 앞사람의 것을 비운다(member-company.js). 서버 저장(=1)으로 바꿔도 이 칸을 몰래 옮기지 않는다. */
(function (root) {
  "use strict";
  var S = root.GRM_MEMBER_SOURCE;
  if (!S) return;
  var PREFIX = "grm-mc-local:", uid = "", found = {};
  function key() { return uid ? PREFIX + uid : ""; }
  function read() {
    var k = key();
    if (!k) return null;
    try { var v = JSON.parse(root.localStorage.getItem(k) || "null"); return v && typeof v === "object" ? v : null; } catch (e) { return null; }
  }
  function write(v) {
    var k = key();
    if (!k) return Promise.reject(new Error("member: local"));
    try { root.localStorage.setItem(k, JSON.stringify(v)); } catch (e) { return Promise.reject(new Error("member: local")); }
    return Promise.resolve();
  }
  var onSession = S.onSession, search = S.searchCompanies, abroad = S.searchForeign;
  S.local = true;
  S.onSession = function (cb) {
    onSession(function (u) { uid = u && u.id ? String(u.id) : ""; found = {}; cb(u); });
  };
  S.searchCompanies = function (q) {
    return search(q).then(function (rows) { rows.forEach(function (c) { found[c.id] = c; }); return rows; });
  };
  // 해외 회사(250)는 이 방식에서만 등록한다. 서버의 회원 표는 국내 업체 키만 받는다.
  S.foreignPick = !!abroad;
  if (abroad) S.searchForeign = function (q) {
    return abroad(q).then(function (rows) { rows.forEach(function (c) { found[c.id] = c; }); return rows; });
  };
  S.getRegistration = function () {
    var v = read();
    return Promise.resolve(v && v.company && v.company.id ? { company: v.company, registered_at: v.registered_at || "" } : null);
  };
  // 회사를 바꿔도 '확인함'은 지우지 않는다(서버 저장과 같은 약속). 해제만 칸을 통째로 지운다.
  S.saveRegistration = function (id) {
    var c = found[id];
    if (!c) return Promise.reject(new Error("member: company"));
    var old = read() || {}, at = new Date().toISOString();
    return write({ company: c, registered_at: at, notes: old.notes || {} }).then(function () { return { company: c, registered_at: at }; });
  };
  S.removeRegistration = function () {
    var k = key();
    if (!k) return Promise.reject(new Error("member: local"));
    try { root.localStorage.removeItem(k); } catch (e) { return Promise.reject(new Error("member: local")); }
    return Promise.resolve(null);
  };
  // 시그널은 source 의 listSignals 그대로다. 등록을 서버에 두지 않아 'mine' 이 비어 있으므로 늘 업체 키로 읽는다
  // (member_signal_list(p_entp_key) — 회원 표를 읽지도 쓰지도 않는다).
  S.getNotes = function () { var v = read(); return Promise.resolve((v && v.notes) || {}); };
  S.saveNote = function (sid, n) {
    var v = read();
    if (!v || !v.company) return Promise.reject(new Error("member: local"));
    v.notes = v.notes || {};
    v.notes[sid] = { status: n.status, memo: "", at: n.at || "" };
    return write(v).then(function () { return true; });
  };
  // 알림 메일은 서버에 회사가 있어야 보낼 수 있다. 이 방식에서는 칸을 숨기고 부르지 않는다.
  S.getAlerts = function () { return Promise.reject(new Error("member: local")); };
  S.saveAlerts = function () { return Promise.reject(new Error("member: local")); };
})(typeof window === "undefined" ? globalThis : window);
