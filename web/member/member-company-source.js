/* 회원 화면의 실제 자료 — GRM_MEMBER_SOURCE 의 계약은 member-company-data.js 머리에 있다.
   저장 표 221(회원)·222(허가)·224·227(시그널, 회사 찾기)의 함수만 부른다. 표를 주소로 직접 부르지 않는다.
   모두 rpc 의 본문(POST)으로 보낸다 — 회사·제품·원료 이름이 주소나 접속 기록에 남지 않게 { get: true } 를 쓰지 않는다.
   알림 메일은 member_alert_status·member_alert_set 두 함수다. 켤 때만 newsletter-optin 의 읽기 전용 조회를 먼저 부른다.
   오류에는 함수 이름만 담는다. 서버가 돌려준 글에는 회원이 넣은 값이 섞일 수 있다. */
(function (root) {
  "use strict";
  var PAGE = 500, PAGES = 40;
  var cfg = root.document && root.document.getElementById("grm-reactions-cfg");
  var url = cfg && cfg.getAttribute("data-url"), key = cfg && cfg.getAttribute("data-key"), sb = null;
  try {
    // 로그인은 reactions.js 와 같은 저장 칸을 쓴다. 로그인·로그아웃 화면도 그쪽 것이다.
    if (url && key && root.supabase) sb = root.supabase.createClient(url, key, { auth: { storageKey: "grm-public-auth-v1", persistSession: true, autoRefreshToken: true, detectSessionInUrl: false } });
  } catch (e) { sb = null; }

  function call(fn, args) {
    if (!sb) return Promise.reject(new Error("member: off"));
    return Promise.resolve(sb.rpc(fn, args || {})).then(function (r) {
      if (!r || r.error) throw new Error("member: " + fn);
      return r.data;
    });
  }
  // 나눠 받기 — page(offset) 를 total 까지(많아야 PAGES 번). 빈 쪽이 오면 멈춘다(덜 받은 것은 rows.length < total 로 드러난다)
  function paged(page) {
    return page(0).then(function (first) {
      first = first || {};
      var rows = first.items || [], next = function (n) {
        if (rows.length >= (first.total || 0) || n >= PAGES) return null;
        return page(n * PAGE).then(function (r) {
          if (!r || !r.items || !r.items.length) return null;
          rows = rows.concat(r.items); return next(n + 1);
        });
      };
      return Promise.resolve(next(1)).then(function () { return { first: first, rows: rows }; });
    });
  }
  var found = {};   // 찾은 회사 — 고르면 이 줄로 등록한다
  // 허가번호가 빈 줄은 '-' 로 담는다(221 의 회사 키는 번호 칸을 비울 수 없고, 224 가 '-' 를 빈 번호로 잇는다).
  function numbers(list) {
    var seen = {};
    return (list || []).map(function (n) { return { no: n.entp_no || "-", name: n.entp_name }; }).filter(function (n) { return seen[n.no] ? false : (seen[n.no] = true); });
  }
  // quasi_on: 회사 찾기 함수가 의약외품 판을 끝까지 받았다고 알릴 때만(quasi_synced). 그 전에는 지금 문구
  function firm(x, qon) {
    return { quasi: typeof x.quasi === "number" ? x.quasi : null, quasi_on: !!qon, id: x.entp_key, name: x.entp_name, name_en: x.entp_eng_name || "", former: x.former_names || [], total: x.total, active: x.active,
      permits: x.permits !== false, recalls: x.recalls || 0, actions: x.actions || 0,
      certs: x.certs || 0, cert_kinds: x.cert_kinds || [], consigned: typeof x.consigned === "number" ? x.consigned : null,
      entps: numbers(x.numbers),
      reps: (x.sample_items || []).map(function (n) { return { name: n }; }) };
  }
  // 회원이 담은 회사 줄은 허가번호마다 하나다("업체 키|허가번호"). 가장 나중에 담은 회사 하나로 묶는다.
  function registered(list) {
    var rows = (list || []).filter(function (m) { return m.kind === "company"; });
    if (!rows.length) return null;
    var last = rows.reduce(function (a, b) { return Date.parse(b.created_at) > Date.parse(a.created_at) ? b : a; });
    var id = last.key.split("|")[0], mine = rows.filter(function (m) { return m.key.split("|")[0] === id; });
    return { company: { id: id, name: last.label, name_en: "", former: [], reps: [],
      entps: mine.map(function (m) { return { no: m.key.split("|")[1], name: m.label }; }) }, registered_at: last.created_at };
  }
  var mine = "";   // 등록한 회사의 업체 키
  function registration() { return call("member_item_list").then(function (list) { var r = registered(list); mine = r ? r.company.id : ""; return r; }); }

  root.GRM_MEMBER_SOURCE = {
    onSession: function (cb) {
      if (!sb) { cb(null); return; }
      // 로그인 알림 안에서 바로 rpc 를 부르면 라이브러리의 잠금에 걸려 멈춘다 — 한 박자 뒤에 알린다.
      var tell = function (s) { setTimeout(function () { cb(s && s.user ? { id: s.user.id, email: s.user.email || "" } : null); }, 0); };
      sb.auth.onAuthStateChange(function (evt, s) { if (!s) { found = {}; mine = ""; } tell(s); });
    },
    searchCompanies: function (q) {
      return call("member_firm_search", { p_query: q, p_limit: 20 }).then(function (r) {
        return ((r && r.items) || []).map(function (x) { return firm(x, r.quasi_synced); }).filter(function (c) {
          if (!c.entps.length) return false;
          found[c.id] = c; return true;
        });
      });
    },
    getRegistration: registration,
    // 새 회사를 먼저 담고 앞 회사를 뺀다 — 중간에 끊겨도 등록이 사라지지 않는다.
    saveRegistration: function (id) {
      var c = found[id];
      if (!c) return Promise.reject(new Error("member: company"));
      var keys = c.entps.map(function (e) { return c.id + "|" + e.no; });
      return call("member_item_list").then(function (list) {
        var old = (list || []).filter(function (m) { return m.kind === "company" && keys.indexOf(m.key) < 0; }).map(function (m) { return m.key; });
        return call("member_item_add", { p_items: c.entps.map(function (e, i) { return { kind: "company", key: keys[i], label: c.name }; }) })
          .then(function () { return old.length ? call("member_item_remove", { p_kind: "company", p_keys: old }) : 0; });
      }).then(function () { mine = c.id; return { company: c, registered_at: new Date().toISOString() }; });
    },
    removeRegistration: function () { return call("member_data_clear").then(function () { mine = ""; return null; }); },
    listProducts: function (c) {
      var page = function (o) { return call("mfds_permit_items_for_firm", { p_entp_key: c.id, p_entp_no: null, p_limit: PAGE, p_offset: o }); };
      return page(0).then(function (first) {
        var rows = first.items || [], next = function (n) {
          if (rows.length >= first.total || n >= PAGES) return null;
          return page(n * PAGE).then(function (r) {
            if (!r.items || !r.items.length) return null;   // 덜 왔으면 화면이 받은 수와 전체 수를 함께 보인다
            rows = rows.concat(r.items); return next(n + 1);
          });
        };
        return Promise.resolve(next(1)).then(function () { return { total: first.total, as_of: (first.synced || {}).at || "", rows: rows }; });
      });
    },
    getSites: function (c) { return call("member_firm_sites", { p_entp_key: c.id }); },
    getProduct: function (seq) { return call("mfds_permit_item_detail", { p_item_seq: seq }); },
    // 251 의약외품·DMF — 고르는 회사의 업체 키로. 251 을 올리기 전에는 함수가 없어 실패하고, 화면은 그 묶음 없이 지금과 같다(data 가 null 로 받는다).
    // 의약품 목록처럼 끝까지 나눠 받는다. 다 받지 못하면 rows 가 total 보다 적고, 화면이 받은 수와 전체 수를 함께 보인다.
    listQuasi: function (c) {
      return paged(function (o) { return call("mfds_quasi_items_for_firm", { p_entp_key: c.id, p_entp_no: null, p_limit: PAGE, p_offset: o }); })
        .then(function (r) { return { total: r.first.total || 0, active: typeof r.first.active === "number" ? r.first.active : null, synced: r.first.synced || null, rows: r.rows }; });
    },
    listDmf: function (c) {
      return paged(function (o) { return call("mfds_dmf_for_firm", { p_entp_key: c.id, p_limit: PAGE, p_offset: o }); })
        .then(function (r) { return { total: r.first.total || 0, rows: r.rows }; });
    },
    // 등록한 회사는 담은 허가번호로(메일과 같은 범위), 고르는 중인 후보는 업체 키로 미리 본다.
    listSignals: function (c) { return call("member_signal_list", c.id === mine ? {} : { p_entp_key: c.id }).then(function (r) { return r || { sources: [], items: [] }; }); },
    getNotes: function () {
      return call("member_note_list").then(function (list) {
        var out = {};
        (list || []).forEach(function (n) { out[n.signal] = { status: n.status, memo: n.memo, at: n.updated_at }; });
        return out;
      });
    },
    getAlerts: function () { return call("member_alert_status"); },
    // 수신 거부한 주소는 켜도 메일이 가지 않는다. 켜기 전에 묻고, 답을 듣지 못하면 켜지 않는다.
    saveAlerts: function (on, lang) {
      var open = !on ? Promise.resolve() : !sb ? Promise.reject(new Error("member: off")) :
        Promise.resolve(sb.functions.invoke("newsletter-optin", { body: { action: "status" } })).then(function (r) {
          var st = r && !r.error && r.data && r.data.ok ? r.data.status : "";
          if (st === "blocked_unsubscribed") { var e = new Error("member: blocked"); e.blocked = true; throw e; }
          if (st !== "subscribed" && st !== "none") throw new Error("member: newsletter-optin");
        });
      return open.then(function () { return call("member_alert_set", { p_enabled: on, p_lang: lang }); });
    },
    saveNote: function (sid, n) { return call("member_note_set", { p_signal: sid, p_status: n.status, p_memo: n.memo || "" }).then(function () { return true; }); }
  };
})(typeof window === "undefined" ? globalThis : window);
