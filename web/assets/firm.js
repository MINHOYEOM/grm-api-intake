/* GRM 업체 프로파일 (FIND-1 FIND-FIRM-ALIAS 웹 절반) — 정적·클라이언트사이드, 순수 fetch
 * (PostgREST RPC 직접 호출, POST). trends.js/findings.js 와 자매 페이지지만 진입 방식이
 * 다르다 — URL 파라미터(?key=firm_key)로만 조회하는 단일 업체 전용 페이지다.
 *
 * ★방어 설계(불가침) — 013_findings_firm_key.sql 이 라이브 DB 에 아직 적용되지 않았을
 * 수 있다는 전제. findings_firm_profile RPC 가 404(함수 미존재)를 반환하거나 network
 * 자체가 실패해도 "업체 프로파일 준비 중입니다"로만 보여준다(오류처럼 보이지 않게) —
 * findings.js/trends.js 의 "OO 서비스 준비 중입니다" 폴백과 동일 정신. 반대로 key
 * 파라미터가 아예 없거나(URL 오입력) RPC 가 빈 프로파일(display_name "")을 반환하면
 * (013 은 적용됐지만 그 firm_key 자체가 존재하지 않는 경우) "해당 업체를 찾을 수
 * 없습니다"로 구분해 보여준다 — 두 실패 모드를 섞지 않는다.
 *
 * ★안전 계약 — findings_firm_profile RPC 는 집계(count)와 서지 메타만 반환하고
 * finding_text/finding_text_ko 를 어떤 경로로도 내려주지 않는다(013 마이그레이션 원문
 * 참조). 문서 이력에서 "인라인 확장"으로 보여주는 개별 지적사항 원문은 이 RPC 가 아니라
 * 기존 anon REST(`/rest/v1/findings?...&raw_signal_id=eq.X`)로 별도 fetch 한다 — RLS
 * (003/006)가 공개 게이트 통과분만 돌려주므로 이 페이지가 원문 접근 게이트를 우회하지
 * 않는다.
 *
 * 렌더는 전부 textContent/createElement 로만 한다(innerHTML 에 데이터 삽입 금지 — 원문/
 * 업체명은 자유 텍스트라 이스케이프 누락 시 XSS 위험, findings.js 와 동일 계약).
 *
 * [동기화 규칙] CATEGORY_LABELS 는 findings.js/trends.js 의 동명 상수·grm_findings.
 * FINDING_TAXONOMY 20개 code/label_ko/label_en 과 완전히 일치해야 한다(web/tests/
 * test_render.py 가 대조 테스트로 강제).
 */
(function () {
  "use strict";
  // [11-15 DB 무응답] DB 가 응답하지 않으면 fetch 가 20초 넘게(때로 끝없이) 걸려 화면이 '불러오는 중'에
  // 멈췄다. 공개 RPC 호출은 15초에 끊어 각 화면의 기존 실패 처리(오류 안내·다시 시도)로 넘긴다.
  function _fetchT(u, o, ms) {
    o = o || {};
    if (typeof AbortController === "function" && !o.signal) {   // 자기 상한을 가진 호출(o.signal)은 그대로
      var c = new AbortController();
      var t = setTimeout(function () { c.abort(); }, ms || o.timeoutMs || 15000);
      o.signal = c.signal;
    }
    return fetch(u, o).then(function (r) { clearTimeout(t); return r; },
                            function (e) { clearTimeout(t); throw e; });
  }
  var _t = function (s, v) {
    var d = window.GRM_I18N, r = (d && Object.prototype.hasOwnProperty.call(d, s)) ? d[s] : s;
    return v ? r.replace(/\{(\w+)\}/g, function (m, k) {
      if (k === "s" && !Object.prototype.hasOwnProperty.call(v, "s")) {
        var pn = v.n;
        return (pn === 1 || pn === "1") ? "" : "s";
      }
      return Object.prototype.hasOwnProperty.call(v, k) ? String(v[k]) : m; }) : r;
  };
  var _isEn = (typeof document !== "undefined"
    && (document.documentElement.lang || "ko") !== "ko");
  var _HANGUL = /[가-힣]/;
  // [2026-12-23] 지적 끝에 붙은 FDA 회신 주소는 화면에서만 뺀다(저장된 글은 그대로). 정본 = grm_i18n.hide_reply_address.
  var _ZIP = /(?:^|[^A-Za-z])(?:[A-Z]{2}|Maryland|Washington|California|Texas|Florida|Georgia|Michigan|Pennsylvania|Illinois|Colorado),? [0-9]{5}(?![0-9])/g;
  var _REPLY_HEAD = /^[^.]{0,40}\b(?:[Rr]esponse|[Rr]eply|[Cc]orrespondence)\b[^.]*\b(?:addressed|sent|emailed|mailed|directed|submitted)\b|^Please send your (?:reply|response)\b|^[^.]{0,30}(?:회신|답변|답신|서신)/;
  var _noAddr = function (text) {
    var base = Math.max(0, text.length - 1000), tail = text.slice(base);
    var m, z = -1, end = 0, at = -1, start = /[.!?:”")]\s+(?=[A-Z가-힣“])/g;
    _ZIP.lastIndex = 0;
    while ((m = _ZIP.exec(tail))) { z = m.index; end = _ZIP.lastIndex; }
    if (z < 0 || /21 CFR|failed to|violat|위반|미흡|실패/i.test(tail.slice(end))) return text;
    while ((m = start.exec(tail)) && start.lastIndex < z) {
      var s = tail.slice(start.lastIndex);
      if (z - start.lastIndex <= 520 && _REPLY_HEAD.test(s.slice(0, 200))
        && /Food (?:and|&) Drug|@fda\.hhs\.gov/.test(s)) at = start.lastIndex;
    }
    return at < 0 ? text : text.slice(0, base + at).trim();
  };
  var _bodyText = function (row) {
    var ko = _noAddr(String((row && row.finding_text_ko) || "").trim());
    var orig = _noAddr(String((row && row.finding_text) || "").trim());
    return _isEn ? (orig || ko) : (ko || orig);
  };
  var _altText = function (row) {
    var ko = _noAddr(String((row && row.finding_text_ko) || "").trim());
    var orig = _noAddr(String((row && row.finding_text) || "").trim());
    if (!ko || !orig) return "";
    if (_isEn && _HANGUL.test(orig)) return "";
    return _isEn ? ko : orig;
  };
  //: 이 화면에 한국어 원문 지적이 섞였는가 — 섞였으면 목록 머리에서 한 번 밝힌다.
  var _sawKoreanBody = false;

  var cfg = document.getElementById("grm-firm-cfg");
  var loadingEl = document.getElementById("fp-loading");
  var errorEl = document.getElementById("fp-error");
  var notfoundEl = document.getElementById("fp-notfound");
  var contentEl = document.getElementById("fp-content");
  var nameEl = document.getElementById("fp-firm-name");
  var statsEl = document.getElementById("fp-stats");
  var catEl = document.getElementById("fp-cat");
  var yearEl = document.getElementById("fp-year");
  var docsEl = document.getElementById("fp-docs");
  // [P1 해석층] 신설 셸 — 구버전 셸(이 id 들이 없는 캐시 HTML)에서도 무해하도록 전부
  // null 가드를 두고 쓴다(findings.js hasDash 관례 동형).
  var catNoteEl = document.getElementById("fp-cat-note");
  var repBlockEl = document.getElementById("fp-rep-block");
  var repNoteEl = document.getElementById("fp-rep-note");
  var repEl = document.getElementById("fp-rep");
  var filterEl = document.getElementById("fp-filter");
  // [존 재편 2026-08-26] ?key= 없이 들어왔을 때의 조회 랜딩. 하드 게이트에는 넣지
  // 않는다 — 이 블록이 없는 구버전 셸(캐시 스큐)에서도 프로파일 본기능은 살아야 한다.
  var lookupEl = document.getElementById("fp-lookup");
  // [063] FDA 실사 이력 — 워치리스트와 같은 격리: 미적용 라이브·구버전 셸·fetch 실패
  // 전부 이 블록만 hidden 으로 남고 프로파일 본기능은 무장애.
  var inspSubEl = document.getElementById("fp-insp-sub");
  var inspNoteEl = document.getElementById("fp-insp-note");
  var lookFormEl = document.getElementById("fp-look-form");
  var lookInputEl = document.getElementById("fp-look-input");
  var lookResEl = document.getElementById("fp-look-res");
  if (!cfg || !loadingEl || !errorEl || !notfoundEl || !contentEl || !nameEl ||
      !statsEl || !catEl || !yearEl || !docsEl) return;

  var url = (cfg.getAttribute("data-url") || "").trim();
  var key = (cfg.getAttribute("data-key") || "").trim();
  var root = (cfg.getAttribute("data-root") || "").trim();
  // 명단은 언어 무관 공유 자산이라 **사이트 루트** 기준이다(rel_root 로 받으면
  // 영어 화면이 /en/assets/... 로 가서 404 — 실제로 그렇게 죽어 있었다).
  var assetRoot = (cfg.getAttribute("data-asset-root") || "").trim();

  // grm_findings.FINDING_TAXONOMY verbatim(code -> {ko, en}) — findings.js/trends.js 의
  // 동명 상수와 동일 복제본(동기화 테스트로 드리프트 차단).
  var CATEGORY_LABELS = {
    data_integrity: { ko: _t("데이터 완전성"), en: "Data integrity" },
    computer_system_validation: { ko: _t("컴퓨터화시스템"), en: "Computer system validation" },
    documentation_records: { ko: _t("문서화/기록관리"), en: "Documentation and records" },
    aseptic_sterility_assurance: { ko: _t("무균보증/무균공정"), en: "Aseptic processing and sterility assurance" },
    environmental_monitoring: { ko: _t("환경모니터링"), en: "Environmental monitoring" },
    cleaning_validation: { ko: _t("세척밸리데이션"), en: "Cleaning validation" },
    complaint_recall: { ko: _t("불만/회수"), en: "Complaint and recall handling" },
    deviation_capa: { ko: _t("일탈/CAPA/조사"), en: "Deviation, CAPA, and investigation" },
    quality_unit_oversight: { ko: _t("품질부서 관리감독"), en: "Quality unit oversight" },
    qc_lab_controls: { ko: _t("시험실/품질관리"), en: "Laboratory and QC controls" },
    process_validation: { ko: _t("공정밸리데이션"), en: "Process validation" },
    equipment_facility: { ko: _t("설비/시설"), en: "Equipment and facility" },
    material_supplier_control: { ko: _t("원자재/공급업체 관리"), en: "Material and supplier control" },
    contamination_control: { ko: _t("오염/교차오염 관리"), en: "Contamination control" },
    validation_qualification: { ko: _t("밸리데이션/적격성평가"), en: "Validation and qualification" },
    stability_storage: { ko: _t("안정성/보관"), en: "Stability and storage" },
    labeling_packaging: { ko: _t("표시/포장"), en: "Labeling and packaging" },
    regulatory_reporting: { ko: _t("규제보고/변경관리"), en: "Regulatory reporting and change control" },
    training_personnel: { ko: _t("교육/작업자"), en: "Training and personnel" },
    other_quality_system: { ko: _t("기타 품질시스템"), en: "Other quality system" },
  };

  function showState(which) {
    loadingEl.hidden = which !== "loading";
    errorEl.hidden = which !== "error";
    notfoundEl.hidden = which !== "notfound";
    contentEl.hidden = which !== "content";
    if (lookupEl) lookupEl.hidden = which !== "lookup";
    // [업체 축 2026-12-16] 정적 업체 목록은 이름으로 찾는 첫 화면에서만 보인다(조회 결과 화면에서는 숨김).
    var indexEl = document.getElementById("fp-index");
    if (indexEl) indexEl.hidden = which !== "lookup";
  }

  function el(tag, className, text) {
    var e = document.createElement(tag);
    if (className) e.className = className;
    if (text !== undefined && text !== null && text !== "") e.textContent = text;
    return e;
  }

  // [firm_name 엔티티 디코드 M5] findings.js/trends.js 의 동명 헬퍼와 동일 계약(별도
  // 파일이라 재사용 불가, 계약만 복제) — DB firm_name(=display_name)에 &amp;/&#039; 가
  // 이미 이스케이프된 채로 저장된 행을 표시 직전(textContent 대입 전)에만 되돌린다.
  function decodeFirmDisplay(s) {
    return String(s || "").replace(/&amp;/g, "&").replace(/&#039;/g, "'");
  }

  // 전 페이지 공용 관례(§ 관례) — 숫자 표기는 toLocaleString("ko-KR").
  function fmtNum(n) {
    return Number(n || 0).toLocaleString("ko-KR");
  }

  function makeClickableRow(node, ariaLabel, onActivate) {
    node.setAttribute("role", "button");
    node.tabIndex = 0;
    node.setAttribute("aria-label", ariaLabel);
    node.addEventListener("click", onActivate);
    node.addEventListener("keydown", function (ev) {
      if (ev.key === "Enter" || ev.key === " " || ev.key === "Spacebar") {
        ev.preventDefault();
        onActivate();
      }
    });
  }

  // 카테고리 바 클릭 → 검색 페이지 필터 링크(trends.js findingsHref 와 동일 계약 —
  // findings.js 의 URL_KEYS.category_code="cat" 을 그대로 따른다).
  // [맥락 유지 2026-08-26] 카테고리만 넘기면 업체 조건이 사라져 전체 코퍼스로 떨어진다
  // (검색 RPC 엔 구조적 업체 필터가 없다 — firm_name 은 자유 검색 blob 에만 있다).
  // q=업체명을 함께 실어 "이 업체 + 이 카테고리"로 착지시킨다 — findings.js 대시보드
  // 업체 행(state.q=업체명)이 쓰는 것과 같은 관용구다. q 값은 **원문 display_name**
  // (엔티티 미해제)이어야 DB blob 과 부분일치가 성립한다(decodeFirmDisplay 금지).
  function findingsHref(paramKey, value, qValue) {
    var href = root + "findings/index.html?" + paramKey + "=" + encodeURIComponent(value);
    if (qValue) href += "&q=" + encodeURIComponent(qValue);
    return href;
  }

  // [12-30] 이름 칸이 잘못 저장돼 있던 문서(251줄)를 고치면서 업체 키가 바뀐 세 곳 — 옛 주소를 새 이름으로 잇는다.
  // 나머지 옛 키는 그대로이거나 서버의 별칭이 잇는다(web/data_fixes/firm_name_fei_1228 전수).
  var MOVED_KEYS = {
    "1021343": "hospira",
    "1950222": "meridian medical technologies a pfizer",
    "&quot;&quot;imprimisrx pharmacy": "imprimisrx pharmacy"
  };
  function getFirmKeyParam() {
    if (typeof URLSearchParams === "undefined") return "";
    var u = new URLSearchParams(location.search), k = (u.get("key") || "").trim();
    if (!Object.prototype.hasOwnProperty.call(MOVED_KEYS, k)) return k;
    u.set("key", MOVED_KEYS[k]);
    try { history.replaceState(null, "", location.pathname + "?" + u.toString() + (location.hash || "")); } catch (e) { /* 주소는 옛것이어도 화면은 새 이름 */ }
    return MOVED_KEYS[k];
  }

  // ── 스탯 스트립 ──────────────────────────────────────────────────────────
  function buildStat(num, label) {
    var block = el("div", "fp-stat");
    block.appendChild(el("span", "fp-stat-num", num));
    block.appendChild(el("span", "fp-stat-lbl", label));
    return block;
  }

  // 하루뿐이면 날짜를 한 번만 적는다(2026-12-29).
  function dateSpan(a, b) { return a === b ? a : a + " ~ " + b; }

  function renderStats(totals) {
    statsEl.innerHTML = "";
    statsEl.appendChild(buildStat(fmtNum(totals.findings), _t("총 지적")));
    statsEl.appendChild(buildStat(fmtNum(totals.documents), _t("문서")));
    // [P1 해석층] 문서당 지적 — 원시 건수만 보면 **실사를 많이 받은 곳이 무조건 커 보인다**.
    // 문서 수로 나눈 값을 나란히 둬 규모와 밀도를 갈라 읽게 한다(반올림 소수 1자리).
    var docs = Number(totals.documents) || 0;
    var finds = Number(totals.findings) || 0;
    if (docs > 0) {
      statsEl.appendChild(buildStat((Math.round((finds / docs) * 10) / 10).toFixed(1), _t("문서당 지적")));
    }
    var period = dateSpan(totals.first_seen || "?", totals.last_seen || "?");
    statsEl.appendChild(buildStat(period, _t("공개 기간")));
    statsEl.appendChild(buildStat(fmtNum(totals.public_findings), _t("국문 열람 가능")));
  }

  // ── [P1 해석층] 프로파일 안 좁히기 상태 ──────────────────────────────────────
  // 065 가 documents[].categories 를 주기 전에는 이 프로파일을 벗어나 검색으로 나가야
  // 했다(?cat=&q=이름 — 표기 변형 문서를 놓치는 우회). 이제 같은 화면에서 좁힌다.
  // 065 미적용 라이브·구버전 응답이면 categories 가 없으므로 filterable=false 로 떨어져
  // 종전 링크 동작을 그대로 유지한다(조용한 하위호환 — 프로파일 본기능 무장애).
  var activeCat = null;
  var LAST_DOCS = [];
  var LAST_HC = {};   // [229] 캐나다 실사 보고서의 시설 이름·도시 {raw_signal_id: {name, city, state}}
  // [P1.5-3] 실사 응답은 프로파일 렌더 **뒤에** 별도 RPC 로 도착한다(063).
  // 도착 전에는 문서만 그리고, 도착하면 같은 목록을 다시 그린다. null = 아직
  // 모름(또는 실패) — 0건과 구분해야 "확인된 기록 없음" 문장을 언제 쓸지 갈린다.
  var LAST_INSP = null;
  // [202 2026-12-23] 업체 사건(firm_event_timeline) — 일어난 날 순서·같은 실사 묶음·수입경보.
  // null = 아직 모름(또는 실패·202 미적용) → 종전 목록(문서+실사)을 그대로 그린다(배포 순서 무관).
  var LAST_EVENTS = null;
  // [203 2026-12-24] 국내(식약처) 기록 — firm_mfds_timeline(회수·행정처분·GMP 실사 + 오늘 기준 유효한 적합판정).
  // null = 아직 모름(또는 실패·203 미적용) → 국내 칸 없이 종전 화면 그대로(배포 순서 무관).
  var LAST_MFDS = null;
  var LAST_SITE = null;         // [219] 같은 공장(FEI)의 다른 기관 기록 — 없으면 종전 화면 그대로
  var LAST_NAME = "";
  var filterable = false;

  function catLabel(code) {
    var label = CATEGORY_LABELS[code];
    return label ? label.ko : code;
  }

  function docHasCat(doc, code) {
    var cats = doc && doc.categories;
    return !!(cats && cats.length && cats.indexOf(code) !== -1);
  }

  function setActiveCat(code) {
    activeCat = activeCat === code ? null : code;
    renderCategories(LAST_CATS, LAST_NAME);
    renderFilter();
    renderTimeline();
    if (docsEl && activeCat && docsEl.scrollIntoView) docsEl.scrollIntoView({ block: "nearest" });
  }

  // 활성 필터 칩 — 해제(×)와 "검색에서 보기"(종전 우회 경로)를 함께 둔다. 프로파일 안
  // 좁히기가 기본이고, 전체 코퍼스에서 같은 분류를 보고 싶을 때만 밖으로 나간다.
  function renderFilter() {
    if (!filterEl) return;
    filterEl.innerHTML = "";
    if (!activeCat) { filterEl.hidden = true; return; }
    filterEl.hidden = false;
    var shown = LAST_DOCS.filter(function (d) { return docHasCat(d, activeCat); }).length;
    var chip = document.createElement("button");
    chip.type = "button";
    chip.className = "fp-filter-chip";
    chip.appendChild(el("span", null, _t("{cat} · 문서 {n}건", { cat: catLabel(activeCat), n: fmtNum(shown) })));
    chip.appendChild(el("span", "x", "×"));
    chip.setAttribute("aria-label", _t("{cat} 필터 해제", { cat: catLabel(activeCat) }));
    chip.addEventListener("click", function () { setActiveCat(activeCat); });
    filterEl.appendChild(chip);
    var out = document.createElement("a");
    out.className = "fp-filter-out";
    out.href = findingsHref("cat", activeCat, LAST_NAME);
    out.textContent = _t("전체 지적사항에서 보기 →");
    filterEl.appendChild(out);
    // [P1.5-3] 분류 필터는 문서에만 적용된다 — 실사에는 분류가 없어
    // 시간축에서 빠진다. 그 사실을 말하지 않으면 "이 업체는 실사 기록이 없다"로
    // 오독된다(부재 어휘 규율). 실사가 없는 업체에서는 아무 말도 하지 않는다.
    var tally = inspTally(), inspN = tally.total + tally.other;
    if (inspN > 0) {
      filterEl.appendChild(el("span", "fp-filter-side",
        _t("실사 {n}건은 분류가 없어 이 필터에서 제외됩니다", { n: fmtNum(inspN) })));
    }
  }

  // ── 분류 구성(상위 분류 코럴 농도 바) ────────────────────────────────────────
  // filterable 이면 <button>(프로파일 안 좁히기), 아니면 종전 <a>(검색으로).
  function buildCatRow(entry, maxCnt, firmName, total, rest) {
    var row = document.createElement(filterable ? "button" : "a");
    row.className = "fp-cat-row";
    if (filterable) {
      row.type = "button";
      row.setAttribute("aria-pressed", activeCat === entry.category_code ? "true" : "false");
      row.addEventListener("click", function () { setActiveCat(entry.category_code); });
    } else {
      row.href = findingsHref("cat", entry.category_code, firmName);
    }
    row.appendChild(el("span", "fp-cat-label", catLabel(entry.category_code)));
    var track = document.createElement("div");
    track.className = "fp-cat-track" + (rest ? " none" : "");   // 기타 줄은 빈 막대도 그리지 않는다
    if (!rest) {
      var bar = document.createElement("div");
      bar.className = "fp-cat-bar";
      var ratio = maxCnt > 0 ? entry.cnt / maxCnt : 0;
      bar.style.transform = "scaleX(" + Math.min(1, Math.max(0.02, ratio)) + ")";
      track.appendChild(bar);
    }
    row.appendChild(track);
    row.appendChild(el("span", "fp-cat-count", _t("{n}건", { n: fmtNum(entry.cnt) })));
    // [P1 해석층] 구성비 — "51건"이 이 업체 안에서 어느 정도인지를 같이 적는다.
    if (total > 0) {
      row.appendChild(el("span", "fp-cat-share", Math.round((entry.cnt / total) * 100) + "%"));
    }
    return row;
  }

  var LAST_CATS = [];

  function renderCategories(byCategory, firmName) {
    LAST_CATS = byCategory || [];
    catEl.innerHTML = "";
    if (!LAST_CATS.length) {
      catEl.appendChild(el("p", "fp-empty", _t("표시할 데이터가 없습니다.")));
      return;
    }
    // RPC 가 이미 cnt desc 로 정렬해 반환한다(013 by_category 계약) — 재정렬 없음.
    // [미분류 막대 2026-11-12] 캐치올('기타 품질시스템')은 막대 순위에서도 뺀다 — 분류된 것만
    // 길이를 견주고, 캐치올은 맨 아래 막대 없는 한 줄로 둔다(건수·비중은 그대로). 가장 긴
    // 막대가 '분류 안 됨'이면 화면이 약점을 머리기사로 만든다(UI/UX 점검 11-11).
    var ranked = LAST_CATS.filter(function (c) { return c.category_code !== CATCH_ALL; });
    var rest = LAST_CATS.filter(function (c) { return c.category_code === CATCH_ALL; });
    var maxCnt = (ranked[0] && ranked[0].cnt) || 1;
    var total = LAST_CATS.reduce(function (s, c) { return s + (Number(c.cnt) || 0); }, 0);
    ranked.forEach(function (c) {
      catEl.appendChild(buildCatRow(c, maxCnt, firmName, total, false));
    });
    rest.forEach(function (c) {
      catEl.appendChild(buildCatRow(c, maxCnt, firmName, total, true));
    });
    renderCatNote(LAST_CATS, total);
  }

  // ★[P1 해석층] 캐치올 분류는 **순위 문장과 반복 목록에서 뺀다**(막대와 분모에는 남긴다).
  // "이 업체에서 가장 많이 확인된 영역 = 기타 품질시스템"은 그 업체의 성질이 아니라
  // **분류기 상태**를 말하는 문장이라 조치로 이어지지 않는다. 트렌드 면(#810)이 이미 세운
  // 규율을 프로파일에도 그대로 적용한다. 라이브 프리뷰에서 두 프로파일 모두 1위가 기타로 나와 잡았다.
  // [2026-12-25] 순위 문장 뒤의 "뺐습니다" 설명은 화면에서 걷었다(화면에 설명 문단을 두지 않는다).
  // 뺀 건수는 막대 아래 기타 줄에 그대로 보이고, 비율의 분모에도 들어 있다.
  var CATCH_ALL = "other_quality_system";

  // [P1 해석층] 숫자 위의 한 문장 — 가장 많이 확인된 영역과 그 비중을 말로 적는다.
  function renderCatNote(cats, total) {
    if (!catNoteEl) return;
    catNoteEl.innerHTML = "";
    if (!cats.length || !total) return;
    var ranked = cats.filter(function (c) { return c.category_code !== CATCH_ALL; });
    if (ranked.length) {
      var top = ranked[0];
      catNoteEl.appendChild(document.createTextNode(_t("공개된 문서에서 가장 많이 확인된 영역은 ")));
      catNoteEl.appendChild(el("b", null, catLabel(top.category_code)));
      catNoteEl.appendChild(document.createTextNode(
        _t("입니다({n}건 · 전체의 {pct}%).", { n: fmtNum(top.cnt), pct: Math.round((top.cnt / total) * 100) })
      ));
    }
    if (filterable) {
      catNoteEl.appendChild(document.createTextNode(
        _t(" 줄을 누르면 아래 문서 이력이 그 분류로 좁혀집니다.")
      ));
    }
  }

  // ── [P1 해석층] 반복 확인된 영역(065 repeats) ────────────────────────────────
  // 누적 합계로는 "한 번에 몰린 것"과 "여러 번 되풀이된 것"이 구분되지 않는다. 여기서는
  // 서로 다른 문서 수로 세므로, 같은 문서 안의 다건은 반복이 아니다.
  function renderRepeats(repeats) {
    if (!repBlockEl || !repEl) return;
    var all = repeats || [];
    // 캐치올은 목록에서 뺀다(위 renderCatNote 와 같은 이유) — 대신 뺐다는 사실을 적는다.
    var rows = all.filter(function (r) { return r.category_code !== CATCH_ALL; });
    var dropped = all.filter(function (r) { return r.category_code === CATCH_ALL; })[0];
    if (!rows.length) { repBlockEl.hidden = true; return; }
    repBlockEl.hidden = false;
    if (repNoteEl) {
      repNoteEl.textContent =
        _t("서로 다른 문서 2건 이상에서 다시 확인된 영역입니다. 같은 문서 안에서 여러 건이 잡힌 것은 반복으로 세지 않습니다.") +
        (dropped ? _t(" {cat}(문서 {n}건)은 세부 분류 전이라 뺐습니다.",
          { cat: catLabel(CATCH_ALL), n: fmtNum(dropped.documents) }) : "");
    }
    repEl.innerHTML = "";
    rows.forEach(function (r) {
      var row = el("div", "fp-rep-row");
      row.appendChild(el("span", "fp-rep-name", catLabel(r.category_code)));
      row.appendChild(el("span", "fp-rep-docs", _t("문서 {n}건", { n: fmtNum(r.documents) })));
      var years = document.createElement("span");
      years.className = "fp-rep-years";
      (r.years || []).forEach(function (y) { years.appendChild(el("span", "fp-rep-year", y)); });
      row.appendChild(years);
      repEl.appendChild(row);
    });
  }

  // ── 연도 추이(간단 막대) ─────────────────────────────────────────────────
  function renderYears(byYear) {
    yearEl.innerHTML = "";
    if (!byYear.length) {
      yearEl.appendChild(el("p", "fp-empty", _t("표시할 데이터가 없습니다.")));
      return;
    }
    var maxCnt = byYear.reduce(function (m, y) { return Math.max(m, y.cnt); }, 0) || 1;
    var wrap = document.createElement("div");
    wrap.className = "fp-year-bars";
    byYear.forEach(function (y) {
      var col = document.createElement("div");
      col.className = "fp-year-col";
      var barwrap = document.createElement("div");
      barwrap.className = "fp-year-barwrap";
      var bar = document.createElement("div");
      bar.className = "fp-year-bar";
      bar.style.height = Math.max(4, Math.round((y.cnt / maxCnt) * 100)) + "%";
      barwrap.appendChild(bar);
      col.appendChild(barwrap);
      col.appendChild(el("span", "fp-year-lbl", y.year));
      col.appendChild(el("span", "fp-year-count", fmtNum(y.cnt)));
      wrap.appendChild(col);
    });
    yearEl.appendChild(wrap);
  }

  // ── 문서 이력 + 인라인 확장(anon REST, RLS 공개 게이트 통과분만) ────────────────
  // ★[2026-09-18] evidence_url 이 이 목록에 없어서 **프로파일에서 규제기관 원문으로
  //   나가는 간선이 하나도 없었다** — 화면의 "원문 보기" 접기는 문서가 아니라 수집
  //   당시 기록된 문장이라, 사용자가 실사 공문 자체를 보려면 검색으로 되돌아 나가야
  //   했다(라이브 문의로 확인). 정적 페이지(문서·분야·조항)는 이미 전부 원문 링크를
  //   달고 있었고 런타임 화면 둘만 빠져 있었다. RPC(findings_firm_profile)의 문서
  //   목록에는 이 값이 없으므로 **지적 조회에 열을 하나 더해** 문서 단위로 세운다 —
  //   RPC 반환 shape 을 바꾸면 배포 창이 열린다(가산만 한다는 기존 규율).
  var OBS_FIELDS = [
    "finding_id", "category_code", "category_label_ko",
    "finding_text", "finding_text_ko", "cfr_refs", "mfds_refs",
    "evidence_url", "document_id",
  ];

  function fetchDocObservations(rawSignalId) {
    var cols = OBS_FIELDS.join(",");
    var endpoint = url.replace(/\/$/, "") + "/rest/v1/findings?select=" +
      encodeURIComponent(cols).replace(/%2C/g, ",") +
      "&raw_signal_id=eq." + encodeURIComponent(rawSignalId) +
      "&order=finding_id.asc";
    return _fetchT(endpoint, {
      headers: { apikey: key, Authorization: "Bearer " + key },
    }).then(function (r) {
      if (!r.ok) throw new Error("findings fetch " + r.status);
      return r.json();
    });
  }

  // 단순화한 국문+원문 details 카드 — findings.js buildCard() 의 본문/원문 접기/refs
  // 규칙을 이 페이지 전용으로 축약한 것(별도 정적 자산이라 함수 재사용 불가, 계약만 복제).
  function buildObsCard(row) {
    var card = el("article", "fp-obs");
    var label = CATEGORY_LABELS[row.category_code];
    // 분류 라벨은 사전을 타는 표(`label.ko` 가 _t() 라 영어에서 영문으로 나온다).
    // 표에 없는 코드일 때의 폴백은 DB 의 한국어 라벨이라, 영어 화면에는 싣지 않는다
    // — 라벨 하나를 잃는 것보다 영어 화면에 한국어를 남기는 쪽이 나쁘다(손목록이 낡으면
    // 여기로 샌다).
    var fallbackCat = row.category_label_ko || "";
    var catText = label ? label.ko
      : (_isEn && _HANGUL.test(fallbackCat) ? "" : fallbackCat);
    if (catText) card.appendChild(el("p", "fp-obs-cat", catText));

    // [다국어 3단계] 본문은 읽는 언어 먼저(영어판=규제기관 원문), 접기는 반대편.
    var mainText = _bodyText(row);
    if (mainText) {
      card.appendChild(el("p", "fp-obs-text", mainText));
      if (_isEn && _HANGUL.test(mainText)) _sawKoreanBody = true;
    }

    var altText = _altText(row);
    if (altText) {
      var details = document.createElement("details");
      details.className = "fp-obs-orig";
      var summary = document.createElement("summary");
      // ★[2026-09-06] 한국어 화면의 라벨이 원문을 **영문이라고 단정**하고 있었다.
      //   식약처 지적은 원문이 한국어라(공개 지적의 8.4%) "원문 보기 (영문)"을 펼치면
      //   한국어가 나온다 — 라이브에서 동성제약(주) 프로파일이 실제로 그랬다. 토글
      //   자체는 쓸모가 있다(본문은 정리된 국문, 이쪽은 기록 그대로라 내용이 다르다).
      //   없앨 것이 아니라 **재서 말하면 된다** — 목록이 아니라 그 글에 한글이 있는가로.
      summary.textContent = _isEn ? _t("국문 번역 보기")
        : (_HANGUL.test(altText) ? _t("원문 그대로 보기") : _t("원문 그대로 보기 (영문)"));
      details.appendChild(summary);
      details.appendChild(el("p", null, altText));
      card.appendChild(details);
    }

    var refs = ([]).concat(row.cfr_refs || [], row.mfds_refs || []);
    if (refs.length) {
      var refsWrap = el("div", "fp-obs-refs");
      refs.forEach(function (r) { if (r) refsWrap.appendChild(el("span", "fp-obs-ref", r)); });
      card.appendChild(refsWrap);
    }
    return card;
  }

  // http(s) 만 통과시킨다 — findings.js safeUrl() 과 같은 계약(별도 정적 자산이라
  // import 불가, 계약만 복제하는 기존 관례). javascript: 같은 스킴이 href 에 닿지
  // 않게 하는 것이 전부다.
  // ── [문서 페이지 간선] 정적 문서 페이지(findings/doc/{id}/)가 **실제로 있는**
  // 문서에만 링크한다 — 임계 미달 문서까지 링크하면 404 다. 아래 사본은 grm_i18n.
  // JS_DOC_PAGES_SHIM 정본의 바이트 동일 복제이고(세 자산 공유 계약, lint 가 강제),
  // 멤버십을 못 받으면 링크 없이 목록만 그대로 뜬다.
  var _DOC_PAGES = null;
  var _docPagesPromise = null;
  function _fetchDocPages(assetRoot) {
    if (_docPagesPromise) return _docPagesPromise;
    _docPagesPromise = fetch(assetRoot + "assets/doc-pages.json")
      .then(function (r) {
        if (!r.ok) throw new Error("doc-pages " + r.status);
        return r.json();
      })
      .then(function (data) {
        if (!data || data.schema !== "grm-doc-pages/v1" ||
            !Array.isArray(data.document_ids)) return null;
        var map = {};
        data.document_ids.forEach(function (id) { if (id) map[id] = id; });
        var odd = data.slug_by_document_id;
        if (odd && typeof odd === "object") {
          Object.keys(odd).forEach(function (id) { if (odd[id]) map[id] = odd[id]; });
        }
        if (_isEn && Array.isArray(data.ko_only_document_ids)) {
          data.ko_only_document_ids.forEach(function (id) { delete map[id]; });
        }
        _DOC_PAGES = map;
        return map;
      })
      .catch(function () { return null; });
    return _docPagesPromise;
  }
  function _docPageHref(root, documentId) {
    var id = String(documentId || "");
    var slug = (id && _DOC_PAGES) ? _DOC_PAGES[id] : "";
    if (!slug) return "";
    return root + "findings/doc/" + encodeURIComponent(slug) + "/";
  }

  function safeUrl(u) {
    var s = (u || "").trim().toLowerCase();
    return s.indexOf("http://") === 0 || s.indexOf("https://") === 0;
  }

  // 문서 단위 사실이라 지적마다가 아니라 **문서 하나에 링크 하나**다(published_date·
  // inspector_names 를 대표값으로 쓰는 findings.js buildDocHead() 와 같은 규율).
  // 값이 없으면 요소를 만들지 않는다 — 빈 라벨·자리표시자를 만들지 않는다.
  function buildSourceLink(rows) {
    var href = "";
    for (var i = 0; i < rows.length; i++) {
      if (rows[i] && safeUrl(rows[i].evidence_url)) { href = rows[i].evidence_url; break; }
    }
    var docHref = "";
    for (var j = 0; j < rows.length && !docHref; j++) {
      if (rows[j]) docHref = _docPageHref(root, rows[j].document_id);
    }
    if (!href && !docHref) return null;
    var p = el("p", "fp-obs-src");
    if (href) {
      var a = document.createElement("a");
      a.href = href;
      a.target = "_blank";
      a.rel = "noopener noreferrer";
      var icon = document.createElement("i");
      icon.className = "ti ti-external-link";
      icon.setAttribute("aria-hidden", "true");
      a.appendChild(icon);
      a.appendChild(document.createTextNode(_t("규제기관 공개 원문 보기")));
      p.appendChild(a);
    }
    // 문서 페이지는 같은 지적을 실사일·조항·같은 업체의 다른 기록과 함께 한 장에
    // 담는다(정적 페이지가 있는 문서만 — 없으면 이 링크만 빠진다).
    if (docHref) {
      var d = document.createElement("a");
      d.className = "fp-obs-docpage";
      d.href = docHref;
      d.appendChild(document.createTextNode(_t("이 문서의 지적 전체 보기")));
      var dIcon = document.createElement("i");
      dIcon.className = "ti ti-arrow-right";
      dIcon.setAttribute("aria-hidden", "true");
      d.appendChild(dIcon);
      p.appendChild(d);
    }
    return p;
  }

  function renderDocDetailLoading(container) {
    container.innerHTML = "";
    container.appendChild(el("p", "fp-doc-detail-loading", _t("불러오는 중…")));
  }

  function renderDocDetailError(container) {
    container.innerHTML = "";
    container.appendChild(el("p", "fp-doc-detail-empty", _t("지적사항을 불러오지 못했습니다.")));
  }

  function renderDocDetail(container, rows) {
    container.innerHTML = "";
    if (!Array.isArray(rows) || !rows.length) {
      container.appendChild(el("p", "fp-doc-detail-empty", _t("공개된 지적사항이 없습니다.")));
      return;
    }
    _sawKoreanBody = false;
    rows.forEach(function (row) { container.appendChild(buildObsCard(row)); });
    // ★[2026-09-06] 영어 화면에 한국어 원문 지적이 섞이면 **감추지 말고 밝힌다** —
    //   식약처 실사기록은 원문이 한국어라 번역본이 따로 없다. 사이트의 다른 다섯 곳
    //   (용어사전 출처·자료실 제목·갱신 스트립·브리프 이름/인용·검색 결과)과 같은 규율.
    if (_isEn && _sawKoreanBody) {
      container.insertBefore(
        el("p", "fp-obs-ko-note",
           _t("이 문서는 한국 규제기관 기록이라 지적 원문이 한국어로 표시됩니다.")),
        container.firstChild);
    }
    // 원문 링크는 **맨 위**다(문서 페이지가 머리에 두는 것과 같은 자리) — 아래 카드는
    // 우리가 옮기고 분류한 것이고, 판단의 근거는 그 문서 자체이기 때문이다.
    var src = buildSourceLink(rows);
    if (src) container.insertBefore(src, container.firstChild);
  }

  // [2026-12-29] 문서 종류 이름 — 저장된 source 는 영문이라 화면에서만 옮긴다. 표에 없는 값은 그대로 둔다.
  function docName(source) {
    return source === "FDA 483" ? _t("FDA 483")
      : source === "FDA Warning Letter" ? _t("FDA 경고서한")
      : source === "Health Canada Inspection" ? _t("캐나다 실사 보고서")
      : source === "EU GMP NCR (EudraGMDP)" ? _t("EU GMP 비준수")
      : source === "MHRA GMP NCR" ? _t("UK GMP 비준수")
      : source === "MFDS" ? _t("식약처") : source || "";
  }

  function buildDocRow(doc, place) {
    var row = document.createElement("div");
    row.className = "fp-doc-row";

    var main = document.createElement("div");
    main.className = "fp-doc-row-main";
    main.appendChild(el("span", "fp-doc-date", doc.published_date || ""));
    main.appendChild(el("span", "fp-tl-when", _t("공개")));      // [P1.5-3] 날짜 종류
    main.appendChild(el("span", "fp-tl-kind", _t("문서{s}", { n: 1 })));
    if (doc.source) main.appendChild(el("span", "fp-b", docName(doc.source)));
    if (place) {
      var site = evSiteLine({ site: place }, false, false).firstChild;   // 이력 줄과 같은 '이름 도시, 주'
      site.style.flex = "0 1 auto";
      site.style.maxWidth = "calc(100% - 120px)";   // 휴대폰에서 건수와 펼침 표시가 같은 줄에 남게
      main.appendChild(site);
    }

    var canExpand = (doc.public_obs_cnt || 0) > 0;
    var obsCnt = doc.obs_cnt || 0;
    // [완역 자동 전환] 문서의 지적이 전부 국문 열람 가능하면 병기 괄호가 동어반복이자
    // 미번역이 남은 듯한 인상만 주므로 생략 — 일부만 공개된 문서(신규 수집 직후 등)에만
    // "(국문 열람 가능 M건)"을 남긴다.
    var partiallyPublic = canExpand && (doc.public_obs_cnt || 0) < obsCnt;
    var countText = _t("지적 {n}건", { n: fmtNum(obsCnt) }) +
      // 병기 괄호 앞에 공백 하나 — 영어에서 "5 findings(3 available)" 처럼 붙어버리는 것을 막는다.
      (partiallyPublic ? " " + _t("(국문 열람 가능 {n}건)", { n: fmtNum(doc.public_obs_cnt) }) : "");
    // [219] obs_cnt 가 null 이면 결과서 표를 다 읽었는지 확인하지 못한 문서다 — 모자란 건수를 적지 않는다.
    if (doc.obs_cnt !== null) main.appendChild(el("span", "fp-doc-count", countText));

    var detail = document.createElement("div");
    detail.className = "fp-doc-detail";
    detail.hidden = true;

    if (canExpand) {
      main.appendChild(el("span", "fp-doc-chev", "▸"));
      var loaded = false;
      makeClickableRow(main, _t("{source} {date} 지적사항 펼치기", { source: docName(doc.source), date: doc.published_date || "" }),
        function () {
          var open = row.classList.toggle("open");
          detail.hidden = !open;
          if (open && !loaded) {
            loaded = true;
            renderDocDetailLoading(detail);
            fetchDocObservations(doc.raw_signal_id)
              .then(function (rows) { renderDocDetail(detail, rows); })
              .catch(function () { renderDocDetailError(detail); loaded = false; });
          }
        });
    } else {
      row.classList.add("disabled");
      main.appendChild(el("span", "fp-doc-pending", _t("국문 번역 대기 중")));
    }

    row.appendChild(main);
    row.appendChild(detail);
    return row;
  }

  // [P1.5-3] 규제 이력 — 문서(공개일)와 실사(실사 종료일)를 한 시간축에 내림차순으로.
  // ★분류 필터는 **문서에만** 적용된다. 실사에는 분류가 없으므로, 필터가 걸리면 실사
  //   행은 빠지고 그 사실을 칩 옆 문장이 말한다 — 조용히 빠지면 "이 업체는 실사 기록이
  //   없다"로 오독된다(부재 어휘 규율).
  // ★정렬은 날짜 문자열(YYYY-MM-DD) 사전순 = 시간순. 날짜가 빈 행은 맨 뒤로 보낸다
  //   (없는 날짜를 0000 으로 채워 맨 앞에 두면 가장 오래된 사건처럼 보인다).
  function timelineEntries() {
    var out = [];
    (LAST_DOCS || []).forEach(function (d) {
      if (activeCat && !docHasCat(d, activeCat)) return;
      out.push({ at: d.published_date || "", build: function () { return buildDocRow(d, LAST_HC[d.raw_signal_id]); } });
    });
    if (!activeCat) {
      ((LAST_INSP && LAST_INSP.inspections) || []).forEach(function (r) {
        out.push({
          at: r.inspection_end_date || "",
          build: function () { return buildInspRow(r); },
        });
      });
    }
    out.sort(function (a, b) {
      if (!a.at) return 1;
      if (!b.at) return -1;
      return a.at < b.at ? 1 : (a.at > b.at ? -1 : 0);
    });
    return out;
  }

  // ── [202 2026-12-23] 규제 이력(사건 순) ─────────────────────────────────────
  // 싣는 기준(화면에는 쓰지 않는다 — 대표 지시 "설명은 빼라", 기준은 여기와 202 주석·PR 에):
  //   실사·483 은 공장 번호(FEI)로 이어진 것만, 경고서한은 이 화면의 공개 문서와 같은 것만,
  //   수입경보는 사건 업체 키·국가가 완전히 같고 같은 이름·국가의 다른 공장이 화면 밖에 없을 때만.
  // ★같은 실사의 483 은 그 실사 안에 넣는다(same_inspection_as = "같은 실사", 인과 아님).
  // ★화면 문서 중 사건으로 잡히지 않은 것(식약처·WHO 등, FEI 로 못 이은 483)과 사건에 없는
  //   실사도 **빠뜨리지 않고** 종전 행으로 같은 시간축에 둔다 — 새 화면이 정보를 줄이면 안 된다.
  // ★날짜는 그 날짜의 뜻과 함께 둔다: 실사 종료 · 공개 · 등재.
  function evWhen(e) {
    if (e.kind === "fda_import_alert") return _t("등재");
    if (e.kind === "fda_warning_letter") return _t("공개");
    if (e.kind === "fda_483" && !e.occurred_on) return _t("공개");
    if ((e.kind === "eu_ncr" || e.kind === "uk_ncr") && !e.inspected_on) return _t("공개");
    return _t("실사 종료");
  }

  // [228 2026-12-28] 이름 견주기 — 시설번호로만 이어진 실사에 'FDA 등록 이름'을 적을지 정한다. 애매하면 적는다.
  //   같은 이름: 법인 표기·공장 번호·제약 업종어를 떼면 같다 / 한쪽 낱말 묶음이 다른 쪽에 통째로 들어 있다(dba·지점 이름)
  //             / 붙여 쓴 글자가 한 자(12자 이상은 두 자)까지만 다르다(철자 차이).
  function nameWords(s) {
    s = decodeFirmDisplay(s).replace(/&quot;/g, " ").toLowerCase();
    if (s.normalize) s = s.normalize("NFD").replace(/[\u0300-\u036f]/g, "");
    return s.replace(/['’`.]/g, "").replace(/&/g, " and ")
      .replace(/\b(?:unit|cto|plant|site)\s*[-–—]*\s*(?:no\s*)?(?:\d+|[ivx]+)\b/g, " ")
      .replace(/[^a-z0-9가-힣]+/g, " ").split(" ").filter(function (w) {
        return w && !/^(?:inc|incorporated|llc|ltd|limited|co|corp|corporation|company|lp|llp|pllc|pvt|private|plc|pc|gmbh|ag|kg|sa|sas|srl|spa|bv|nv|as|pty|sdn|bhd|the|and|dba|pharma|pharm|pharmaceutical|pharmaceuticals|lab|labs|laboratory|laboratories)$/.test(w);
      });
  }
  function near(a, b) {
    var max = Math.min(a.length, b.length) >= 12 ? 2 : (Math.min(a.length, b.length) >= 6 ? 1 : 0);
    if (Math.abs(a.length - b.length) > max) return false;
    var row = [], i, j;
    for (j = 0; j <= b.length; j++) row[j] = j;
    for (i = 1; i <= a.length; i++) {
      var diag = row[0];
      row[0] = i;
      for (j = 1; j <= b.length; j++) {
        var up = row[j];
        row[j] = Math.min(up + 1, row[j - 1] + 1, diag + (a[i - 1] === b[j - 1] ? 0 : 1));
        diag = up;
      }
    }
    return row[b.length] <= max;
  }
  function sameFirmName(a, b) {
    var x = nameWords(a), y = nameWords(b);
    if (!x.length || !y.length) return false;
    var s = " " + x.join(" ") + " ", t = " " + y.join(" ") + " ";
    if (s.indexOf(t) >= 0 || t.indexOf(s) >= 0) return true;
    var a1 = x.join(""), b1 = y.join(""), cut = a1.length < b1.length ? a1 : b1, long = cut === a1 ? b1 : a1;
    if (cut.length >= 8 && (long.indexOf(cut) === 0 || long.slice(-cut.length) === cut)) return true;   // 띄어쓰기만 다름
    return near(a1, b1);
  }
  // FDA 실사 자료의 이름은 실사 당시가 아니라 지금 등록된 이름이다 → '당시 이름'이라고 적지 않는다.
  function otherName(e) {
    var names = LAST_EVENTS && LAST_EVENTS.names;
    if (!names || !e || !e.fei || !e.site || !e.site.name) return "";
    // 483·경고서한 줄의 공장 이름도 실사 자료의 것이다. 이어진 서한(doc)의 이름은 받는 회사라 그대로 둔다.
    if (!(e.kind === "fda_inspection" ? e.other_name === true : (e.kind === "fda_483" || (e.kind === "fda_warning_letter" && !e.doc)))) return "";
    return names.concat(LAST_NAME ? [LAST_NAME] : []).some(function (n) { return sameFirmName(n, e.site.name); })
      ? "" : decodeFirmDisplay(e.site.name);
  }

  function evSiteLine(e, manySites, oneSite) {
    var other = otherName(e);
    if (oneSite && other) return el("p", "fh-s", _t("FDA 등록 이름: {name}", { name: other }));
    if (oneSite) return null;   // 제조소 하나를 고른 목록 — 줄마다 같은 제조소를 되풀이하지 않는다
    var s = e.site;
    if (s && (s.name || s.city || s.country)) {
      var p = el("p", "fh-s");
      var site = el("span", "fp-insp-site", other ? _t("FDA 등록 이름: {name}", { name: other }) : s.name || "");
      var loc = [s.city, s.state, s.country].filter(Boolean).join(", ");
      if (loc) {
        site.appendChild(document.createTextNode(" "));
        site.appendChild(el("span", "loc", loc));
      }
      p.appendChild(site);
      return p;
    }
    // 공장 번호가 없는 줄(경고서한·수입경보)만, 그리고 공장이 여럿일 때만 "어느 공장인지 모름"을 짧게.
    if (!e.fei && manySites) return el("p", "fh-s", _t("제조소 확인 안 됨"));
    return null;
  }

  // 문서 줄은 **이 화면이 가진 문서**(LAST_DOCS)만 펼칠 수 있게 붙인다. 공장 번호로 이어진 483 이 이 화면
  // 문서 밖이거나 사이트에 공개되지 않은 문서(doc_public=false)면 링크·펼치기 없이 사실 줄만 둔다.
  function evDocBox(doc, head) {
    var box = el("div", "fh-sub");
    if (head) box.appendChild(el("p", "fh-sub-h", head));
    if (doc) box.appendChild(buildDocRow(doc));
    return box;
  }

  function gradeChip(code) {
    code = String(code || "");
    if (!code) return null;
    return el("span", "fp-insp-grade " + code.toLowerCase(),
      code + (INSP_GRADE_KO[code] ? " " + INSP_GRADE_KO[code] : ""));
  }

  // [219 2026-12-28] 같은 공장(FEI)으로 확정된 다른 기관 기록 — 식약처 실사·EU/영국 비준수·수입경보.
  // ★이름만 같은 기록은 오지 않는다(firm_site_match.py: 번지·우편번호까지 맞은 것만).
  // ★이미 화면에 있는 기록이면 줄을 더하지 않고 어느 제조소인지만 붙인다. 수입경보에 공장이 여럿 적혀 있으면
  //   그 한 줄을 한 공장의 것으로 돌리지 않는다(only_site=false → 종전 그대로).
  function siteRecords() { return (LAST_SITE && LAST_SITE.records) || []; }
  function addSiteRecords(items, docById, usedDoc) {
    var byRef = {}, site = {};
    items.forEach(function (it) {
      var e = it.e;
      if (!e) return;
      if (e.fei && e.site && !site[e.fei]) site[e.fei] = e.site;
      var ref = e.source_ref || e.ref;
      if (ref) byRef[ref] = it;
    });
    siteRecords().forEach(function (x) {
      var where = site[x.fei] || { name: x.name || "" };
      var have = byRef[x.source_ref];
      if (x.doc && x.doc.obs_cnt === null && docById[x.source_ref]) {
        docById[x.source_ref] = Object.assign({}, docById[x.source_ref], { obs_cnt: null });
      }
      if (have) {
        if (!have.e.fei && x.only_site) {
          have.e = Object.assign({}, have.e, { fei: x.fei, site: where });
        }
        return;
      }
      var e = Object.assign({}, x, { site: where, ref: x.source_ref });
      if (docById[x.source_ref]) { e.doc = docById[x.source_ref]; usedDoc[x.source_ref] = true; }
      items.push(x.kind === "mfds_gmp_inspection" ? { at: x.at || "", kr: "gmp", e: e } : { at: x.at || "", e: e, kids: [] });
    });
  }

  function historyItems() {
    var ev = (LAST_EVENTS && LAST_EVENTS.events) || [];
    var manySites = Number((LAST_EVENTS && LAST_EVENTS.sites) || 0) > 1;
    var docById = {};
    (LAST_DOCS || []).forEach(function (d) { if (d && d.raw_signal_id) docById[d.raw_signal_id] = d; });
    var usedDoc = {};
    var insp = {};
    var items = [];
    ev.forEach(function (e) {
      if (e.kind === "fda_inspection") {
        var it = { at: e.at || "", e: e, kids: [] };
        insp[e.event_id] = it;
        items.push(it);
      }
    });
    ev.forEach(function (e) {
      if (e.kind === "fda_inspection") return;
      if (e.kind === "fda_483" && e.same_inspection_as && insp[e.same_inspection_as]) {
        insp[e.same_inspection_as].kids.push(e);
      } else {
        items.push({ at: e.at || "", e: e, kids: [] });
      }
      if (e.source_ref && docById[e.source_ref]) usedDoc[e.source_ref] = true;
    });
    // [203] 국내 기록 — 같은 문서(ref = raw_signal_id)의 종전 '문서' 행은 국내 줄로 대신한다.
    mfdsItems().forEach(function (it) {
      items.push(it);
      (it.rs || [it.e]).forEach(function (e) { if (e && e.ref) usedDoc[e.ref] = true; });
    });
    addSiteRecords(items, docById, usedDoc);
    // 국내 기록(203)이 도착했으면 거기에 없는 식약처 문서는 공개 지적이 하나도 없는 문서다(검토에서 뺀 지적만 남음)
    // — 프로파일은 그런 문서도 건수와 함께 돌려주므로 여기서 뺀다. 203 이 없을 때(404·실패)는 종전 그대로.
    // ★식약처 문서 종류는 지금 회수·처분·GMP 실사 셋뿐이고 203 이 셋 모두 돌려준다(2026-12-24 운영 1,572건 일치).
    //   프로파일 응답엔 document_type 이 없어 종류로 좁히지 못한다 — 식약처 새 문서 종류를 더할 때 203 도 함께 넓혀라.
    //   안 그러면 이 줄이 새 종류 문서를 조용히 숨긴다.
    var mfdsRef = null;
    if (LAST_MFDS && Array.isArray(LAST_MFDS.events)) {
      mfdsRef = {};
      LAST_MFDS.events.forEach(function (e) { if (e && e.ref) mfdsRef[e.ref] = true; });
    }
    // 사건으로 잡히지 않은 화면 문서 — 종전 행 그대로.
    (LAST_DOCS || []).forEach(function (d) {
      if (d && d.raw_signal_id && usedDoc[d.raw_signal_id]) return;
      if (mfdsRef && d && d.source === "MFDS" && !mfdsRef[d.raw_signal_id || ""]) return;
      items.push({ at: d.published_date || "", doc: d });
    });
    // 사건에 없는 실사(063 에만 있는 것) — 종전 행 그대로. 실사 종료일·판정이 같으면 같은 실사로 본다.
    var seen = {};
    ev.forEach(function (e) {
      if (e.kind === "fda_inspection" || (e.kind === "fda_483" && e.same_inspection_as)) seen[(e.at || "") + "|" + (e.verdict || "")] = true;
    });
    ((LAST_INSP && LAST_INSP.inspections) || []).forEach(function (r) {
      var k = (r.inspection_end_date || "") + "|" + (r.classification_code || "");
      if (seen[k]) return;
      items.push({ at: r.inspection_end_date || "", insp: r });
    });
    items.sort(function (a, b) {
      if (!a.at) return 1;
      if (!b.at) return -1;
      return a.at < b.at ? 1 : (a.at > b.at ? -1 : 0);
    });
    return { items: items, docById: docById, manySites: manySites };
  }

  // 사건으로 잡히지 않은 문서(캐나다 실사 보고서 등)도 다른 줄과 같은 모양으로 둔다. 모르는 출처는 종전 행.
  function buildLooseDoc(doc, ctx) {
    if (docName(doc.source) === (doc.source || "") && doc.source !== "FDA 483" || doc.source === "MFDS") return buildDocRow(doc);
    var row = el("div", "fh-item"), d = el("div", "fh-d", doc.published_date || ""), b = el("div", "fh-b"), t = el("p", "fh-t");
    d.appendChild(el("small", null, _t("공개")));
    t.appendChild(el("span", "fp-tl-kind", doc.source === "FDA 483" ? "483" : _t("문서{s}", { n: 1 })));
    t.appendChild(document.createTextNode(docName(doc.source)));
    b.appendChild(t);
    // [229] 캐나다 보고서는 시설번호가 없지만 원문에 도시가 있다 — 같은 날 여러 도시를 실사한 줄이 똑같아 보이지 않게 적는다.
    var s = evSiteLine({ site: LAST_HC[doc.raw_signal_id] || null }, ctx.manySites, ctx.oneSite);
    if (s) b.appendChild(s);
    b.appendChild(evDocBox(doc, ""));
    row.appendChild(d);
    row.appendChild(b);
    return row;
  }

  function buildHistoryItem(it, ctx) {
    if (it.doc) return buildLooseDoc(it.doc, ctx);
    if (it.insp) return buildInspRow(it.insp);
    if (it.kr) return buildMfdsItem(it, ctx);
    var e = it.e;
    var row = el("div", "fh-item");
    var d = el("div", "fh-d", e.at || "");
    d.appendChild(el("small", null, evWhen(e)));
    row.appendChild(d);
    var b = el("div", "fh-b");
    var t = el("p", "fh-t");
    if (e.kind === "fda_483" && !e.same_inspection_as) {
      // [2026-12-23 지시] 실사 기록 없이 483 만 있는 묶음 — 실사로 세지 않으므로 표지·제목도 483.
      // 날짜(실사 종료일)와 '실사 종료' 표기는 그대로, 판정 칩·'판정 자료 없음'은 두지 않는다.
      t.appendChild(el("span", "fp-tl-kind insp", "483"));
      t.appendChild(document.createTextNode(_t("FDA 483")));
    } else if (e.kind === "fda_inspection" || e.kind === "fda_483") {
      t.appendChild(el("span", "fp-tl-kind insp", _t("실사")));
      t.appendChild(document.createTextNode(_t("FDA 실사")));
      var g = gradeChip(e.kind === "fda_inspection" ? e.verdict : (e.same_inspection_as ? e.verdict : ""));
      if (g) t.appendChild(g);
    } else if (e.kind === "fda_import_alert") {
      t.appendChild(el("span", "fp-tl-kind", _t("수입경보")));
      t.appendChild(document.createTextNode(_t("FDA 수입경보 {n}", { n: e.alert_no || "" })));
      // '현재'라고 단정하지 않는다 — 원장이 마지막으로 확인한 날짜로 적는다(없으면 붙이지 않는다).
      if (e.active === true && e.listed_as_of) {
        t.appendChild(el("span", "fh-act", _t("{date} 기준 등재", { date: e.listed_as_of })));
      }
    } else {
      t.appendChild(el("span", "fp-tl-kind", _t("문서{s}", { n: 1 })));
      t.appendChild(document.createTextNode(e.kind === "eu_ncr" ? _t("EU GMP 비준수")
        : (e.kind === "uk_ncr" ? _t("UK GMP 비준수") : _t("FDA 경고서한"))));
    }
    b.appendChild(t);
    var s = evSiteLine(e, ctx.manySites, ctx.oneSite);
    if (s) b.appendChild(s);
    if (e.kind === "fda_483") {
      b.appendChild(evDocBox(ctx.docById[e.source_ref], _t("483 · {date} 공개", { date: e.published_on || "" })));
    } else if (e.kind === "fda_warning_letter" || e.kind === "eu_ncr" || e.kind === "uk_ncr") {
      // [211] 같은 실사로 이어진 다른 이름 앞 서한은 화면 문서 목록에 없어 사건이 문서를 함께 준다.
      var wd = ctx.docById[e.source_ref] || e.doc;
      if (wd) b.appendChild(evDocBox(wd, ""));
    }
    it.kids.forEach(function (k) {
      b.appendChild(evDocBox(ctx.docById[k.source_ref], _t("483 · {date} 공개", { date: k.published_on || "" })));
    });
    row.appendChild(b);
    return row;
  }

  // ── [203 2026-12-24] 국내(식약처) 기록 ─────────────────────────────────────
  // 싣는 기준(화면에는 쓰지 않는다 — 기준은 여기와 203 주석·PR 에):
  //   회수·행정처분·GMP 실사 = 이 화면 업체의 공개 문서만(203 이 공개 조건을 건다). 적합판정 = 오늘 기준 유효한 것만.
  // ★회수는 같은 날·같은 사유를 한 줄로 묶는다('식약처 회수 · N품목'). 품목마다 '품목 정보 ↗'(품목 번호가 있을 때만),
  //   묶음마다 한 번 '식약처 회수 목록 ↗'. '원문'이라는 말은 쓰지 않는다(회수 문서 원본 주소가 따로 없다).
  // ★행정처분은 처분 줄(○)을 늘 다 보이고, 대상 품목 줄만 합쳐 5줄을 넘는 부분을 접는다(접힌 줄도 DOM 에 둔다,
  //   줄 중간에서 자르지 않는다). 글머리 '○'·'[1]'만 화면에서 뗀다.
  // ★영문은 제목·날짜·영문 문장(text_en)만 — 제품명·처분명·주소는 원천이 국문뿐이라 싣지 않는다(로마자 지어내기 금지).
  var MFDS_FOLD = 10;          // 국내 기록이 있는 화면의 첫 화면 줄 수
  var SANCTION_SHOW = 5;       // 행정처분 처분+대상 품목 줄 상한(처분 줄은 상한과 무관하게 늘 보임)
  var NEDRUG_ITEM = "https://nedrug.mfds.go.kr/pbp/CCBBB01/getItemDetail?itemSeq=";
  var NEDRUG_RECALLS = "https://nedrug.mfds.go.kr/pbp/CCBAI01";
  var _BULLET = /^\s*(○|\[\d+\]|\d+\)|\*)\s*/;

  function mfdsEvents() { return (LAST_MFDS && LAST_MFDS.events) || []; }
  function mfdsCerts() { return (activeCat || !LAST_MFDS) ? [] : (LAST_MFDS.certs || []); }
  function historyMode() {
    if (activeCat) return false;
    return !!((LAST_EVENTS && (LAST_EVENTS.events || []).length) || mfdsEvents().length || mfdsCerts().length);
  }
  // 이력에 놓이는 실사(사건 + 사건에 없어 종전 행으로 남은 실사)의 건수. 분류로 좁혀 보는 중에도 같은 수를 말한다.
  // [228] 등록 이름이 다른 실사는 이 업체의 건수·중대 지적에 넣지 않고 따로 센다(인수한 회사의 결과를 이 업체 것으로 읽지 않게).
  //       이 화면의 483 이 나온 실사는 이름이 바뀌었어도 이 업체의 실사다.
  function inspTally() {
    var out = { total: 0, oai: 0, other: 0, otherOai: 0, first: "", last: "" }, viaDoc = {};
    historyItems().items.forEach(function (it) {
      if (it.at && (!out.first || it.at < out.first)) out.first = it.at;
      if (it.at && (!out.last || it.at > out.last)) out.last = it.at;
      var code = "", via = it.e && it.e.kind === "fda_483" && it.e.same_inspection_as;
      if (it.e && it.e.kind === "fda_inspection") code = it.e.verdict || "";
      else if (it.insp) code = it.insp.classification_code || "";
      // 실사 사건은 다른 이름 앞에 있고 483 만 이 업체에 온 경우 — 목록이 "FDA 실사"로 그리므로 실사로 센다(같은 실사는 한 번).
      else if (via) {
        if (viaDoc[via]) return;
        viaDoc[via] = true;
        code = it.e.verdict || "";
      }
      else return;
      if (it.e && !via && !it.kids.length && otherName(it.e)) { out.other += 1; if (code === "OAI") out.otherOai += 1; return; }
      out.total += 1;
      if (code === "OAI") out.oai += 1;
    });
    return out;
  }

  function mfdsItems() {
    var out = [], idx = {};
    mfdsEvents().forEach(function (e) {
      if (e.kind === "mfds_recall") {
        var k = (e.published_on || "") + "|" + (e.reason || "");
        if (e.reason && Object.prototype.hasOwnProperty.call(idx, k)) { out[idx[k]].rs.push(e); return; }
        if (e.reason) idx[k] = out.length;
        out.push({ at: e.published_on || "", kr: "recall", rs: [e] });
      } else if (e.kind === "mfds_gmp_inspection") {
        out.push({ at: e.inspected_on || e.published_on || "", kr: "gmp", e: e });
      } else if (e.kind === "mfds_admin_action") {
        out.push({ at: e.published_on || "", kr: "admin", e: e });
      }
    });
    return out;
  }

  // 화면에 실을 문장 — 국문 화면은 국문, 영문 화면은 영문만(국문이 섞인 영문 값은 싣지 않는다).
  function mfdsText(e) {
    if (_isEn) {
      var en = String((e && e.text_en) || "").trim();
      return _HANGUL.test(en) ? "" : en;
    }
    return String((e && e.text_ko) || "").trim();
  }

  function firstLine(s) {
    var line = String(s || "").split(/\n+/).map(function (x) { return x.trim(); }).filter(Boolean)[0] || "";
    return line.replace(_BULLET, "");
  }

  function extLink(href, text) {
    var a = el("a", "fh-ext", text);
    a.href = href;
    a.target = "_blank";
    a.rel = "noopener noreferrer";
    return a;
  }

  function mfdsDate(main, subs) {
    var d = el("div", "fh-d" + (subs.length > 1 ? " two" : ""), main || "");
    subs.forEach(function (s) { d.appendChild(el("small", null, s)); });
    return d;
  }

  // 제목 줄을 누르면 줄임(1~2줄)을 풀고 숨긴 덧붙임(품목 목록·문서)을 연다.
  function mfdsToggle(row, title, label, extra) {
    title.appendChild(el("span", "fh-chev", "▸"));
    makeClickableRow(title, label, function () {
      var open = row.classList.toggle("open");
      title.lastChild.textContent = open ? "▾" : "▸";
      if (extra) extra.hidden = !open;
    });
  }

  function sanctionList(text) {
    var lines = String(text || "").split(/\n+/).map(function (x) { return x.trim(); }).filter(Boolean);
    var isS = lines.map(function (x) { return /^○/.test(x); });
    var nS = isS.filter(Boolean).length;
    var budget = Math.max(0, SANCTION_SHOW - nS);
    var show = lines.map(function (x, i) {
      if (lines.length <= SANCTION_SHOW || isS[i]) return true;
      if (budget > 0) { budget -= 1; return true; }
      return false;
    });
    var hidden = show.filter(function (v) { return !v; }).length;
    var box = el("div", "fh-kr-a");
    var ul = el("ul");
    lines.forEach(function (x, i) {
      var li = el("li", isS[i] || !nS ? null : "sub", x.replace(_BULLET, ""));
      if (!show[i]) li.hidden = true;
      ul.appendChild(li);
    });
    box.appendChild(ul);
    if (hidden) {
      var more = el("button", "fh-kr-more", _t("대상 품목 {n}줄 더 보기", { n: hidden }));
      more.type = "button";
      more.addEventListener("click", function () {
        Array.prototype.forEach.call(ul.children, function (li) { li.hidden = false; });
        if (more.parentNode) more.parentNode.removeChild(more);
      });
      box.appendChild(more);
    }
    return box;
  }

  function buildMfdsItem(it, ctx) {
    var row = el("div", "fh-item kr");
    var b = el("div", "fh-b");
    var t = el("p", "fh-t");
    var extra = el("div", "fh-kr-x");
    extra.hidden = true;
    var hasExtra = false;
    if (it.kr === "recall") {
      var rs = it.rs;
      var e0 = rs[0];
      row.appendChild(mfdsDate(e0.published_on, [_t("공개")]));
      t.appendChild(el("span", "fp-tl-kind", _t("회수")));
      t.appendChild(document.createTextNode(rs.length > 1
        ? _t("식약처 회수 · {n}품목", { n: rs.length }) : _t("식약처 회수")));
      b.appendChild(t);
      if (_isEn) {
        var en = mfdsText(e0);
        if (en) b.appendChild(el("p", "fh-kr-r c2", en));
      } else {
        var names = rs.map(function (e) { return e.product || ""; }).filter(Boolean);
        if (names.length) b.appendChild(el("p", "fh-kr-p c2", names.join(", ")));
        if (e0.reason) b.appendChild(el("p", "fh-kr-r c1", e0.reason));
        var ul = el("ul", "fh-kr-open");
        rs.forEach(function (e) {
          if (!e.product) return;
          var li = el("li");
          li.appendChild(el("b", null, e.product));
          if (e.item_seq && /^\d{1,12}$/.test(String(e.item_seq))) {
            li.appendChild(document.createTextNode(" · "));
            li.appendChild(extLink(NEDRUG_ITEM + encodeURIComponent(e.item_seq), _t("품목 정보 ↗")));
          }
          ul.appendChild(li);
        });
        if (ul.children.length) extra.appendChild(ul);
        var lp = el("p", "fh-kr-r");
        lp.appendChild(extLink(NEDRUG_RECALLS, _t("식약처 회수 목록 ↗")));
        extra.appendChild(lp);
        hasExtra = true;
      }
    } else if (it.kr === "admin") {
      var e = it.e;
      row.appendChild(mfdsDate(e.published_on, [_t("공개")]));
      t.appendChild(el("span", "fp-tl-kind", _t("처분")));
      t.appendChild(document.createTextNode(_t("식약처 행정처분")));
      b.appendChild(t);
      if (_isEn) {
        var ena = mfdsText(e);
        if (ena) b.appendChild(el("p", "fh-kr-r c2", ena));
      } else {
        if (e.sanction) b.appendChild(sanctionList(e.sanction));
        var why = firstLine(e.text_ko);
        if (why) b.appendChild(el("p", "fh-kr-r c1", why));
      }
    } else {
      var g = it.e;
      row.appendChild(g.inspected_on
        ? mfdsDate(g.inspected_on, [_t("실사일"), _t("{date} 공개", { date: g.published_on || "" })])
        : mfdsDate(g.published_on, [_t("공개")]));
      t.appendChild(el("span", "fp-tl-kind insp", _t("실사")));
      t.appendChild(document.createTextNode(_t("식약처 GMP 실사")));
      b.appendChild(t);
      // [219] 해외 공장 실사는 FDA 기록과 한 화면에 놓이므로 어느 제조소인지 적는다(공장을 하나 고른 목록에서는 뺀다).
      var gs = g.fei && g.site ? evSiteLine(g, ctx.manySites, ctx.oneSite) : null;
      if (gs) b.appendChild(gs);
      // 결과서에 적힌 말 그대로: '지적(보완)사항 없음' → 지적 없음, '적합'만 적힌 것 → 적합. 있음·모름은 단정하지 않는다.
      // ★영문은 직접 적는다 — 사전의 "적합" 은 FDA 등급 NAI 의 번역(No action)이라 식약처 결과에 쓰면 틀린다.
      if (g.no_findings === true) b.appendChild(el("p", "fh-kr-r", _t("지적 없음")));
      else if (g.passed === true) b.appendChild(el("p", "fh-kr-r", _isEn ? "Compliant" : _t("적합")));
      // 지적이 여럿인 실사는 첫 지적 한 가지만 두 줄로 보이고 건수를 붙인다 — 이어 붙이면 문장이 끊긴 채 넘친다.
      // 나머지 지적은 펼친 칸의 문서 상자(지적 펼치기)에 그대로 있다.
      var gall = mfdsText(g);
      var gt = firstLine(gall);
      var gdoc = ctx.docById[g.ref || ""];
      var gn = Number((gdoc && gdoc.public_obs_cnt) || 0)
        || String(gall).split(/\n+/).filter(function (x) { return x.trim(); }).length;
      // 결과서에 적힌 건수와 저장된 지적 수가 다르면 건수는 비워 두되, 공개된 지적이 있다는 것까지 비우지는 않는다.
      if (!gt && g.no_findings !== true && g.passed !== true && (gdoc || g.doc || {}).obs_cnt === null) b.appendChild(el("p", "fh-kr-r", _t("지적 있음")));
      if (g.pdf) {
        var gp = el("p", "fh-kr-r");
        gp.appendChild(extLink(g.pdf, _t("PDF 원문")));
        b.appendChild(gp);
      }
      if (gt) b.appendChild(el("p", "fh-kr-r c2", gt));
      if (gt && gn > 1 && !(gdoc && gdoc.obs_cnt === null)) b.appendChild(el("p", "fh-kr-r", _t("지적 {n}건", { n: gn })));
    }
    if (it.kr !== "recall") {
      var doc = ctx.docById[(it.e && it.e.ref) || ""] || (it.e && it.e.doc);
      if (doc) { extra.appendChild(evDocBox(doc, "")); hasExtra = true; }
    }
    var clamped = Array.prototype.some.call(b.children, function (c) { return /(^| )c[12]( |$)/.test(c.className || ""); });
    if (hasExtra || clamped) {
      b.appendChild(extra);
      mfdsToggle(row, t, _t("{date} 식약처 기록 펼치기", { date: it.at || "" }), extra);
    }
    row.appendChild(b);
    return row;
  }

  // [적합판정 제형 묶음 2026-12-24 · 대표 승인 시안 3] 식약처 판정서의 제형 칸(dosage_group)은
  // '<등급>-<제제류>-<제형>(<세부>)' 항목을 쉼표로 이은 원문이라 길다(가운데값 45자·최장 258자).
  // 저장값은 그대로 두고 화면에서만 등급(무균·비무균·생물)별 한 줄로 묶는다. 제제류는 제형 옆
  // 괄호(일반제제가 섞이면 '일반'도), 원료 공정은 적힌 것 전부. 표시 줄에 없는 글자가 하나라도
  // 있으면 '제형 원문'(항목별 한 줄, 내용 없는 항목 포함)을 붙인다 — 처음 보는 표기도 사라지지
  // 않는다. 묶지 못하면 원문 한 줄 그대로. 운영 251값 전수 검사: tests/test_firm_dosage_group_1224.py
  var DG_GRADES = ["무균", "비무균", "생물"]; // i18n-ignore — 원천 값과 맞추는 낱말(화면 문구 아님)
  var DG_GENERAL = "일반제제"; // i18n-ignore — 원천 값과 맞추는 낱말
  var DG_CLASS = {
    "일반제제": _t("일반"), // i18n-ignore — 왼쪽 키는 원천 값
    "세팔로스포린제제": _t("세팔로스포린계"), // i18n-ignore — 왼쪽 키는 원천 값
    "페니실린제제": _t("페니실린계"), // i18n-ignore — 왼쪽 키는 원천 값
    "카바페넴제제": _t("카바페넴계"), // i18n-ignore — 왼쪽 키는 원천 값
    "세포독성항암제제": _t("세포독성 항암제") // i18n-ignore — 왼쪽 키는 원천 값
  };

  function dgSplitTop(s) {
    var out = [], buf = "", d = 0;
    for (var i = 0; i < s.length; i++) {
      var ch = s.charAt(i);
      if (ch === "(") d += 1;
      else if (ch === ")") d = Math.max(0, d - 1);
      if (ch === "," && d === 0) { out.push(buf.trim()); buf = ""; }
      else buf += ch;
    }
    out.push(buf.trim());
    return out.filter(Boolean);
  }
  function dgHead(s) {
    var i = s.indexOf("(");
    return i < 0 ? [s.trim(), ""] : [s.slice(0, i).trim(), s.slice(i).trim()];
  }
  function dgStrip(p) {
    p = p.trim();
    return (p.charAt(0) === "(" && p.charAt(p.length - 1) === ")") ? p.slice(1, -1).trim() : p;
  }
  function dgClassLabel(cls) {
    var h = dgHead(cls);
    if (h[1]) return dgStrip(h[1]);           // 일반제제(방사성의약품) → 방사성의약품
    return Object.prototype.hasOwnProperty.call(DG_CLASS, h[0]) ? DG_CLASS[h[0]] : h[0];
  }
  function dgParseItem(it) {
    var grade = "", cls = "", rest = it;
    var a = it.indexOf("-"), b = a < 0 ? -1 : it.indexOf("-", a + 1);
    if (b > 0) {
      var g = it.slice(0, a);
      if (g === "" || DG_GRADES.indexOf(g) >= 0) { grade = g; cls = it.slice(a + 1, b); rest = it.slice(b + 1); }
    }
    var h = dgHead(rest), forms = [];
    if (h[0]) forms = [h[0]];
    else if (h[1]) {
      // 원료 공정이 괄호에만: '(배양, 정제, 원액 제조)' → 배양·정제·원액 제조
      forms = dgSplitTop(dgStrip(h[1])).map(function (x) { return dgHead(x)[0]; }).filter(Boolean);
      if (!forms.length && dgStrip(h[1])) {      // '--(혈액투석제(고형))'
        var f = dgHead(dgStrip(h[1]))[0];
        if (f) forms = [f];
      }
    }
    var label = cls ? dgClassLabel(cls) : "";
    return { grade: grade, cls: label, forms: forms };
  }
  function dgUniq(a) { return a.filter(function (x, i) { return a.indexOf(x) === i; }); }
  // [[등급, [[제형표시, [제제류…]], …]], …] — 등급 순서 무균·비무균·생물·(등급 없음)
  function dgSummarize(s) {
    var rows = {}, order = [];
    dgSplitTop(s).forEach(function (it) {
      var p = dgParseItem(it);
      if (!p.forms.length && !p.cls) return;     // '--()' — 화면 줄에서만 빼고 원문엔 남는다
      var label = dgUniq(p.forms).join("·") || "—";
      if (!rows[p.grade]) { rows[p.grade] = { keys: [], cls: {} }; order.push(p.grade); }
      var r = rows[p.grade];
      if (!r.cls[label]) { r.cls[label] = []; r.keys.push(label); }
      if (p.cls && r.cls[label].indexOf(p.cls) < 0) r.cls[label].push(p.cls);
    });
    var rank = function (g) { var i = DG_GRADES.indexOf(g); return i < 0 ? DG_GRADES.length : i; };
    order.sort(function (x, y) { return rank(x) - rank(y); });
    return order.map(function (g) {
      return [g, rows[g].keys.map(function (k) { return [k, rows[g].cls[k]]; })];
    });
  }
  function dgEntryText(label, cls) {
    var gen = DG_CLASS[DG_GENERAL];
    if (!cls.length || (cls.length === 1 && cls[0] === gen)) return [label, ""];
    var c = cls.filter(function (x) { return x === gen; }).concat(cls.filter(function (x) { return x !== gen; }));
    return [label, "(" + c.join("·") + ")"];
  }
  function dgLines(s) {
    return dgSummarize(s).map(function (row) {
      return (row[0] ? row[0] + " " : "") + row[1].map(function (e) {
        var t = dgEntryText(e[0], e[1]); return t[0] + t[1];
      }).join(" · ");
    });
  }
  function dgNorm(t) { return String(t).replace(/[\s\-·,()]/g, ""); }
  function dgNeedsRaw(s) {
    if (!String(s || "").trim()) return false;
    return dgNorm(s) !== dgNorm(dgLines(s).join(""));
  }

  // 화면 조각 — 등급 줄 + (필요할 때) '제형 원문' 펼치기. 묶지 못하면 null(호출부가 원문 한 줄).
  function dosageBlock(s) {
    var rows;
    try { rows = dgSummarize(s); } catch (e) { return null; }
    if (!rows.length) return null;
    var box = el("div", "fh-dg");
    rows.forEach(function (row) {
      var g = el("div", "fh-dg-r" + (row[0] ? "" : " nog"));
      if (row[0]) g.appendChild(el("span", "fh-dg-g", row[0]));
      var f = el("span", "fh-dg-f");
      row[1].forEach(function (e, i) {
        if (i) f.appendChild(document.createTextNode(" · "));
        var t = dgEntryText(e[0], e[1]);
        var b = el("span", "fh-dg-e", t[0]);
        if (t[1]) b.appendChild(el("span", "fh-dg-c", t[1]));
        f.appendChild(b);
      });
      g.appendChild(f);
      box.appendChild(g);
    });
    if (dgNeedsRaw(s)) {
      var ul = el("ul", "fh-dg-raw");
      dgSplitTop(s).forEach(function (it) { ul.appendChild(el("li", null, it)); });
      ul.hidden = true;
      var btn = el("button", "fh-dg-t", _t("제형 원문"));
      btn.type = "button";
      btn.setAttribute("aria-expanded", "false");
      btn.addEventListener("click", function () {
        var open = ul.hidden;
        ul.hidden = !open;
        btn.setAttribute("aria-expanded", open ? "true" : "false");
      });
      box.appendChild(btn);
      box.appendChild(ul);
    }
    return box;
  }

  function buildCertRow(c) {
    var row = el("div", "fh-item kr");
    row.appendChild(mfdsDate(c.valid_until || "", [_t("까지 유효")]));
    var b = el("div", "fh-b");
    var t = el("p", "fh-t");
    t.appendChild(el("span", "fp-tl-kind", _t("적합판정")));
    t.appendChild(document.createTextNode(_t("식약처 GMP 적합판정")));
    b.appendChild(t);
    if (!_isEn) {
      var dg = c.dosage_group ? dosageBlock(String(c.dosage_group)) : null;
      var head = [c.product_kind, dg ? "" : c.dosage_group].filter(Boolean).join(" · ");
      var line = [head, c.address].filter(Boolean).join(" · ");
      if (line) b.appendChild(el("p", "fh-s", line));
      if (dg) b.appendChild(dg);
    }
    row.appendChild(b);
    return row;
  }

  // ── [2026-12-25 대표 승인] 제조소별 기록 ─────────────────────────────────────
  // ★제조소 = FEI. 이름이 같아도 FEI 가 다르면 다른 줄이고, 이름이 달라도 FEI 가 같으면 한 줄이다.
  //   FEI 가 없는 기록(경고서한 상당수·수입경보·사건에 없는 문서·063 에만 있는 실사·국내 기록)은 어느 제조소인지
  //   지어내지 않고 '제조소 확인 안 됨' 한 줄로 모은다 — 제조소 줄 건수의 합 + 확인 안 됨 = 전체.
  // ★FEI 가 2곳 이상인 업체만 목록을 둔다. 1곳(또는 0곳)이면 종전 화면 그대로.
  // ★제조소 줄은 최근 기록이 있는 곳부터 SITE_SHOW 곳만 보이고 나머지는 '제조소 더 보기'(DOM 에는 둔다).
  //   '제조소 확인 안 됨'은 접지 않고 늘 마지막 줄. 하나를 고르면 목록이 '전체 제조소 보기'와 고른 줄 둘로 접힌다
  //   (휴대폰에서 기록이 목록 아래로 멀리 밀리지 않게).
  // ★줄의 이름은 FDA 기록에 적힌 이름 그대로(여러 표기면 ' / ' 로 모두) + FEI — 같은 회사인지는 화면이 단정하지 않는다.
  var SITE_SHOW = 5;
  var siteSel = "";             // "" 전체 · FEI · "?" 제조소 확인 안 됨

  function itemFei(it) { return (it && it.e && it.e.fei) ? String(it.e.fei) : ""; }

  function siteTable(items) {
    var m = {}, sites = [], unknown = 0;
    items.forEach(function (it) {
      var f = itemFei(it);
      if (!f) { unknown += 1; return; }
      if (!m[f]) { m[f] = { fei: f, site: null, names: [], n: 0, last: "" }; sites.push(m[f]); }
      var s = m[f], x = it.e.site;
      s.n += 1;
      if (x && !s.site && (x.city || x.state || x.country)) s.site = x;
      if (x && x.name && s.names.indexOf(x.name) < 0) s.names.push(x.name);
      if ((it.at || "") > s.last) s.last = it.at || "";
    });
    sites.sort(function (a, b) {
      if (a.last !== b.last) return a.last < b.last ? 1 : -1;
      return a.fei < b.fei ? -1 : (a.fei > b.fei ? 1 : 0);
    });
    return { sites: sites, unknown: unknown };
  }

  function siteRowBtn(r) {
    var b = el("button", "fh-site" + (r.key === siteSel ? " on" : ""));
    b.type = "button";
    b.setAttribute("aria-pressed", r.key === siteSel ? "true" : "false");
    var l = el("span", "fh-site-l");
    l.appendChild(el("span", "fh-site-n", r.name));
    if (r.sub) l.appendChild(el("span", "fh-site-s", r.sub));
    b.appendChild(l);
    b.appendChild(el("span", "fh-site-c", _t("{n}건", { n: r.n }) + (r.last ? " · " + r.last : "")));
    b.addEventListener("click", function () {
      siteSel = (r.key === siteSel) ? "" : r.key;
      renderTimeline();
      var box = document.getElementById("fh-sites");
      if (box && box.getBoundingClientRect && box.getBoundingClientRect().top < 0 && box.scrollIntoView) box.scrollIntoView();
    });
    return b;
  }

  function renderSiteBox(h, st) {
    var box = el("div", "fh-sites");
    box.id = "fh-sites";
    box.appendChild(el("h3", "fh-year", _t("제조소별 기록")));
    var rows = st.sites.map(function (s) {
      var x = s.site || {};
      return { key: s.fei, n: s.n, last: s.last,
        name: [x.city, x.state, x.country].filter(Boolean).join(", ") || ("FEI " + s.fei),
        // 도시를 모르면 이름 자리에 이미 번호가 있다 — 번호를 두 번 적지 않는다.
        sub: [s.names.join(" / "), x.city || x.state || x.country ? "FEI " + s.fei : ""].filter(Boolean).join(" · ") };
    });
    var unk = st.unknown ? { key: "?", name: _t("제조소 확인 안 됨"), sub: "", n: st.unknown } : null;
    var all = { key: "", name: siteSel ? _t("전체 제조소 보기") : _t("전체"), sub: "", n: h.items.length };
    box.appendChild(siteRowBtn(all));
    if (siteSel) {
      rows.concat(unk ? [unk] : []).forEach(function (r) { if (r.key === siteSel) box.appendChild(siteRowBtn(r)); });
      return box;
    }
    var fold = null;
    rows.forEach(function (r, i) {
      if (i === SITE_SHOW) {
        fold = el("div", "fh-site-fold");
        fold.hidden = true;
        box.appendChild(fold);
      }
      (fold || box).appendChild(siteRowBtn(r));
    });
    if (fold) {
      var more = el("button", "fh-site-more", _t("제조소 더 보기 · {n}곳", { n: rows.length - SITE_SHOW }));
      more.type = "button";
      more.addEventListener("click", function () {
        fold.hidden = false;
        if (more.parentNode) more.parentNode.removeChild(more);
      });
      box.appendChild(more);
    }
    if (unk) box.appendChild(siteRowBtn(unk));
    return box;
  }

  function renderHistory() {
    var h = historyItems();
    var certs = mfdsCerts();
    docsEl.classList.add("fh");
    if (!h.items.length && !certs.length) {
      docsEl.appendChild(el("p", "fp-empty", _t("표시할 기록이 없습니다.")));
      return;
    }
    var st = siteTable(h.items);
    var items = h.items, ctx = h;
    if (st.sites.length > 1) {
      if (siteSel && siteSel !== "?" && !st.sites.some(function (s) { return s.fei === siteSel; })) siteSel = "";
      if (siteSel === "?" && !st.unknown) siteSel = "";
      docsEl.appendChild(renderSiteBox(h, st));
      if (siteSel) {
        items = h.items.filter(function (it) { return siteSel === "?" ? !itemFei(it) : itemFei(it) === siteSel; });
        // 고른 제조소의 줄은 제조소 이름을 되풀이하지 않고, '확인 안 됨'을 고르면 그 표지만 뺀다(남은 소재지 줄은 둔다).
        ctx = { docById: h.docById, manySites: siteSel === "?" ? false : h.manySites, oneSite: siteSel !== "?" };
      }
    } else {
      siteSel = "";
    }
    var host = docsEl;
    if (st.sites.length > 1) {
      host = el("div", "fh-list");
      docsEl.appendChild(host);
    }
    if (certs.length && siteSel !== "" && siteSel !== "?") certs = [];   // 국내 적합판정은 FEI 가 없다 — 제조소를 고르면 뺀다
    if (certs.length) {
      host.appendChild(el("h3", "fh-year", _t("현재 유효")));
      certs.forEach(function (c) { host.appendChild(buildCertRow(c)); });
    }
    // [203] 국내 기록이 있는 화면만 최근 10줄 + '더 보기'(나머지도 DOM 에 둔다). 해외만 있는 화면은 종전 그대로.
    var limit = mfdsEvents().length ? MFDS_FOLD : 0;
    var fold = null, out = host;
    var year = "";
    items.forEach(function (it, i) {
      if (limit && i === limit) {
        fold = el("div", "fh-fold");
        fold.hidden = true;
        host.appendChild(fold);
        out = fold;
      }
      var y = (it.at || "").slice(0, 4);
      if (y && y !== year) {
        year = y;
        out.appendChild(el("h3", "fh-year", y));
      }
      out.appendChild(buildHistoryItem(it, ctx));
    });
    if (fold) {
      var more = el("button", "fh-more", _t("더 보기 · {n}건", { n: items.length - limit }));
      more.type = "button";
      more.addEventListener("click", function () {
        fold.hidden = false;
        if (more.parentNode) more.parentNode.removeChild(more);
      });
      host.appendChild(more);
    }
  }

  function renderTimeline() {
    if (!docsEl) return;
    docsEl.innerHTML = "";
    docsEl.classList.remove("fh");
    // 분류 필터가 걸리면 문서만 좁혀 보는 종전 목록(사건에는 분류가 없다).
    if (historyMode()) {
      renderHistory();
      renderInspSummary();
      return;
    }
    renderInspSummary();
    var rows = timelineEntries();
    if (!rows.length) {
      docsEl.appendChild(el("p", "fp-empty", activeCat
        ? _t("{cat} 분류가 붙은 문서가 목록에 없습니다.", { cat: catLabel(activeCat) })
        : _t("표시할 기록이 없습니다.")));
      return;
    }
    rows.forEach(function (e) { docsEl.appendChild(e.build()); });
  }

  // ── 관심 업체 워치리스트(015_firm_watchlist.sql — 등록/해제 토글) ────────────
  // reactions.js 의 세션 취득/로그인 상태 판단/Authorization 헤더 사용 패턴을 그대로
  // 재사용한다(새 인증 코드 발명 금지):
  //   · window.supabase(lib.createClient) + auth 설정 4종(storageKey "grm-public-auth-v1"/
  //     persistSession/autoRefreshToken/detectSessionInUrl:false)을 reactions.js 와 동일
  //     하게 생성 — 같은 storageKey 라 localStorage 세션이 그대로 공유된다(별도 로그인 불요).
  //   · 로그인 상태 판단 = session && session.user (reactions.js toggle()/renderMyScraps() 동형).
  //   · DB 호출은 wsb.from("firm_watchlist") — supabase-js 가 Authorization: Bearer
  //     <사용자 access_token> 을 자동 첨부한다(reactions.js 의 sb.from("reaction") 동형.
  //     RLS 본인 행만 — 015 계약).
  //   · 로그인 진입 경로 = reactions.js 가 헤더에 주입하는 로그인 버튼(.grm-acct-login →
  //     openLogin() 팝업)을 클릭 위임으로 재사용(별도 로그인 UI 발명 0).
  // 실패는 전부 삼켜 hidden 유지(조용한 비활성) — env 미설정·supabase-js 부재·015 미적용
  // (테이블 부재 → PostgREST 오류)·network 실패 어느 경우에도 프로파일 본기능 무장애.
  // 주: reactions.js 와 GoTrueClient 2개가 같은 storageKey 를 공유하면 콘솔 경고(Multiple
  // GoTrueClient instances)가 뜰 수 있으나 동작엔 무해하다(둘 다 같은 저장소를 읽는다).
  var watchEl = document.getElementById("fp-watch");

  function initWatchlist(firmKey, displayName) {
    if (!watchEl || !url || !key) return;
    var lib = window.supabase;
    if (!lib || !lib.createClient) return;
    var wsb;
    try {
      wsb = lib.createClient(url, key, {
        auth: {
          storageKey: "grm-public-auth-v1",
          persistSession: true,
          autoRefreshToken: true,
          detectSessionInUrl: false
        }
      });
    } catch (e) { return; }

    var wSession = null;
    var registered = false;

    function hideWatch() { watchEl.innerHTML = ""; watchEl.hidden = true; }

    // 비로그인 — 버튼 대신 안내 + 기존 로그인 진입(헤더 버튼) 재사용.
    function renderLoggedOut() {
      watchEl.innerHTML = "";
      watchEl.appendChild(el("p", "fp-watch-note", _t("로그인하면 관심 업체로 등록할 수 있습니다")));
      var lb = document.createElement("button");
      lb.type = "button";
      lb.className = "fp-watch-login";
      lb.textContent = _t("로그인");
      lb.addEventListener("click", function () {
        var headerLogin = document.querySelector(".grm-auth .grm-acct-login");
        if (headerLogin) headerLogin.click();
      });
      watchEl.appendChild(lb);
      watchEl.hidden = false;
    }

    // 로그인 — 등록/해제 토글 버튼("관심 업체 등록" ↔ "관심 등록됨 · 해제").
    function renderWatchButton() {
      watchEl.innerHTML = "";
      var btn = document.createElement("button");
      btn.type = "button";
      btn.className = "fp-watch-btn" + (registered ? " is-on" : "");
      btn.textContent = registered ? _t("관심 등록됨 · 해제") : _t("관심 업체 등록");
      btn.setAttribute("aria-pressed", registered ? "true" : "false");
      var hint = el("p", "fp-watch-hint", "");
      btn.addEventListener("click", function () {
        if (!wSession || !wSession.user) { renderLoggedOut(); return; }
        btn.disabled = true;
        hint.textContent = "";
        var op = registered
          ? wsb.from("firm_watchlist").delete()
              .match({ user_id: wSession.user.id, firm_key: firmKey })
          : wsb.from("firm_watchlist").insert({
              user_id: wSession.user.id,
              firm_key: firmKey,
              firm_display: displayName || ""
            });
        op.then(function (res) {
          btn.disabled = false;
          if (res && res.error) {
            // insert 거부는 015 상한 트리거(사용자당 50개) 초과가 대표 경로 — 상한 안내.
            hint.textContent = registered
              ? _t("해제에 실패했습니다. 잠시 후 다시 시도해 주세요.")
              : _t("등록에 실패했습니다. 관심 업체는 사용자당 최대 50개까지 등록할 수 있습니다.");
            return;
          }
          registered = !registered;
          renderWatchButton();
        }).catch(function () { btn.disabled = false; });
      });
      watchEl.appendChild(btn);
      watchEl.appendChild(hint);
      watchEl.hidden = false;
    }

    function refreshWatch() {
      if (!wSession || !wSession.user) { renderLoggedOut(); return; }
      wsb.from("firm_watchlist").select("firm_key").eq("firm_key", firmKey)
        .then(function (res) {
          // 015 미적용(테이블 부재)·권한 오류 — 조용한 비활성(hidden 유지, 오류 미노출).
          if (res && res.error) { hideWatch(); return; }
          registered = !!((res && res.data) || []).length;
          renderWatchButton();
        })
        .catch(function () { hideWatch(); });
    }

    wsb.auth.getSession().then(function (res) {
      wSession = (res && res.data) ? res.data.session : null;
      refreshWatch();
    }).catch(function () { hideWatch(); });
    wsb.auth.onAuthStateChange(function (_evt, s) {
      wSession = s;
      refreshWatch();
    });
  }

  // ── 오케스트레이션 ───────────────────────────────────────────────────────
  function renderAll(data) {
    nameEl.textContent = decodeFirmDisplay(data.display_name || "");
    // [UI 3단 2026-11-12] 페이지의 주인은 업체 이름 — 일반 제목("업체 프로파일")은 접고 이름을 h1 로 둔다.
    var generic = document.querySelector("main .page-head");
    if (generic) generic.style.display = "none";
    // [맥락 유지] q 값은 원문 display_name — DB blob 과 부분일치해야 하므로 decode 금지.
    LAST_NAME = data.display_name || "";
    LAST_DOCS = data.documents || [];
    activeCat = null;
    // [P1 해석층] 065 적용 여부를 **응답에서** 판정한다 — 배포 순서(마이그 먼저)가
    // 어긋나거나 구버전 캐시가 남아도 화면이 깨지지 않고 종전 링크 동작으로 내려간다.
    filterable = LAST_DOCS.some(function (d) {
      return d && d.categories && d.categories.length;
    });
    renderStats(data.totals || {});
    renderCategories(data.by_category || [], LAST_NAME);
    renderRepeats(data.repeats || []);
    renderYears(data.by_year || []);
    renderFilter();
    renderTimeline();
    loadHcSites();
  }

  function rpcEndpoint(name) {
    return url.replace(/\/$/, "") + "/rest/v1/rpc/" + name;
  }

  function fetchFirmProfile(firmKey) {
    return _fetchT(rpcEndpoint("findings_firm_profile"), {
      method: "POST",
      headers: { apikey: key, Authorization: "Bearer " + key, "Content-Type": "application/json" },
      body: JSON.stringify({ p_firm_key: firmKey }),
    }).then(function (r) {
      if (!r.ok) throw new Error("findings_firm_profile " + r.status);
      return r.json();
    });
  }

  // ── [이름으로 조회] 041 findings_firm_search ─────────────────────────────────
  // trends.js 일곱 번째 블록에 있던 폼을 여기로 옮겼다. 통계 페이지 한가운데 있던
  // 조회 도구를 **조회 대상 페이지 자체**의 랜딩으로 올린 것 — 그래야 이 URL 을 그냥
  // 링크하는 것만으로 진입로가 생긴다(재편 전 정적 인바운드 링크 0개).
  function buildLookupRow(item) {
    var a = document.createElement("a");
    a.className = "tr-look-row";
    a.href = "?key=" + encodeURIComponent(item.firm_key || "");
    var name = el("span", "tr-look-name", decodeFirmDisplay(item.firm_name));
    a.appendChild(name);
    // [209] 적합판정으로만 찾은 업체는 문서·지적 건수가 없다 — 0 으로 적지 않고 적합판정 수를 적는다.
    var meta = el("span", "tr-look-meta", item.certs
      ? _t("적합판정 {n}곳", { n: item.certs })
      : _t("문서 {n}건", { n: fmtNum(item.documents) }) + " · " + _t("지적 {n}건", { n: fmtNum(item.findings) }));
    a.appendChild(meta);
    return a;
  }

  function renderLookupResult(payload, q) {
    if (!lookResEl) return;
    lookResEl.innerHTML = "";
    var items = (payload && payload.items) || [];
    if (!items.length) {
      lookResEl.appendChild(el("p", "tr-look-empty",
        _t("‘{q}’ (으)로 찾은 업체가 없습니다. 영문 상호의 일부만 넣어 보세요.", { q: q })));
      return;
    }
    lookResEl.appendChild(el("p", "tr-look-empty",
      _t("‘{q}’ 검색 결과 {n}곳 — 이름을 누르면 그 업체의 이력으로 갑니다.", { q: q, n: fmtNum(items.length) })));
    items.forEach(function (it) { lookResEl.appendChild(buildLookupRow(it)); });
  }

  // [209] mfds_cert_firm_search — 적합판정 업체명으로 찾은 업체. 실패(미적용 404 포함)하면 빈 목록.
  function fetchCertFirms(q) {
    return _fetchT(rpcEndpoint("mfds_cert_firm_search"), {
      method: "POST",
      headers: { apikey: key, Authorization: "Bearer " + key, "Content-Type": "application/json" },
      body: JSON.stringify({ p_q: q, p_limit: 20 }),
    }).then(function (r) { return r.ok ? r.json() : null; }).then(function (d) {
      return d && Array.isArray(d.items) ? d.items : [];
    }).catch(function () { return []; });
  }
  function mergeLookup(payload, certFirms) {
    var items = ((payload && payload.items) || []).slice();
    var seen = {};
    items.forEach(function (it) { seen["k:" + it.firm_key] = true; });
    certFirms.forEach(function (it) { if (!seen["k:" + it.firm_key]) items.push(it); });
    return { items: items };
  }

  function runLookup() {
    if (!lookInputEl || !lookResEl) return;
    var q = (lookInputEl.value || "").trim();
    if (q.length < 2) {
      lookResEl.innerHTML = "";
      lookResEl.appendChild(el("p", "tr-look-empty", _t("두 글자 이상 입력해 주세요.")));
      return;
    }
    lookResEl.innerHTML = "";
    lookResEl.appendChild(el("p", "tr-look-empty", _t("찾는 중…")));
    var certFirms = fetchCertFirms(q);
    _fetchT(rpcEndpoint("findings_firm_search"), {
      method: "POST",
      headers: { apikey: key, Authorization: "Bearer " + key, "Content-Type": "application/json" },
      body: JSON.stringify({ p_q: q, p_limit: 20 }),
    }).then(function (r) {
      if (!r.ok) throw new Error("findings_firm_search " + r.status);
      return r.json();
    }).then(function (payload) {
      return certFirms.then(function (more) { renderLookupResult(mergeLookup(payload, more), q); });
    }).catch(function () {
      lookResEl.innerHTML = "";
      lookResEl.appendChild(el("p", "tr-look-empty", _t("업체 검색을 불러오지 못했습니다.")));
    });
  }

  if (lookFormEl) {
    lookFormEl.addEventListener("submit", function (ev) {
      ev.preventDefault();
      runLookup();
    });
  }

  // ── [063] FDA GMP 실사 이력 ─────────────────────────────────────────────────
  // fda_inspection_firm(p_firm_key) — 지적 이력과 **단위가 다른**(실사 건의 등급)
  // 별도 소스라 별도 섹션에 그린다. 서로 나누지 않는다.
  var INSP_GRADE_KO = { NAI: _t("적합"), VAI: _t("경미"), OAI: _t("중대") };
  var INSP_ROWS = 20;

  function buildInspRow(r) {
    var row = el("div", "fp-insp-row");
    row.appendChild(el("span", "fp-insp-date", r.inspection_end_date || ""));
    // [P1.5-3] 한 축에 문서와 실사가 섞이므로 **무엇이고 그 날짜가 무슨 날인지**를
    // 행마다 말한다 — 문서는 공개일, 실사는 실사 종료일이라 의미가 다르다.
    row.appendChild(el("span", "fp-tl-when", _t("실사 종료")));
    row.appendChild(el("span", "fp-tl-kind insp", _t("실사")));
    var code = String(r.classification_code || "");
    var grade = el("span", "fp-insp-grade " + code.toLowerCase(),
      code + (INSP_GRADE_KO[code] ? " " + INSP_GRADE_KO[code] : ""));
    row.appendChild(grade);
    var site = el("span", "fp-insp-site", r.legal_name || "");
    var loc = [r.city, r.state, r.country_name].filter(Boolean).join(", ");
    if (loc) {
      site.appendChild(document.createTextNode(" "));
      site.appendChild(el("span", "loc", loc));
    }
    row.appendChild(site);
    if (r.citations_posted) row.appendChild(el("span", "fp-insp-cit", _t("지적서 공개")));
    return row;
  }

  // [P1.5-3] 실사 응답이 도착했다 — 목록 그리기는 타임라인이 맡고, 여기서는
  // **타임라인이 표현할 수 없는 것**만 문장으로 남긴다: 등급 구성 요약과 수집 범위.
  // (누적 합계·OAI 건수는 시간축 위에서는 읽히지 않는다.)
  function renderInspections(data) {
    var d = data || {};
    // ★상한을 넘는 분은 타임라인에서도 자른다 — 요약이 말하는 건수와 목록의 줄 수가 어긋나지 않게.
    LAST_INSP = { inspections: (d.inspections || []).slice(0, INSP_ROWS), totals: d.totals || {} };
    renderTimeline();
  }

  // 요약 한 줄 — "실사 N건 · (사업장 N곳) · 중대 지적(OAI) N건 · 처음 ~ 마지막".
  // [202] 사건 이력을 그릴 때는 그 이력에 놓인 실사로 센다(목록과 요약이 같은 것을 말하게).
  // 설명 문장(범위·부재)은 싣지 않는다(대표 지시 2026-12-23) — 0건이면 아무 말도 하지 않는다.
  function renderInspSummary() {
    if (inspNoteEl) { inspNoteEl.textContent = ""; inspNoteEl.hidden = true; }
    if (!inspSubEl) return;
    var total = 0, oai = 0, other = 0, otherOai = 0, first = "", last = "";
    if (historyMode() || eventRows(LAST_EVENTS).length) {
      // 기간은 실사만이 아니라 **이력 전체**(첫 줄 ~ 마지막 줄) — 바로 아래 줄들과 어긋나 보이지 않게(2026-12-23 지시).
      var n = inspTally();
      total = n.total; oai = n.oai; other = n.other; otherOai = n.otherOai; first = n.first; last = n.last;
    } else if (LAST_INSP && LAST_INSP.totals) {
      var t = LAST_INSP.totals;
      total = Number(t.inspections || 0);
      oai = Number(t.oai || 0);
      first = t.first_inspection_end_date || "";
      last = t.last_inspection_end_date || "";
    }
    // [203] 국내 기록 건수(묶기 전 문서 수) · 유효한 적합판정 곳 수 — 0 인 항목은 적지 않는다.
    // 다른 등록 이름의 실사는 맨 앞에 둔다(이 업체 실사 수 바로 뒤).
    var kr = [];
    if (other) kr.push(otherOai
      ? _t("다른 등록 이름의 실사 {n}건(OAI {k}건)", { n: other, k: otherOai }) : _t("다른 등록 이름의 실사 {n}건", { n: other }));
    if (historyMode()) {
      var nR = 0, nA = 0, nG = 0;
      mfdsEvents().forEach(function (e) {
        if (e.kind === "mfds_recall") nR += 1;
        else if (e.kind === "mfds_admin_action") nA += 1;
        else if (e.kind === "mfds_gmp_inspection") nG += 1;
      });
      siteRecords().forEach(function (x) {
        if (x.kind === "mfds_gmp_inspection" && !mfdsEvents().some(function (e) { return e.ref === x.source_ref; })) nG += 1;
      });
      if (nR) kr.push(_t("회수 {n}건", { n: nR }));
      if (nA) kr.push(_t("행정처분 {n}건", { n: nA }));
      if (nG) kr.push(_t("식약처 GMP 실사 {n}건", { n: nG }));
      var nC = mfdsCerts().length;
      if (nC) kr.push(_t("적합판정 {n}곳", { n: nC }));
    }
    if (!total && !kr.length) { inspSubEl.textContent = ""; return; }
    var sub_ = "";
    if (total) {
      sub_ = _t("실사 {n}건", { n: total });
      if (oai) sub_ += _t(" · 중대 지적(OAI) {n}건", { n: oai });   // 0건 항목은 적지 않는다(2026-12-23 지시)
    }
    if (kr.length) sub_ += (sub_ ? " · " : "") + kr.join(" · ");
    inspSubEl.textContent = sub_;
    if (first && last) {
      inspSubEl.textContent = sub_ + " · ";
      var span = el("span", null, dateSpan(first, last));
      span.style.whiteSpace = "nowrap";      // 휴대폰에서 날짜 중간('2018-')에 줄이 갈리지 않게
      inspSubEl.appendChild(span);
    }
  }

  // [두 화면 맞추기 2026-12-28] 수입경보는 정적 업체 페이지와 같은 자료(assets/firm-alerts.json)로 맞춘다.
  // 사건 표는 업체의 첫 등재일 한 줄뿐이고(뒤에 오른 공장의 날짜가 없다) 매칭 조건도 더 좁아,
  // 같은 업체의 두 화면이 다른 날짜를 말하거나 한쪽에만 경보가 있었다. 자료를 못 받으면 종전 그대로.
  function fetchFirmAlerts() {
    return fetch(assetRoot + "assets/firm-alerts.json").then(function (r) { return r.ok ? r.json() : null; })
      .then(function (d) { return d && d.schema === "grm-firm-alerts/v1" ? d : null; })
      .catch(function () { return null; });
  }
  // [2026-12-28] 같은 회사의 식약처 화면 ↔ FDA 화면. 주소까지 확인한 짝(data/firm_ko_en.json)만 온다 — 이름으로 잇지 않는다.
  function renderPair(data, firmKey) {
    var p = data && data.pairs && data.pairs[firmKey];
    if (!p || !p.key || !watchEl || !watchEl.parentNode) return;
    var a = el("a", "fp-filter-out", p.to === "mfds" ? _t("식약처 기록") : _t("FDA 기록"));
    a.href = "?key=" + encodeURIComponent(p.key);
    watchEl.parentNode.insertBefore(a, watchEl);
  }
  function mergeAlerts(ev, data, firmKey) {
    if (!data || !ev || !Array.isArray(ev.events)) return ev;
    var sites = data.sites || {}, seen = {}, out = [];
    function add(base, rows, name) {
      rows.forEach(function (s) {
        out.push(Object.assign({}, base, {
          event_id: "ia|" + base.source_ref + "|" + s[0], at: s[0], published_on: s[0],
          site: s[1] ? { name: name || "", city: s[1] } : base.site || null,
        }));
      });
    }
    ev.events.forEach(function (e) {
      if (!e || e.kind !== "fda_import_alert") { out.push(e); return; }
      if (!sites[e.source_ref]) { seen[e.source_ref] = true; out.push(e); return; }
      if (seen[e.source_ref]) return;   // 사건 표가 날짜별 줄을 이미 주더라도 한 번만 편다
      seen[e.source_ref] = true;
      add(e, sites[e.source_ref], "");
    });
    (Object.prototype.hasOwnProperty.call(data.by_key || {}, firmKey) ? data.by_key[firmKey] : []).forEach(function (a) {
      if (seen[a.ref]) return;
      seen[a.ref] = true;
      add({ kind: "fda_import_alert", source_ref: a.ref, alert_no: a.no, active: true, listed_as_of: data.measured_on,
            fei: null, occurred_on: null, verdict: null, same_inspection_as: null }, a.sites, a.name);
    });
    return Object.assign({}, ev, { events: out });
  }

  // [202] firm_event_timeline — 실패(미적용 404 포함)하면 LAST_EVENTS 는 null 로 남고 종전 목록 그대로.
  function fetchFirmEvents(firmKey) {
    var alerts = fetchFirmAlerts();
    alerts.then(function (d) { renderPair(d, firmKey); });
    return _fetchT(rpcEndpoint("firm_event_timeline"), {
      method: "POST",
      headers: { apikey: key, Authorization: "Bearer " + key, "Content-Type": "application/json" },
      body: JSON.stringify({ p_firm_key: firmKey }),
    }).then(function (r) {
      if (!r.ok) throw new Error("firm_event_timeline " + r.status);
      return r.json();
    }).then(function (ev) {
      return alerts.then(function (d) { return mergeAlerts(ev, d, firmKey); });
    });
  }

  // [219] firm_site_records — 화면에 이미 있는 FEI 로만 묻는다. 실패(미적용 404 포함)하면 종전 화면 그대로.
  function loadSiteRecords() {
    var feis = [];
    eventRows(LAST_EVENTS).forEach(function (e) { if (e && e.fei && feis.indexOf(e.fei) < 0) feis.push(e.fei); });
    if (!feis.length) return Promise.resolve();
    return _fetchT(rpcEndpoint("firm_site_records"), {
      method: "POST",
      headers: { apikey: key, Authorization: "Bearer " + key, "Content-Type": "application/json" },
      body: JSON.stringify({ p_feis: feis.slice(0, 100) }),
    }).then(function (r) {
      if (!r.ok) throw new Error("firm_site_records " + r.status);
      return r.json();
    }).then(function (d) {
      if (d && Array.isArray(d.records) && d.records.length) { LAST_SITE = d; renderTimeline(); }
    }).catch(function () { /* 종전 화면 */ });
  }

  // [229] firm_hc_sites — 캐나다 보고서가 있는 화면만 묻는다. 실패(미적용 404 포함)하면 종전 화면 그대로.
  function loadHcSites() {
    var refs = LAST_DOCS.filter(function (d) { return d && d.source === "Health Canada Inspection" && d.raw_signal_id; })
      .map(function (d) { return d.raw_signal_id; });
    if (!refs.length) return Promise.resolve();
    return _fetchT(rpcEndpoint("firm_hc_sites"), {
      method: "POST",
      headers: { apikey: key, Authorization: "Bearer " + key, "Content-Type": "application/json" },
      body: JSON.stringify({ p_refs: refs.slice(0, 200) }),
    }).then(function (r) {
      if (!r.ok) throw new Error("firm_hc_sites " + r.status);
      return r.json();
    }).then(function (d) {
      if (d && typeof d === "object" && !Array.isArray(d) && Object.keys(d).length) { LAST_HC = d; renderTimeline(); }
    }).catch(function () { /* 종전 화면 */ });
  }

  // [203] firm_mfds_timeline — 실패(미적용 404 포함)하면 LAST_MFDS 는 null 로 남고 종전 화면 그대로.
  function fetchFirmMfds(firmKey) {
    return _fetchT(rpcEndpoint("firm_mfds_timeline"), {
      method: "POST",
      headers: { apikey: key, Authorization: "Bearer " + key, "Content-Type": "application/json" },
      body: JSON.stringify({ p_firm_key: firmKey }),
    }).then(function (r) {
      if (!r.ok) throw new Error("firm_mfds_timeline " + r.status);
      return r.json();
    });
  }

  // [209] firm_mfds_cert_only — 우리 쪽 문서도 연결도 없고 적합판정만 있는 업체. 국내 기록이 비었을 때만 부른다.
  // 404(미적용)는 '없음'으로 보고 종전 결과를 그대로 쓴다. 그 밖의 실패는 실패로 남긴다('없는 업체'로 단정하지 않게).
  function fetchFirmMfdsOrCerts(firmKey) {
    return fetchFirmMfds(firmKey).then(function (kr) {
      if (!krValid(kr) || kr.events.length || kr.certs.length) return kr;
      return _fetchT(rpcEndpoint("firm_mfds_cert_only"), {
        method: "POST",
        headers: { apikey: key, Authorization: "Bearer " + key, "Content-Type": "application/json" },
        body: JSON.stringify({ p_firm_key: firmKey }),
      }).then(function (r) {
        if (r.status === 404) return kr;
        if (!r.ok) throw new Error("firm_mfds_cert_only " + r.status);
        return r.json().then(function (d) { return krValid(d) ? d : kr; });
      });
    });
  }

  function fetchInspectionHistory(firmKey) {
    return _fetchT(rpcEndpoint("fda_inspection_firm"), {
      method: "POST",
      headers: { apikey: key, Authorization: "Bearer " + key, "Content-Type": "application/json" },
      body: JSON.stringify({ p_firm_key: firmKey }),
    }).then(function (r) {
      if (!r.ok) throw new Error("fda_inspection_firm " + r.status);
      return r.json();
    });
  }

  // [빈 프로필 2026-12-24] 공개 지적 문서가 없는 업체도 실사·이력·국내 기록이 있으면 업체 화면이다.
  // 세 요청을 모두 기다린 뒤 판정한다 — 끝나기 전에 '없는 업체'를 띄우지 않는다.
  // 기록이 하나라도 있으면 그린다 / 셋 다 성공했는데 비었으면 '없는 업체' / 비었는데 실패가 섞이면 '준비 중'.
  function settle(p) {
    return p.then(function (v) { return { ok: true, v: v }; }, function () { return { ok: false, v: null }; });
  }
  function inspRows(insp) {
    return insp && typeof insp === "object" && Array.isArray(insp.inspections) ? insp.inspections : [];
  }
  function eventRows(ev) {
    return ev && typeof ev === "object" && Array.isArray(ev.events) ? ev.events : [];
  }
  function krValid(kr) {
    return !!(kr && typeof kr === "object" && Array.isArray(kr.events) && Array.isArray(kr.certs));
  }
  function recordsName(insp, ev, firmKey) {
    var rows = inspRows(insp);
    for (var i = 0; i < rows.length; i++) if (rows[i] && rows[i].legal_name) return rows[i].legal_name;
    var evs = eventRows(ev);
    for (var j = 0; j < evs.length; j++) if (evs[j] && evs[j].site && evs[j].site.name) return evs[j].site.name;
    return firmKey;
  }
  function hideProfileBlocks() {
    // author CSS 의 display 가 hidden 속성을 이기므로 style 로 접는다.
    statsEl.style.display = "none";
    [catEl, yearEl].forEach(function (n) {
      var sec = n && n.closest ? n.closest("section") : null;
      if (sec) sec.style.display = "none";
    });
  }
  function loadRecordsOnly(firmKey) {
    return Promise.all([
      settle(fetchInspectionHistory(firmKey)),
      settle(fetchFirmEvents(firmKey)),
      settle(fetchFirmMfdsOrCerts(firmKey)),
    ]).then(function (out) {
      var insp = out[0], ev = out[1], kr = out[2];
      var has = inspRows(insp.v).length > 0 || eventRows(ev.v).length > 0 ||
        (krValid(kr.v) && (kr.v.events.length > 0 || kr.v.certs.length > 0));
      if (!has) {
        if (insp.ok && ev.ok && kr.ok) {
          showState("notfound");
        } else {
          showState("error");
        }
        return;
      }
      var name = recordsName(insp.v, ev.v, firmKey);
      renderAll({ display_name: name, totals: {}, by_category: [], repeats: [], by_year: [], documents: [] });
      hideProfileBlocks();
      if (insp.ok) LAST_INSP = { inspections: inspRows(insp.v).slice(0, INSP_ROWS), totals: (insp.v || {}).totals || {} };
      if (ev.ok && Array.isArray((ev.v || {}).events)) LAST_EVENTS = ev.v;
      if (krValid(kr.v)) LAST_MFDS = kr.v;
      renderTimeline();
      showState("content");
      initWatchlist(firmKey, name);
      loadSiteRecords();
    });
  }

  var firmKeyParam = getFirmKeyParam();

  if (!url || !key) {
    // env(SUPABASE_URL/ANON_KEY) 미설정 — findings.js/trends.js 와 동일한 "준비 중" 폴백.
    showState("loading");
    loadingEl.textContent = _t("업체 프로파일 준비 중입니다.");
  } else if (!firmKeyParam) {
    // [존 재편] 키가 없으면 "찾을 수 없음"이 아니라 **조회 랜딩**이다. 재편 전에는
    // 여기서 막다른 안내로 끝나 페이지가 스스로 진입로가 되지 못했다.
    showState("lookup");
    if (lookInputEl) lookInputEl.focus();
  } else {
    showState("loading");
    Promise.all([fetchFirmProfile(firmKeyParam), _fetchDocPages(assetRoot)])
      .then(function (out) {
        var data = out[0];
        // 013 은 미존재 firm_key 에도 에러 없이 빈 구조(display_name "")를 반환한다
        // (계약, 013_findings_firm_key.sql §(C) 참조) — 그 경우만 "찾을 수 없음".
        if (!data || typeof data !== "object" || !(data.display_name || "")) {
          return loadRecordsOnly(firmKeyParam);
        }
        renderAll(data);
        showState("content");
        // 워치리스트는 프로파일 로드 성공 후에만 배선(실패해도 본기능 무장애 — 내부에서
        // env/lib/세션/015 미적용을 각각 방어하고 조용히 hidden 유지).
        initWatchlist(firmKeyParam, data.display_name || "");
        // [063] FDA 실사 이력 — 본기능과 독립 promise 체인. 실패(미적용 라이브의
        // 404 포함)해도 이 블록만 hidden 으로 남는다.
        fetchInspectionHistory(firmKeyParam)
          .then(function (insp) { renderInspections(insp); })
          .catch(function () { /* 조용히 숨김 유지 */ });
        fetchFirmEvents(firmKeyParam)
          .then(function (ev) {
            if (ev && typeof ev === "object" && Array.isArray(ev.events)) {
              LAST_EVENTS = ev;
              renderTimeline();
              loadSiteRecords();
            }
          })
          .catch(function () { /* 종전 목록 유지 */ });
        fetchFirmMfds(firmKeyParam)
          .then(function (kr) {
            if (kr && typeof kr === "object" && Array.isArray(kr.events) && Array.isArray(kr.certs)) {
              LAST_MFDS = kr;
              renderTimeline();
            }
          })
          .catch(function () { /* 국내 칸 없이 종전 화면 */ });
      })
      .catch(function () {
        // RPC 404(013 미적용 라이브)·network 실패 — "찾을 수 없음"이 아니라 "준비 중".
        showState("error");
      });
  }
})();
