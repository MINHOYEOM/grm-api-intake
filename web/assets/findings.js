/* GRM 지적사항 검색 (FIND-1 M3c, 국문 우선표시+카테고리 라벨 M6d, 대시보드 밴드 M7,
 * 카드 UX 오버홀 M10b, 탐색 툴바 오버홀 M10c, 문서 중심 열람 재편) — 정적·클라이언트사이드,
 * 순수 fetch(PostgREST 직접 호출).
 *
 * [서버 canonical search] 검색·필터·정렬·문서묶음·페이지네이션·파셋·대시보드 집계의 정본은
 * findings_search RPC(026/027)다 — 이 파일은 **결과를 소비만** 한다. 클라이언트가 코퍼스
 * 일부를 로드해 그 위에서 집계하면 화면 숫자가 DB 진실과 갈린다(실측: 화면 FDA 483 (910)
 * vs DB 8,078). 따라서 전역 행 배열을 두지 않는다 — 화면은 LAST.documents(서버가 이미
 * 잘라 보낸 현재 페이지)만 그린다. 검색어/필터/정렬/페이지가 바뀌면 새로 요청한다.
 *
 * [문서 중심 열람] 열람 단위는 observation 조각이 아니라 문서·업체다(Redica 등 상용
 * 규제 인텔리전스 검증 패턴) — 서버가 raw_signal_id 로 묶어 보낸 문서 1건을 buildDocCard()
 * 문서 카드 1장으로 렌더한다. observation 단위 카드(buildCard()) 자체는 무변경으로 문서
 * 카드 내부에 재사용된다. documents[].findings 는 **매치된 지적만** 담는다(문서 전체가
 * 아니다) — matched_findings 가 그 개수다.
 *
 * supabase-js CDN 미사용 — 인증 불필요한 anon 호출 뿐이라 REST 엔드포인트를 직접 fetch 한다.
 * findings_search/findings_document 는 security invoker 라 공개 게이트를 RLS(010)가 강제한다
 * — 클라이언트가 게이트 술어를 복제하지 않는다.
 * cfg(url/key) 는 템플릿의 #grm-findings-cfg data-속성(env-param, 미설정이면 빈 문자열)에서
 * 읽는다. 둘 중 하나라도 없으면 오류가 아니라 "준비 중" 안내로 조용히 종료한다(정적 페이지
 * 골든 결정론 — env 값과 무관하게 findings.html 자체 출력은 항상 동일 byte).
 *
 * 렌더는 전부 textContent/createElement 로만 한다(innerHTML 에 데이터 삽입 금지) — findings
 * 는 원문에서 자동 추출한 자유 텍스트라 이스케이프 누락 시 XSS 위험이 크다(archive.js 의
 * search-index.json 은 렌더러가 이미 생성한 신뢰 데이터라 다른 계약). 매칭어 하이라이트
 * (M10b P1)도 이 계약을 지킨다 — appendHighlighted() 는 text node 분할 + createElement
 * ("mark") 조립로만 구현하고, innerHTML/정규식 치환 문자열 삽입은 쓰지 않는다.
 *
 * [동기화 규칙] CATEGORY_LABELS 는 grm_findings.FINDING_TAXONOMY 의 20개 code/label_ko/
 * label_en 과 완전히 일치해야 한다 — web/tests/test_render.py 가 대조 테스트로 강제한다.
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

  var cfg = document.getElementById("grm-findings-cfg");
  var loadingEl = document.getElementById("fnd-loading");
  var errorEl = document.getElementById("fnd-error");
  var emptyEl = document.getElementById("fnd-empty");
  var resultsEl = document.getElementById("fnd-results");
  var countEl = document.getElementById("fnd-count");
  if (!cfg || !loadingEl || !errorEl || !emptyEl || !resultsEl || !countEl) return;

  var url = (cfg.getAttribute("data-url") || "").trim();
  var key = (cfg.getAttribute("data-key") || "").trim();
  // [문서 페이지 간선 2026-09-18] 자산 경로를 계산하려면 트리 깊이가 필요하다
  // (한국어 /findings/ 와 영어 /en/findings/ 가 같은 /assets/ 를 쓴다). 구버전
  // 셸(이 속성이 없는 캐시 HTML)에서는 빈 문자열이라 멤버십 fetch 만 조용히
  // 실패하고 검색 자체는 그대로 돈다.
  var root = (cfg.getAttribute("data-root") || "").trim();
  // 명단은 언어 무관 공유 자산이라 **사이트 루트** 기준이다(rel_root 로 받으면
  // 영어 화면이 /en/assets/... 로 가서 404 — 실제로 그렇게 죽어 있었다).
  var assetRoot = (cfg.getAttribute("data-asset-root") || "").trim();

  // [내용부터 2026-12-28] 구독 칸은 #fnd-results 안에 하나 있다(셋째 문서 뒤). 목록을 갈 때 칸은 제자리에 두고
  // 둘레만 바꾼다 — 칸을 떼었다 붙이면 이메일을 쓰던 사람의 커서가 사라진다. 칸이 없는 화면에서는 종전과 같다.
  var subBox = resultsEl.querySelector ? resultsEl.querySelector(".grm-inl") : null;
  function clearResults() {
    if (!subBox) { resultsEl.textContent = ""; return; }
    Array.prototype.slice.call(resultsEl.childNodes).forEach(function (n) { if (n !== subBox) resultsEl.removeChild(n); });
  }
  function fillResults(cards) {
    cards.forEach(function (n, i) {
      if (subBox && i < 3) resultsEl.insertBefore(n, subBox); else resultsEl.appendChild(n);
    });
  }

  function showState(which) {
    loadingEl.hidden = which !== "loading";
    errorEl.hidden = which !== "error";
    emptyEl.hidden = which !== "empty";
  }

  if (!url || !key) {
    showState("loading");
    loadingEl.textContent = _t("검색 서비스 준비 중입니다.");
    return;
  }

  // grm_findings.FINDING_TAXONOMY verbatim (code -> {ko, en}). 카드 카테고리 표시=ko,
  // 드롭다운 옵션 표시="{ko} · {en}"(snake_case 코드는 어디에도 노출하지 않는다).
  // v3(2026-07-12): FINDING_TAXONOMY 순서 변경(complaint_recall, computer_system_validation
  // 이동)에 맞춰 선언 순서도 동기화 -- code/label 값 자체는 불변(20개).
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

  // [동기화 규칙 — 056] ISO 3166-1 alpha-2 코드 → 한국어 국가명. 매핑 정본은
  // web/migrations/055_findings_country_key.sql 의 public.grm_normalize_country() /
  // grm_findings.py 의 _COUNTRY_CODE_MAP(고유 코드 77개) — trends.js COUNTRY_LABELS_KO 와
  // 동일 계약을 복제한다(다른 파일이라 import 불가, 계약만 복제하는 기존 관례).
  // 매핑에 없는 코드는 코드 자체를 그대로 보여준다(빈칸/추측 번역 금지).
  var COUNTRY_LABELS_KO = {
    US: _t("미국"),
    KR: _t("대한민국"),
    PR: _t("푸에르토리코"),
    IN: _t("인도"),
    CN: _t("중국"),
    JP: _t("일본"),
    DE: _t("독일"),
    CA: _t("캐나다"),
    FR: _t("프랑스"),
    GB: _t("영국"),
    IS: _t("아이슬란드"),
    IT: _t("이탈리아"),
    MY: _t("말레이시아"),
    ES: _t("스페인"),
    BE: _t("벨기에"),
    HU: _t("헝가리"),
    TW: _t("대만"),
    CH: _t("스위스"),
    CY: _t("키프로스"),
    AU: _t("호주"),
    IE: _t("아일랜드"),
    SE: _t("스웨덴"),
    JO: _t("요르단"),
    GR: _t("그리스"),
    DK: _t("덴마크"),
    NL: _t("네덜란드"),
    MX: _t("멕시코"),
    CZ: _t("체코"),
    LT: _t("리투아니아"),
    PL: _t("폴란드"),
    CL: _t("칠레"),
    AT: _t("오스트리아"),
    RO: _t("루마니아"),
    ZA: _t("남아프리카공화국"),
    BD: _t("방글라데시"),
    ID: _t("인도네시아"),
    LB: _t("레바논"),
    PT: _t("포르투갈"),
    SK: _t("슬로바키아"),
    LK: _t("스리랑카"),
    TR: _t("튀르키예"),
    NO: _t("노르웨이"),
    FI: _t("핀란드"),
    VN: _t("베트남"),
    BY: _t("벨라루스"),
    SI: _t("슬로베니아"),
    IL: _t("이스라엘"),
    // [057] FDA Data Dashboard API CountryName 확장분(21개 신규 코드 — SG/BR/TH/MT/
    // AR/HR/HK/CO/NZ/BG/DO/LV/OM/CR/EG/MO/PH/UY/AW/EE/AE. KR/CZ/FI/IL/SI/NO 는
    // 위 47개 안에 이미 있으므로 여기서 다시 추가하지 않는다 — 같은 나라의 DDAPI
    // 표기가 다른 코드로 오추가되지 않도록 057 확장분 중 기존 코드 재사용 6개는
    // 의도적으로 생략했다).
    SG: _t("싱가포르"),
    BR: _t("브라질"),
    TH: _t("태국"),
    MT: _t("몰타"),
    AR: _t("아르헨티나"),
    HR: _t("크로아티아"),
    HK: _t("홍콩"),
    CO: _t("콜롬비아"),
    NZ: _t("뉴질랜드"),
    BG: _t("불가리아"),
    DO: _t("도미니카공화국"),
    LV: _t("라트비아"),
    OM: _t("오만"),
    CR: _t("코스타리카"),
    EG: _t("이집트"),
    MO: _t("마카오"),
    PH: _t("필리핀"),
    UY: _t("우루과이"),
    AW: _t("아루바"),
    EE: _t("에스토니아"),
    AE: _t("아랍에미리트"),
    // [215] 경고서한에 적혔지만 이름표에 없던 나라.
    TC: _t("터크스 케이커스 제도"),
    AL: _t("알바니아"),
    RU: _t("러시아"),
    HN: _t("온두라스"),
    AM: _t("아르메니아"),
    UA: _t("우크라이나"),
    GT: _t("과테말라"),
    PA: _t("파나마"),
    VU: _t("바누아투"),
  };

  // country_key='' 버킷은 findings_search(056) 에서 sentinel 값 "UNKNOWN" 으로 필터링한다
  // (p_country='' 는 이미 "필터 없음"을 뜻하므로 미확인을 빈 문자열로 표현할 수 없다 —
  // 056 마이그레이션 주석 참조). 화면 라벨은 "미확인"으로 고정한다(추측 번역과 무관 —
  // 이건 실제로 소재국을 모른다는 뜻이다).
  var COUNTRY_UNKNOWN_VALUE = "UNKNOWN";

  function countryLabelKo(code) {
    if (code === COUNTRY_UNKNOWN_VALUE) return _t("미확인");
    return COUNTRY_LABELS_KO[code] || code;
  }

  // [PR-0 딥링크] /findings/?finding_id=finding-<24hex> 공유 URL. 형식은 grm_findings.py:706
  // "finding-" + stable_hash(...)[:24] (sha256 hexdigest 앞 24자, 항상 소문자 hex)와 일치해야
  // 한다 — 형식 불일치는 fetch 없이 곧장 "찾을 수 없음"으로 처리한다(§1).
  var FINDING_ID_RE = /^finding-[0-9a-f]{24}$/;
  var DEEP_LINK_PARAM = "finding_id";
  // [#804 본문 전용 검색] 용어사전 사례 링크가 붙이는 `?text=1` — 값이 "1"일 때만 켠다.
  var TEXT_ONLY_PARAM = "text";

  // [M15] 전면 재설계 — 소스·증거등급·검토상태 칩 그룹을 카테고리·발행월과 동일한
  // <select> 로 통일했다(균일 셀렉트 행). state 키 구조·URL 파라미터·매칭 로직은 M3c
  // 이후 불변 — DOM 배선만 단일 경로(SELECT_FACETS)로 단순화됐다. 옛 칩 파셋 정의는 제거.
  // [M14] 기관(agency) 은 이미 DOM 에서 제거했다 — 소스(FDA 483/FDA Warning Letter/MFDS)가
  // 이미 기관을 포함하는 상위 구분이라 "MFDS" 가 기관·소스 양쪽에 중복 노출되던 혼란을
  // 없앤다. state.agency·URL param(agency)·서버 필터 인자(p_agency)는 그대로 유지한다 —
  // URL 로 agency 파라미터가 들어오면 여전히 필터가 적용된다(하위호환).
  var SELECT_FACETS = [
    ["fnd-f-source", "source"],
    ["fnd-f-evidence", "evidence_level"],
    ["fnd-f-status", "review_status"],
    ["fnd-f-category", "category_code"],
    ["fnd-f-month", "month"],
  ];
  // [056] #fnd-f-country 는 이 배열에 넣지 않는다 — SELECT_FACETS 는 LAST.facets(자기 축
  // 제외 파셋)에서 옵션을 채우는데, 국가 축은 findings_search 가 facets.by_country 를
  // 내려주지 않는다(임무서 지정: dash.by_country 만 신설). 대신 buildCountrySelect()/
  // refreshCountrySelectUI() 가 LAST.dash.by_country(현재 결과 집합 분포, 자기 축 포함)로
  // 별도 배선한다 — state/URL/칩 계약은 다른 필터와 동일(country 키로 참여).
  // [M15] 적용 필터 칩 행(#fnd-active) 라벨 — 정렬(sort)은 필터가 아니므로 대상에서
  // 제외한다. 값 포맷터는 selectOptionLabel 과 별개(칩엔 건수 병기가 필요 없다).
  // agency 는 M14 이후 화면 컨트롤이 없지만 URL(?agency=)로는 여전히 걸린다 — 보이지 않는
  // 필터가 결과를 좁히는 상태를 드러내는 것이 이 칩 행의 존재 이유이므로 칩에는 포함한다.
  var ACTIVE_FILTER_DEFS = [
    ["q", _t("검색"), function (v) { return v; }],
    ["agency", _t("기관"), function (v) { return v; }],
    ["source", _t("소스"), function (v) { return v; }],
    ["evidence_level", _t("근거 수준"), function (v) { return EVIDENCE_LABEL[v] || v; }],
    ["review_status", _t("확인 상태"), function (v) { return STATUS_LABEL[v] || v; }],
    ["category_code", _t("카테고리"), function (v) { var c = CATEGORY_LABELS[v]; return c ? c.ko : v; }],
    ["month", _t("발행월"), function (v) { return v; }],
    ["country", _t("국가"), function (v) { return countryLabelKo(v); }],
  ];

  // [관련도순 2026-12-03] 검색어가 있으면 관련도(본문 일치 > 업체명 > 분류·문서 정보만) → 최신순.
  // 검색어가 없으면 서버가 최신순과 같은 순서를 준다(점수가 모두 0).
  var SORT_VALUES = ["relevance", "date_desc", "date_asc", "firm_asc"];
  // [다국어 2026-09-04] 원문 언어 축(서버 p_orig_lang, 마이그 074). 영어판의 기본은
  // "원문이 영어인 지적"이고 한국어판은 제한이 없다 — 정적 문서 페이지가 이미 그렇게
  // 하고 있었는데(doc_is_english, 4단계) 런타임 검색만 안 해서, 영어 사용자가 여는 첫
  // 3쪽 지적 135건 중 90건이 한글 본문이었다(2026-09-04 라이브 실측).
  // ★값이 'all' 이지 빈 문자열이 아닌 이유: syncStateToUrl 은 falsy 를 URL 에 싣지
  //   않는다. 빈 문자열로 두면 **사용자가 푼 필터가 URL 에 안 남아** 새로고침·공유 시
  //   조용히 되살아난다(푼 것이 되돌아오는 것은 고장이다).
  var ORIG_LANG_DEFAULT = _isEn ? "en" : "all";
  // [#804 본문 전용 검색] `text_only` — findings_search RPC 의 p_text_only(082 마이그레이션)
  // 를 켠 채로 검색하는 모드. 용어사전 사례 링크가 `?text=1` 로 들어올 때만 켜진다(기본
  // false — 화면 검색은 여전히 분류 코드·document_id 등도 매치하는 넓은 검색이다).
  // orig_lang 과 달리 URL_KEYS 제네릭 루프에 넣지 않는다 — URL 값은 "1"(불리언이 아니라
  // 문자열)이어야 해서 syncStateToUrl/readStateFromUrl 양쪽에 개별 처리를 둔다(아래).
  var DEFAULT_STATE = {
    q: "", agency: "", category_code: "", source: "", evidence_level: "",
    review_status: "", month: "", country: "", sort: "relevance",
    orig_lang: ORIG_LANG_DEFAULT, text_only: false,
  };
  var state = {
    q: "", agency: "", category_code: "", source: "", evidence_level: "",
    review_status: "", month: "", country: "", sort: "relevance",
    orig_lang: ORIG_LANG_DEFAULT, text_only: false,
  };
  var debounceTimer = null;

  // [서버 canonical search] LAST=가장 최근 findings_search 응답 전체(documents/totals/
  // facets/dash/page/pages/sort). 화면의 모든 숫자·옵션·카드가 여기서만 나온다 — 별도
  // 파생 캐시를 두면 그 순간 두 진실이 생기고, 그게 "화면 910 vs DB 8,078"의 구조적
  // 원인이었다. null=첫 응답 도착 전(가드 필요).
  // DOCS_PER_PAGE=문서 카드 수(서버 p_docs_per_page 로 그대로 넘긴다 — 서버가 1~100 으로
  // 클램프한다). currentPage=1-based 현재 페이지. navToken=연타 방어용 세대 카운터 —
  // ★LAST 대입은 이 토큰 검사를 통과한 응답만 한다(먼저 나간 요청이 늦게 도착해 최신
  // 결과를 덮어쓰는 것을 막는 유일한 장치).
  var LAST = null;
  var DOCS_PER_PAGE = 24;
  var currentPage = 1;
  var navToken = 0;
  // state 키 → findings_search facets/dash 축 이름. 서버 응답의 축 배열은 [{v,c}] 형태다.
  var FACET_AXIS = {
    source: "by_source",
    category_code: "by_category",
    month: "by_month",
    evidence_level: "by_evidence",
    review_status: "by_review_status",
    agency: "by_agency",
  };
  // [선로딩 c] 페이지네이션 버튼(처음/이전/번호/다음/끝) 클릭으로 촉발된 이동에서만 완료
  // 후 결과 목록 상단으로 스크롤한다 — goToPageFromPager() 가 세팅, goToPage() 의 완료
  // 콜백이 소비 후 즉시 리셋한다. 필터/검색/정렬 변경발 goToPage(1) 리셋은 스크롤하지
  // 않는다(검색창에 타이핑할 때마다 화면이 튀는 것을 방지).
  var pendingScrollAfterNav = false;

  // [PR-0 딥링크] deepLinkParam=URL 에서 읽은 원본 finding_id 값 — exitDeepLinkMode() 가
  // 지울 때까지 유지되며(found/notfound 상태와 무관하게 "이 세션에 딥링크 관심사가 아직
  // 살아있다"는 단일 플래그), 파라미터 자체가 없으면 처음부터 null 이라 이하 전 로직이
  // no-op 로 남아 일반 모드 회귀가 0이다. deepLinkStatus="found"|"notfound"|""(미확정/비활성).
  // rowsReady=첫 findings_search 응답 도착 여부 — maybeFinishInit() 이 딥링크 해석 완료와
  // 함께 둘 다 기다렸다가 깜빡임 없이 한 번만 최종 렌더를 확정한다.
  var deepLinkParam = null;
  var deepLinkStatus = "";
  var deepLinkDocRows = null;
  var deepLinkPending = false;
  var rowsReady = false;
  var bannerEl = null;

  // [FIND-1 S1] 유사 문구 검색(렉시컬, 018_findings_similar_lexical.sql RPC 소비) — 정직
  // 표기: trigram+FTS 하이브리드 매칭일 뿐, 뜻을 이해해 찾아주는 방식이 아니다(마이그레이션
  // 주석과 동일 원칙 — UI 명칭은 반드시 "유사 문구 검색" 고정). RPC 는 아직 라이브 DB 에 미적용일 수 있어
  // (컨트롤타워가 별도 적용) 실패/빈 결과는 조용히 기존 키워드 검색으로 폴백한다 — 토글이
  // 켜져 있어도 페이지는 항상 정상 동작해야 한다(§ RPC 미적용 방어). similarFetchToken 은
  // 연타/모드전환 시 오래된 응답을 무시하는 세대 카운터(goToPage() 의 navToken 관례와 동형).
  var SIMILAR_MIN_QUERY_LEN = 2;
  var SIMILAR_LIMIT = 20;
  var similarMode = false;
  var similarToggleBtn = null;
  var similarFetchToken = 0;

  var qInput = document.getElementById("fnd-q");
  var sortSel = document.getElementById("fnd-sort");
  var filtersEl = document.getElementById("fnd-filters");
  var filtersToggleBtn = document.getElementById("fnd-filters-toggle");
  var filtersBadgeEl = document.getElementById("fnd-filters-badge");
  var activeEl = document.getElementById("fnd-active"); // [M15] 적용 필터 칩 행
  var advEl = document.getElementById("fnd-adv"); // [상세 필터 2026-11-16] 근거 수준·확인 상태
  var advToggleBtn = document.getElementById("fnd-adv-toggle");
  function setAdvOpen(open) {
    if (!advEl || !advToggleBtn) return;
    advEl.hidden = !open;
    advToggleBtn.setAttribute("aria-expanded", open ? "true" : "false");
  }
  var langNoteEl = document.getElementById("fnd-langnote"); // [다국어] 원문 언어 공지(영어 트리 전용)
  var textOnlyNoteEl = document.getElementById("fnd-textonlynote"); // [#804] 본문 전용 검색 공지(두 트리 공통)

  // 숫자 표기는 읽는 언어를 따른다 — 자릿구분이 언어마다 다르다.
  function nfmt(n) { return Number(n || 0).toLocaleString(_isEn ? "en-US" : "ko-KR"); }
  var dashToggleBtn = document.getElementById("fnd-dash-toggle");
  var dashGridEl = document.getElementById("fnd-dash-grid");

  // [공개 범위 투명성] 커버리지 노트 — 메인 검색(findings_search)과 완전히 독립된 별도
  // fetch(findings_stats RPC, trends.js 와 동일 엔드포인트). 성공 시에만 노트를 채우고
  // 노출한다 — 실패(RPC 미존재 등)해도 이 노트만 hidden 유지, 검색 본기능엔 영향 없다.
  var coverageNoteEl = document.getElementById("fnd-coverage-note");
  var coverageTextEl = document.getElementById("fnd-coverage-text");

  // [FIND-1 M7] 대시보드 밴드 — 필터 컨트롤 위 콤팩트 조망(스탯/카테고리/월별/업체).
  // 셸(findings.html)은 빈 컨테이너+hidden 만 가진다 — 다섯 엘리먼트가 모두 있을 때만
  // 활성화하고(hasDash), 없으면 검색 자체는 기존과 동일하게 계속 동작한다(하위호환).
  var dashEl = document.getElementById("fnd-dash");
  var dashStatsEl = document.getElementById("fnd-dash-stats");
  var dashCatEl = document.getElementById("fnd-dash-cat");
  var dashMonthEl = document.getElementById("fnd-dash-month");
  var dashFirmEl = document.getElementById("fnd-dash-firm");
  var hasDash = !!(dashEl && dashStatsEl && dashCatEl && dashMonthEl && dashFirmEl);

  // [문서 단위 페이지네이션] 상단(#fnd-pager-top)·하단(#fnd-pager-bottom) 페이지네이션
  // 바 — 완전히 동일한 goToPage()/renderPager() 로직을 공유한다. 구버전 셸(엘리먼트
  // 없음)에서도 조용히 no-op(hasDash 관례와 동형 방어적 조회 — renderPager()/
  // setPagerLoading() 내부에서 개별 null 체크).
  var pagerTopEl = document.getElementById("fnd-pager-top");
  var pagerBottomEl = document.getElementById("fnd-pager-bottom");

  // [sticky 미니 내비] .fnd-tools(sticky) 안의 이전/다음 버튼 — 실사용자 신고("다음 누르면
  // 화면이 밀려나 매번 위로 되돌아가 다시 눌러야 함") 해법의 본체. sticky 영역에 있으므로
  // 스크롤 위치와 무관하게 항상 같은 화면 자리에 떠 있고, instant 스크롤(goToPage 내부)과
  // 결합하면 커서를 움직이지 않고 연타로 페이지를 넘길 수 있다. 리스너는 여기서 1회만
  // 바인딩(렌더마다 재바인딩 금지) — 클릭 시점의 currentPage 를 읽어 이동한다. 구버전
  // 셸(엘리먼트 없음)에서는 조용히 no-op(pager 관례와 동형).
  var pnavEl = document.getElementById("fnd-pnav");
  var pnavPrevBtn = document.getElementById("fnd-pnav-prev");
  var pnavNextBtn = document.getElementById("fnd-pnav-next");
  if (pnavPrevBtn) {
    pnavPrevBtn.addEventListener("click", function () { goToPageFromPager(currentPage - 1); });
  }
  if (pnavNextBtn) {
    pnavNextBtn.addEventListener("click", function () { goToPageFromPager(currentPage + 1); });
  }

  // renderPager() 가 호출하는 미니 내비 상태 갱신 — 페이지 1개뿐이면 통째로 숨기고,
  // 처음/끝에서 해당 방향 버튼을 disabled 처리한다(moreMayExist 면 다음은 항상 열어둠).
  function updatePnav(current, total, moreMayExist) {
    if (!pnavEl || !pnavPrevBtn || !pnavNextBtn) return;
    if (total <= 1 && !moreMayExist) {
      pnavEl.hidden = true;
      return;
    }
    pnavEl.hidden = false;
    pnavPrevBtn.disabled = current === 1;
    pnavNextBtn.disabled = current >= total && !moreMayExist;
    pnavPrevBtn.setAttribute("aria-label", _t("이전 페이지 (현재 {current} / {total})", { current: current, total: total }));
    pnavNextBtn.setAttribute("aria-label", _t("다음 페이지 (현재 {current} / {total})", { current: current, total: total }));
  }

  // LAST.facets 의 축 배열([{v,c}]) → {v: c} 평탄화. 축 자체가 없으면(구버전 RPC 등
  // 방어) 빈 객체 — 소비 측이 건수 0 으로 자연히 떨어진다.
  function facetCounts(key2) {
    var counts = {};
    if (!LAST || !LAST.facets) return counts;
    var axis = LAST.facets[FACET_AXIS[key2]];
    if (!Array.isArray(axis)) return counts;
    axis.forEach(function (e) {
      if (e && e.v) counts[e.v] = e.c || 0;
    });
    return counts;
  }

  // 옵션 값 목록 — 서버 파셋 축이 정본이다. 파셋은 **자기 축을 뺀** 나머지 필터 기준이라
  // (표준 파세팅) 자기 축 필터가 걸려 있어도 그 축의 선택지 전체가 그대로 보인다 = 다른
  // 값으로 갈아타는 길이 항상 열려 있다.
  // 정렬은 서버 순서(건수 desc 등)를 따르지 않고 값 자체로 재정렬한다 — 드롭다운 항목이
  // 건수 변동에 따라 자리를 옮기면 같은 항목을 두 번 고르기 어렵다(월만 최신 우선).
  function collectFacetValues(key2) {
    var counts = facetCounts(key2);
    var sorted = Object.keys(counts).sort();
    if (key2 === "month") sorted.reverse(); // 최신월 우선
    return sorted;
  }

  // [영문 중복 수리 2026-09-06] `ko · en` 병기는 **한국어 화면에서 영문 원어를 같이 보여주려는**
  // 장치다. 영어 화면에서는 `cat.ko` 가 _t() 로 이미 영어(= cat.en 과 같은 문자열)라 그대로
  // 이으면 "Data integrity · Data integrity" 가 된다(20개 분류 전부 동일 증상).
  // 손목록으로 언어를 분기하지 않고 **성질로** 판정한다 — 앞뒤가 같은 말이면 한 번만 쓴다.
  // 이러면 사전이 바뀌어(영문 라벨이 cat.en 과 달라져) 병기가 유의미해지는 날에도 자동으로
  // 다시 병기된다.
  function selectOptionLabel(key2, v) {
    if (key2 === "category_code") {
      var cat = CATEGORY_LABELS[v];
      if (!cat) return v;
      return cat.ko === cat.en ? cat.ko : cat.ko + " · " + cat.en;
    }
    if (key2 === "evidence_level") return EVIDENCE_LABEL[v] || v;
    if (key2 === "review_status") return STATUS_LABEL[v] || v;
    return v;
  }

  // [M14 §6] 카테고리 옵션 정렬 — collectFacetValues() 의 알파벳순(snake_case code 기준)은
  // 한국어 사용자에게 무작위 순서로 보인다. 대신 CATEGORY_LABELS 선언 순서(=grm_findings.
  // FINDING_TAXONOMY 계약 순서, 대략 "데이터 무결성→ 시설/설비→..." 식의 의미 있는 그룹핑)를
  // 따른다 — 실제 데이터에 존재하는(available) 코드만, 그 선언 순서대로 필터링한다.
  function categoryCodesInTaxonomyOrder(available) {
    var avail = {};
    available.forEach(function (v) { avail[v] = true; });
    return Object.keys(CATEGORY_LABELS).filter(function (code) { return avail[code]; });
  }

  // [M15] 소스/증거등급/검토상태/카테고리/발행월 <select> 5개의 DOM 골격(옵션)을 만든다.
  // change 배선은 wire()에서(전 필드 동일 경로 — SELECT_FACETS 단일).
  // ★멱등(재호출 가능)이어야 한다: 파셋 축은 자기 축을 제외한 나머지 필터 기준이라, 다른
  // 필터를 풀면 이전 응답에 없던 값이 새로 드러날 수 있다 — render() 마다 다시 불러 옵션을
  // 누적시킨다. 이미 존재하는 값은 건너뛰므로 중복 <option> 이 생기지 않고, 사라진 값의
  // 옵션은 지우지 않는다(refreshFacetUI 가 건수 0 + disabled 로 표시 — 선택지가 눈앞에서
  // 사라져 사용자가 방금 본 항목을 다시 찾지 못하는 것보다 낫다).
  // [P1.5-2 2026-08-27] 발행월 옵션의 연도 optgroup. 2016년까지 월 단위로 100개가
  // 넘게 한 줄로 나열돼 "고르기 어렵다"는 피드백을 받았다 — 값·URL(?month=)·서버 계약은
  // 그대로 두고 표시만 연도로 묶는다(select.options 는 optgroup 을 투과하는 평탄 목록이라
  // refreshFacetUI/syncControlsFromState 는 무수정으로 동작한다).
  // 그룹은 최신 연도 우선, 그룹 안 월도 최신 우선 — collectFacetValues 의 월 역순 정렬과
  // 같은 방향이다. 뒤늦게 나타나는 월(파셋은 필터에 따라 변한다)도 제 연도 그룹의 제
  // 자리에 끼워 넣는다(그룹 끝에 붙이면 한 그룹 안에서 순서가 섞여 보인다).
  function monthYearGroup(sel, year) {
    var label = _t("{year}년", { year: year });
    var groups = sel.getElementsByTagName("optgroup");
    for (var i = 0; i < groups.length; i += 1) {
      if (groups[i].label === label) return groups[i];
      if (groups[i].label < label) {           // 연도 내림차순 유지 지점
        var g = document.createElement("optgroup");
        g.label = label;
        sel.insertBefore(g, groups[i]);
        return g;
      }
    }
    var tail = document.createElement("optgroup");
    tail.label = label;
    sel.appendChild(tail);
    return tail;
  }

  function insertMonthOption(sel, opt) {
    var group = monthYearGroup(sel, opt.value.slice(0, 4));
    var kids = group.children;
    for (var i = 0; i < kids.length; i += 1) {
      if (kids[i].value < opt.value) {          // 월 내림차순 유지 지점
        group.insertBefore(opt, kids[i]);
        return;
      }
    }
    group.appendChild(opt);
  }

  function buildFacetSkeleton() {
    SELECT_FACETS.forEach(function (def) {
      var selId = def[0], key2 = def[1];
      var sel = document.getElementById(selId);
      if (!sel) return;
      var existing = {};
      Array.prototype.forEach.call(sel.options, function (opt) { existing[opt.value] = true; });
      var values = collectFacetValues(key2);
      if (key2 === "category_code") values = categoryCodesInTaxonomyOrder(values);
      values.forEach(function (v) {
        if (existing[v]) return; // 재호출 시 이미 만든 옵션은 다시 만들지 않는다
        var opt = document.createElement("option");
        opt.value = v;
        opt.dataset.label = selectOptionLabel(key2, v);
        opt.textContent = opt.dataset.label; // 초기 라벨(건수는 첫 render()가 바로 병기)
        if (key2 === "month") { insertMonthOption(sel, opt); return; }
        sel.appendChild(opt);
      });
    });
  }

  // [M15] 셀렉트 옵션 라벨(건수 병기)을 매 render() 마다 갱신한다 — DOM 엘리먼트는
  // buildFacetSkeleton() 이 만든 것을 재사용(재생성 없음).
  // ★건수는 **항상** 표시한다. 종전엔 필터가 걸리면 건수를 숨겼는데, 그건 숫자가 로드분
  // 기준 부분집합이라 **틀렸기 때문**이지 숨기는 게 옳아서가 아니었다. 서버 파셋은 검색어
  // + 자기 축을 뺀 나머지 필터를 적용한 exact 값이라 숨길 이유가 사라졌다.
  function refreshFacetUI() {
    SELECT_FACETS.forEach(function (def) {
      var selId = def[0], key2 = def[1];
      var sel = document.getElementById(selId);
      if (!sel) return;
      var counts = facetCounts(key2);
      Array.prototype.forEach.call(sel.options, function (opt) {
        if (!opt.value) return; // "전체" 옵션은 건수 병기 대상 아님
        var count = counts[opt.value] || 0;
        opt.textContent = opt.dataset.label + " (" + count + ")";
        opt.disabled = count === 0 && sel.value !== opt.value;
      });
    });
  }

  // [056] 국가 셀렉트 — SELECT_FACETS 의 5개와 달리 LAST.dash.by_country(현재 결과
  // 집합, 자기 축 포함)에서 옵션을 채운다(임무서 지정 — 별도 facets.by_country 는 없다).
  // country_key='' (미확인) 행은 <option value="UNKNOWN">(COUNTRY_UNKNOWN_VALUE) 로
  // 대응한다 — value="" 는 이미 "전체"(필터 없음) 옵션이 쓰고 있어 재사용할 수 없다
  // (056 findings_search 의 p_country 의미론과 동일: ''=필터 없음, 'UNKNOWN'=country_key='').
  // buildFacetSkeleton() 과 동일하게 멱등(누적, 삭제 없음) — 국가 필터 자체가 선택되면
  // dash 축이 그 나라 하나로 좁아지는데(filtered 기반이라 자기 축도 포함), 기존 <option>
  // 을 지우지 않고 refreshCountrySelectUI() 가 count=0 인 것만 disabled 처리하므로 이미
  // 봤던 다른 나라로 되돌아가는 경로는 남는다("전체" 클릭 없이 못 바꾸는 것보다 낫다).
  function buildCountrySelect() {
    var sel = document.getElementById("fnd-f-country");
    if (!sel) return;
    var existing = {};
    Array.prototype.forEach.call(sel.options, function (opt) { existing[opt.value] = true; });
    var axis = dashAxis("by_country"); // [{v, docs, findings}], v='' 는 미확인, 서버가 docs desc 로 정렬
    axis.forEach(function (e) {
      var value = e.v ? e.v : COUNTRY_UNKNOWN_VALUE;
      if (existing[value]) return; // 재호출 시 이미 만든 옵션은 다시 만들지 않는다
      var opt = document.createElement("option");
      opt.value = value;
      opt.dataset.label = countryLabelKo(value);
      opt.textContent = opt.dataset.label; // 초기 라벨(건수는 첫 render()가 바로 병기)
      sel.appendChild(opt);
    });
  }

  // refreshFacetUI() 와 동형 — 건수는 항상 표시(문서 수, dash.by_country[].docs 축 —
  // 054 이후 문서 축 우선 원칙과 동형).
  function refreshCountrySelectUI() {
    var sel = document.getElementById("fnd-f-country");
    if (!sel) return;
    var axis = dashAxis("by_country");
    var counts = {};
    axis.forEach(function (e) {
      counts[e.v ? e.v : COUNTRY_UNKNOWN_VALUE] = e.docs || 0;
    });
    Array.prototype.forEach.call(sel.options, function (opt) {
      if (!opt.value) return; // "전체" 옵션은 건수 병기 대상 아님
      var count = counts[opt.value] || 0;
      opt.textContent = opt.dataset.label + " (" + count + ")";
      opt.disabled = count === 0 && sel.value !== opt.value;
    });
  }

  // ── [FIND-1 M7] 대시보드 클릭 연동 — 기존 state/select 재사용, 별도 상태 저장소 없음.
  // 클릭 시 대응하는 select.value 도 동기화해 드롭다운·행 클릭 상태가 항상 일치하게 한다.
  function toggleCategoryFilter(code) {
    exitDeepLinkMode(); // [PR-0 딥링크] 필터 조작 → 딥링크 모드 종료(§4)
    exitSimilarMode(); // [FIND-1 S1] 필터 조작 → 유사검색 모드 종료(§6)
    var sel = document.getElementById("fnd-f-category");
    state.category_code = state.category_code === code ? "" : code;
    if (sel) sel.value = state.category_code;
    currentPage = 1; // [페이지네이션] 필터 변경 → 1페이지로 리셋
    pendingScrollAfterNav = true; // 현황은 결과 아래에 있다 — 누르면 바뀐 목록으로 올린다
    goToPage(1);
  }

  function toggleMonthFilter(month) {
    exitDeepLinkMode(); // [PR-0 딥링크] 필터 조작 → 딥링크 모드 종료(§4)
    exitSimilarMode(); // [FIND-1 S1] 필터 조작 → 유사검색 모드 종료(§6)
    var sel = document.getElementById("fnd-f-month");
    state.month = state.month === month ? "" : month;
    if (sel) sel.value = state.month;
    currentPage = 1; // [페이지네이션] 필터 변경 → 1페이지로 리셋
    pendingScrollAfterNav = true; // 현황은 결과 아래에 있다 — 누르면 바뀐 목록으로 올린다
    goToPage(1);
  }

  function toggleFirmFilter(name) {
    exitDeepLinkMode(); // [PR-0 딥링크] 검색 조작 → 딥링크 모드 종료(§4)
    exitSimilarMode(); // [FIND-1 S1] 검색 조작 → 유사검색 모드 종료(§6)
    state.q = state.q === name ? "" : name;
    if (qInput) qInput.value = state.q;
    currentPage = 1; // [페이지네이션] 검색어 변경 → 1페이지로 리셋
    pendingScrollAfterNav = true; // 현황은 결과 아래에 있다 — 누르면 바뀐 목록으로 올린다
    goToPage(1);
  }

  function makeClickableRow(node, ariaLabel, onActivate) {
    // role=button+tabindex+Enter/Space — 클릭 가능한 div 행의 공용 접근성 배선(M7).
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

  // [M14 §4] 스탯 줄 → 스탯 블록(큰 숫자+라벨 가로 나열): [N FDA][N MFDS]…[N 검토 필요].
  // 숫자는 textContent 로만 채운다(XSS 계약). 검토 필요 블록은 needsReview 0 이면 생략.
  function buildStatBlock(num, label, warn) {
    var block = el("div", "fnd-dash-stat");
    block.appendChild(el("span", "fnd-dash-stat-num" + (warn ? " warn" : ""), num));
    block.appendChild(el("span", "fnd-dash-stat-lbl", label));
    return block;
  }

  function renderDashStats(stats) {
    dashStatsEl.innerHTML = "";
    // [문서 축 054] 문서를 맨 앞에 세운다 — 바로 뒤의 기관 스탯이 문서 기준이라 그 기준선
    // 역할을 한다. 옛 순서는 [전체][문서][FDA]… 였는데 "전체"가 무엇의 전체인지 말하지
    // 않아 축 혼동의 출발점이었다(기관 숫자는 지적사항, 바로 옆 전체도 지적사항, 그 사이에
    // 낀 문서만 다른 단위). 라벨을 "지적사항"으로 못박아 단위를 화면에 드러낸다.
    // 옵셔널 스탯 관례 유지 — 값이 없으면 블록 자체를 생략한다(레이아웃 깨짐 없음).
    // [총계 하나로 2026-11-12] 문서·지적사항 총계 블록은 그리지 않는다 — 검색창 아래
    // .fnd-total 한 줄과 같은 화면에 숫자가 둘이 되어(스냅샷 vs 현재 결과) 의심을 샀다.
    stats.agencies.forEach(function (a) {
      var block = buildStatBlock(String(a.count), a.agency, false);
      // 툴팁에 두 축을 병기한다 — "FDA 가 왜 이렇게 큰가"의 답이 문서당 지적 건수(483
      // 6.01 vs MFDS 회수 1.00)라는 걸 화면에서 확인할 수 있어야 한다. 054 미적용
      // RPC 면 문서 축이 없으므로 종전대로 지적사항 수를 그리되, 툴팁이 그 사실을
      // 밝힌다(조용히 축이 뒤바뀌는 것만은 막는다 — title 관례는 XSS 무관).
      if (a.unit === "documents") {
        block.title = _t("{agency} — 문서 {docs}건 · 지적사항 {findings}건", { agency: a.agency, docs: a.docs, findings: a.findings });
      } else {
        block.title = _t("{agency} — 지적사항 {findings}건", { agency: a.agency, findings: a.findings });
      }
      dashStatsEl.appendChild(block);
    });
    if (stats.needsReview > 0) {
      dashStatsEl.appendChild(buildStatBlock(String(stats.needsReview), _t("검토 필요"), true));
    }
  }

  function renderDashCategories(stats) {
    dashCatEl.innerHTML = "";
    // [그리드 균형 M2a] 상위 8개만 개별 바로, 나머지는 "그 외 N건" 한 줄로 합산한다(기존
    // 6개 → 8개 — 겹침의 실제 원인은 항목 수가 아니라 라벨 CSS 였지만(buildCatRow 의
    // .fnd-dash-cat-label 참조), 그래도 목록이 과도하게 길어지지 않도록 8개로 상향).
    //
    // ★[스케일 기준 M2c] 그릴 행을 **먼저 다 모으고**, maxCount 를 그 배열에서 뽑는다.
    // 옛 코드는 상위 8개에서만 max 를 구한 뒤 합산행("그 외")까지 같은 축으로 그렸다 —
    // 꼬리의 합은 머리의 최댓값을 얼마든지 넘을 수 있으므로 비율이 1을 초과한다(실측:
    // 그 외 6,226 > 최대 4,347 → scaleX(1.43) → 막대가 건수 글자를 68px 침범).
    // "스케일은 실제로 그리는 행들에서만 나온다"를 구조로 못박아, 앞으로 합산행을 더
    // 붙이거나 상위 N 을 바꿔도 같은 결함이 되살아날 수 없게 한다.
    // [미분류 막대 2026-11-12] 캐치올('기타 품질시스템')은 막대 순위에서도 뺀다 — 분류된 것만
    // 길이를 견주고, 캐치올은 맨 아래 막대 없는 한 줄로 둔다(건수·비중은 그대로). 가장 긴
    // 막대가 '분류 안 됨'이면 화면이 약점을 머리기사로 만든다(UI/UX 점검 11-11).
    var catchAll = stats.categories.filter(function (c) { return c.code === "other_quality_system"; });
    var classified = stats.categories.filter(function (c) { return c.code !== "other_quality_system"; });
    var rows = classified.slice(0, 8).map(function (c) {
      return { label: c.ko, count: c.count, code: c.code };
    });
    var restCount = classified.slice(8).reduce(function (s, c) { return s + c.count; }, 0);
    if (restCount > 0) rows.push({ label: _t("그 외"), count: restCount, code: null });
    if (!rows.length && !catchAll.length) {
      dashCatEl.appendChild(el("p", "fnd-dash-empty", _t("표시할 데이터가 없습니다.")));
      return;
    }
    var maxCount = rows.reduce(function (m, r) { return Math.max(m, r.count); }, 0) || 1;
    rows.forEach(function (r) {
      dashCatEl.appendChild(buildCatRow(r.label, r.count, maxCount, r.code, false));
    });
    catchAll.forEach(function (c) {
      dashCatEl.appendChild(buildCatRow(c.ko, c.count, maxCount, c.code, true));
    });
  }

  // [M14 §4] 회색 트랙 제거 — 바 자체가 flex 셀(flex:1 1 auto)을 채우고, 비율은
  // transform:scaleX() 로 표현한다(레이아웃 폭은 항상 셀 전체 — width 축소가 아니다).
  function buildCatRow(label, count, maxCount, code, rest) {
    var row = document.createElement("div");
    row.className = "fnd-dash-cat-row";
    if (code) {
      if (state.category_code === code) row.classList.add("on");
      makeClickableRow(
        row,
        _t("{label} 카테고리로 필터: {count}건", { label: label, count: count }),
        function () { toggleCategoryFilter(code); }
      );
    }
    // [라벨·바 트랙 분리 M2a] 라벨은 CSS 로 110px+ellipsis 잘림 — title 로 전체 텍스트를
    // 계속 확인할 수 있게 한다(잘리지 않는 라벨도 무해하게 동일 텍스트를 반복할 뿐이다).
    var labelEl = el("span", "fnd-dash-cat-label", label);
    labelEl.title = label;
    row.appendChild(labelEl);
    // [막대 침범 방지 M2c] 막대는 overflow:hidden 트랙 안에 넣는다(CSS .fnd-dash-cat-track).
    // 비율은 [0.02, 1] 로 클램프 — 하한은 0에 가까운 항목도 보이게, ★상한은 호출부가 잘못된
    // maxCount 를 넘겨도 막대가 트랙을 넘지 못하게. 트랙(렌더층)+클램프(산술층)+호출부에서
    // 그릴 행으로부터 maxCount 를 뽑는 것(renderDashCategories)이 3중 방어다.
    var track = el("div", "fnd-dash-cat-track");
    if (!rest) {
      var bar = el("div", "fnd-dash-cat-bar");
      var ratio = maxCount > 0 ? count / maxCount : 0;
      bar.style.transform = "scaleX(" + Math.min(1, Math.max(0.02, ratio)) + ")";
      track.appendChild(bar);
    }
    row.appendChild(track);
    row.appendChild(el("span", "fnd-dash-cat-count", String(count)));
    return row;
  }

  function renderDashMonths(stats) {
    dashMonthEl.innerHTML = "";
    var months = stats.months;
    if (!months.length) {
      dashMonthEl.appendChild(el("p", "fnd-dash-empty", _t("표시할 데이터가 없습니다.")));
      return;
    }
    var maxCount = months.reduce(function (m, x) { return Math.max(m, x.count); }, 0) || 1;
    var years = {};
    months.forEach(function (x) { years[x.month.slice(0, 4)] = true; });
    var multiYear = Object.keys(years).length > 1;
    // [문서 축 054] 월 추이는 '유입량' 지표라 문서가 자연 단위다 — 지적사항으로 세면
    // 483 대량 백필이 몰린 달이 다른 달을 전부 눌러버린다. 단위를 라벨에 적는다.
    var monthUnit = stats.monthsUnit === "documents" ? _t("문서 ") : _t("지적 ");
    var wrap = el("div", "fnd-dash-month-bars");
    months.forEach(function (x) {
      var col = document.createElement("div");
      col.className = "fnd-dash-month-col";
      if (state.month === x.month) col.classList.add("on");
      var monthLabelText = _t("{month} {unit}{count}건", { month: x.month, unit: monthUnit, count: x.count });
      makeClickableRow(col, monthLabelText, function () {
        toggleMonthFilter(x.month);
      });
      col.title = monthLabelText;
      var barwrap = el("div", "fnd-dash-month-barwrap");
      var bar = el("div", "fnd-dash-month-bar");
      bar.style.height = Math.max(6, Math.round((x.count / maxCount) * 100)) + "%";
      barwrap.appendChild(bar);
      col.appendChild(barwrap);
      var mm = x.month.slice(5, 7);
      var lblText = multiYear ? x.month.slice(2, 4) + "." + mm : mm;
      col.appendChild(el("span", "fnd-dash-month-lbl", lblText));
      wrap.appendChild(col);
    });
    dashMonthEl.appendChild(wrap);
  }

  function renderDashFirms(stats) {
    dashFirmEl.innerHTML = "";
    if (!stats.firms.length) {
      dashFirmEl.appendChild(el("p", "fnd-dash-empty", _t("표시할 데이터가 없습니다.")));
      return;
    }
    stats.firms.forEach(function (f) {
      var row = document.createElement("div");
      row.className = "fnd-dash-firm-row";
      if (state.q === f.name) row.classList.add("on");
      // [firm_name 엔티티 디코드 M5] 클릭/필터는 raw f.name(DB 원본값) 그대로 써야 서버
      // 검색어(state.q → p_q) 매칭이 어긋나지 않는다 — 디코드는 표시(라벨·툴팁)에만.
      var firmDisplay = decodeFirmDisplay(f.name);
      makeClickableRow(row, _t("{firm} 검색: {count}건", { firm: firmDisplay, count: f.count }), function () {
        toggleFirmFilter(f.name);
      });
      row.appendChild(el("span", "fnd-dash-firm-name", firmDisplay));
      row.appendChild(el("span", "fnd-dash-firm-count", String(f.count)));
      dashFirmEl.appendChild(row);
    });
  }

  // LAST.dash 의 축 배열([{v,c}]) → 서버 순서 그대로 반환(건수 desc, 값 asc — 027 계약).
  // 재정렬하지 않는다: 서버가 이미 결정론 순서로 보낸다.
  function dashAxis(name) {
    if (!LAST || !LAST.dash) return [];
    var axis = LAST.dash[name];
    return Array.isArray(axis) ? axis : [];
  }

  // [문서 축 054] 기관 스탯 — **문서 수가 정본**이다. 문서당 지적 건수가 소스마다 구조적으로
  // 다르기 때문이다(FDA 483 6.01 · 경고서한 2.53 · MFDS 회수/행정처분 1.00). 지적사항으로
  // 기관을 비교하면 **추출 입도가 편중처럼 보인다** — 같은 코퍼스가 지적사항 축에서
  // FDA:MFDS = 87:13, 문서 축에서 69:31 이다.
  //
  // 두 축을 모두 담아 돌려준다: count 는 그릴 값(문서), findings/docs 는 툴팁 병기용.
  // 054 미적용 RPC(by_agency_docs 부재)면 지적사항 축으로 degrade 하고 unit 으로 그 사실을
  // 명시한다 — 화면이 조용히 다른 단위를 같은 자리에 그리는 것만은 막는다.
  function buildAgencyStats() {
    var docsAxis = dashAxis("by_agency_docs");
    var fndAxis = dashAxis("by_agency");
    var fndBy = {};
    fndAxis.forEach(function (e) { fndBy[e.v] = e.c; });
    if (!docsAxis.length) {
      return fndAxis.map(function (e) {
        return { agency: e.v, count: e.c, unit: "findings", findings: e.c, docs: null };
      });
    }
    return docsAxis.map(function (e) {
      return {
        agency: e.v, count: e.c, unit: "documents",
        findings: fndBy[e.v] || 0, docs: e.c,
      };
    });
  }

  // 검토 필요 건수 — LAST.dash 에는 review_status 축이 없다(027). facets.by_review_status
  // 로 유도하되, 파셋은 **자기 축을 뺀** 모집단이라 검토상태 필터가 걸리면 현재 결과보다
  // 넓은 집합을 센다. 그 경우엔 필터 자체가 답을 확정한다:
  //   · review_status=needs_review 로 좁혔다 → 결과 전량이 needs_review = totals.findings
  //   · 다른 상태로 좁혔다                   → 결과에 needs_review 는 0건
  // 필터가 없을 때만 파셋 값을 쓴다(자기 축 제외가 no-op 이라 모집단이 결과와 정확히 일치).
  // 세 경로 모두 exact 다 — 추정치가 섞이지 않는다.
  function dashNeedsReview() {
    if (state.review_status) {
      return state.review_status === "needs_review" ? LAST.totals.findings : 0;
    }
    return facetCounts("review_status").needs_review || 0;
  }

  // 대시보드 = **현재 결과 집합의 분포**(필터 전량 적용, LAST.dash). 드롭다운 파셋
  // (LAST.facets, 자기 축 제외)과 모집단이 달라 서로 바꿔 쓸 수 없다 — 027 이 두 블록을
  // 따로 내려주는 이유다.
  function renderDash() {
    if (!hasDash) return;
    if (!LAST.totals.findings) {
      dashEl.hidden = true;
      return;
    }
    // [FIND-1 M9a] 미번역 건수는 집계하지 않는다 — 공개 게이트(006/010)가 국문 해석이 없는
    // 행을 RLS 단계에서 이미 차단하므로 클라이언트가 세면 항상 0에 수렴해 오해만 만든다.
    var stats = {
      total: LAST.totals.findings,
      documents: LAST.totals.documents,
      agencies: buildAgencyStats(),
      needsReview: dashNeedsReview(),
      categories: dashAxis("by_category").map(function (e) {
        var cat = CATEGORY_LABELS[e.v];
        return { code: e.v, ko: cat ? cat.ko : e.v, count: e.c };
      }),
      months: [],
      firms: dashAxis("top_firms").slice(0, 5).map(function (f) {
        return { name: f.firm_name, count: f.c };
      }),
    };
    // 월 추이는 최근 12개월만 — 서버는 오름차순 전량을 주므로 뒤에서 자른다(027 계약).
    // [문서 축 054] by_month_docs 가 정본, 없으면 지적사항 축으로 degrade(기관 스탯과 동형).
    var monthsDocs = dashAxis("by_month_docs");
    var months = monthsDocs.length ? monthsDocs : dashAxis("by_month");
    stats.monthsUnit = monthsDocs.length ? "documents" : "findings";
    if (months.length > 12) months = months.slice(months.length - 12);
    stats.months = months.map(function (e) { return { month: e.v, count: e.c }; });
    renderDashStats(stats);
    renderDashCategories(stats);
    renderDashMonths(stats);
    renderDashFirms(stats);
    dashEl.hidden = false;
  }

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

  // [목록 실사일 2026-11-12] 문서 → 실사일(공개일과 다를 때만). 목록 정렬은 공개일 그대로이고,
  // 줄에 실사일을 같이 적어 옛 실사가 이번 주 일로 읽히지 않게 한다. 맵이 늦게 오면 이미
  // 그린 줄의 빈 자리(.fnd-doc-insp[data-doc-id])를 그때 채운다. 실패하면 아무것도 안 적는다.
  // [2026-12-28] 두 날짜가 다른 문서는 둘 다 이름을 붙인다("2026-11-13 공개" · "2013-01-25 실사") — 이름 없는
  // 공개일이 앞에 서면 13년 전 실사가 최근 지적으로 읽힌다.
  var _INSP_DATES = null;
  function _showInspDate(spot, d) {
    spot.textContent = _t("{date} 실사", { date: d });
    spot.hidden = false;
    var pub = spot.previousSibling;
    if (pub && pub.className === "fnd-doc-date") pub.textContent = _t("{date} 공개", { date: pub.textContent });
  }
  // 문서 번호를 모르는 줄(유사 지적) — 공개일과 실사일이 늘 다른 FDA 문서만 날짜에 이름을 붙인다.
  function _pubDateText(row) {
    var d = row.published_date || "";
    return d && /^FDA (483|Warning Letter)$/.test(String(row.source || "")) ? _t("{date} 공개", { date: d }) : d;
  }
  function _fillInspDates() {
    if (!_INSP_DATES) return;
    var spots = document.querySelectorAll(".fnd-doc-insp[data-doc-id]");
    for (var i = 0; i < spots.length; i++) {
      var d = _INSP_DATES[spots[i].getAttribute("data-doc-id")];
      if (d && !spots[i].textContent) _showInspDate(spots[i], d);
    }
  }
  function _fetchInspDates(assetRoot) {
    fetch(assetRoot + "assets/doc-inspection-dates.json")
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (data) {
        var m = data && data.schema === "grm-doc-inspection-dates/v1" && data.inspection_date_by_document_id;
        if (!m || typeof m !== "object") return;
        var safe = {};
        Object.keys(m).forEach(function (k) {
          if (typeof m[k] === "string" && /^\d{4}-\d{2}-\d{2}$/.test(m[k])) safe[k] = m[k];
        });
        _INSP_DATES = safe;
        _fillInspDates();
      })
      .catch(function () { /* 실사일 없이 목록만 */ });
  }

  function safeUrl(u) {
    var s = (u || "").trim().toLowerCase();
    return s.indexOf("http://") === 0 || s.indexOf("https://") === 0;
  }

  // [firm_name 엔티티 디코드 M5] DB firm_name 에 &amp;/&#039; 가 이미 이스케이프된 채로
  // 저장된 행이 있어("H &amp; P Industries") 표시 직전 이 2종 엔티티만 순수 문자열
  // replace 로 되돌린다 — textContent/setAttribute 대입 전용이라 innerHTML 이 아니므로
  // XSS 계약과 무관하다(트렌드/업체 프로파일/워치리스트 등 다른 정적 자산에도 동일
  // 헬퍼가 각각 복제돼 있다 — 별도 파일이라 import 불가, 계약만 복제하는 기존 관례와 동형).
  function decodeFirmDisplay(s) {
    return String(s || "").replace(/&amp;/g, "&").replace(/&#039;/g, "'");
  }

  function el(tag, className, text) {
    var e = document.createElement(tag);
    if (className) e.className = className;
    if (text !== undefined && text !== null && text !== "") e.textContent = text;
    return e;
  }

  // [M10b P1] 매칭어 하이라이트 — text node 분할 + createElement("mark") 조립만 사용
  // (innerHTML/정규식 치환 문자열 삽입 금지, 파일 상단 XSS 계약 참조). query 는 이미
  // trim+lowercase 된 상태로 전달받는다. indexOf 루프로 전 구간을 순회한다.
  // [12-03] 강조 대상 = 검색어 + 같은 뜻으로 함께 찾은 표기(HL_EXTRA). 영숫자 4자 이하 약어(OOS·CAPA)는
  // 낱말 경계에서만(bOOSt 의 oos 를 칠하지 않는다 — 서버 175 와 같은 규칙). 가장 앞·가장 긴 일치를 고른다.
  function _hlFind(hay, query, from) {
    var bestAt = -1, bestLen = 0;
    var terms = (HL_EXTRA && HL_EXTRA.length) ? [query].concat(HL_EXTRA) : [query];
    for (var t = 0; t < terms.length; t++) {
      var term = terms[t];
      if (!term) continue;
      var short = /^[a-z0-9]{1,4}$/.test(term);
      var k = hay.indexOf(term, from);
      while (short && k !== -1 &&
             (/[a-z0-9]/.test(hay.charAt(k - 1) || " ") ||
              /[a-z0-9]/.test((hay.charAt(k + term.length) === "s" ? hay.charAt(k + term.length + 1) : hay.charAt(k + term.length)) || " "))) {
        k = hay.indexOf(term, k + 1);
      }
      if (k !== -1 && (bestAt === -1 || k < bestAt || (k === bestAt && term.length > bestLen))) {
        bestAt = k; bestLen = term.length;
      }
    }
    return [bestAt, bestLen];
  }
  function appendHighlighted(parent, text, query) {
    if (!query) {
      parent.appendChild(document.createTextNode(text));
      return;
    }
    var hay = text.toLowerCase();
    var i = 0;
    var hit = _hlFind(hay, query, i);
    if (hit[0] === -1) {
      parent.appendChild(document.createTextNode(text));
      return;
    }
    while (hit[0] !== -1) {
      var idx = hit[0];
      if (idx > i) parent.appendChild(document.createTextNode(text.slice(i, idx)));
      var mark = document.createElement("mark");
      mark.className = "fnd-hl";
      mark.textContent = text.slice(idx, idx + hit[1]);
      parent.appendChild(mark);
      i = idx + hit[1];
      hit = _hlFind(hay, query, i);
    }
    if (i < text.length) parent.appendChild(document.createTextNode(text.slice(i)));
  }

  // el() 의 하이라이트 버전 — query 가 없으면 el() 과 동일한 순수 textContent 경로.
  function elHL(tag, className, text, query) {
    var e = document.createElement(tag);
    if (className) e.className = className;
    if (text !== undefined && text !== null && text !== "") {
      if (query) appendHighlighted(e, text, query);
      else e.textContent = text;
    }
    return e;
  }

  var EVIDENCE_LABEL = { A: "Evidence A", B: "Evidence B", C: "Evidence C" };
  var STATUS_LABEL = { needs_review: _t("검토 필요"), accepted: _t("자동 점검 통과"), rejected: _t("반려") };
  // [M13a] 배지 의미 툴팁 — 증거등급/검토상태가 "무엇을 뜻하는지" title 로 즉답한다
  // (setAttribute("title", ...) 뿐이라 XSS 무관). accepted 는 사람이 검토를 마쳤다는
  // 뜻이 아니라 결정론 규칙 기반 자동 승인이므로, 그렇게 오해될 문구는 쓰지 않는다.
  var EVIDENCE_TITLE = {
    A: _t("Evidence A — 1차 공식문서에서 직접 추출(신뢰도 높음)"),
    B: _t("Evidence B — 공식 자료 기반(원문 대조 권장)"),
    C: _t("Evidence C — 공식 원문 없음(참고용)"),
  };
  var STATUS_TITLE = {
    needs_review: _t("AI 추출 후 사람 검수 전 — 원문 대조 필수"),
    accepted: _t("자동 점검을 통과한 항목"),
  };

  // [M10b P1] 본문(국문 우선, 없으면 원문). 접힘 상태에서도 항상 보이므로 card 에 직접
  // 붙인다(부가 섹션과 분리) — 반환한 엘리먼트로 render() 가 오버플로 판정을 한다.
  // ★[검색어 발췌] 접힘 상태의 본문은 3줄로 잘린다(.fnd-text 의 line-clamp). 그 3줄이
  //   **언제나 본문 앞머리**였기 때문에, 용어사전에서 "본문에 이 용어가 있는 지적사례
  //   N건"을 눌러 들어온 방문자가 첫 카드에서 그 용어를 못 찾는 일이 생겼다(실측
  //   2026-09-21: q=CAPA 의 첫 카드는 무균공정 문장만 보이고 CAPA 는 한 글자도 없다).
  //   숫자는 #804 로 본문 기준이 됐는데 **그 근거를 화면이 안 보여주던 것**이다.
  //   그래서 첫 일치가 접힘 창 밖이면 그 앞뒤를 잘라 보여주고, 펼치면 전문으로 되돌린다.
  //   ★발췌는 표시층 전용이다 — 검색·집계·하이라이트 규칙은 건드리지 않는다.
  var SNIPPET_LEAD = 40;      // 일치 앞에 남겨 맥락을 주는 글자 수
  var SNIPPET_MIN_IDX = 90;   // 이보다 앞의 일치는 접힘 3줄 안에 이미 보인다 — 전문 유지
  var SNIPPET_SNAP = 12;      // 낱말 중간 절단 완화용 공백 탐색 폭(한글은 공백이 드물어 제한)

  function snippetFor(text, query) {
    if (!query) return null;
    var idx = _hlFind(text.toLowerCase(), query, 0)[0];   // query 는 호출부에서 trim+소문자(+함께 찾은 표기)
    if (idx < SNIPPET_MIN_IDX) return null;        // -1(무일치) 포함 — 전문 그대로
    var start = idx - SNIPPET_LEAD;
    if (start < 0) start = 0;
    if (start > 0) {
      var sp = text.indexOf(" ", start);
      if (sp !== -1 && sp - start <= SNIPPET_SNAP && sp < idx) start = sp + 1;
    }
    return start > 0 ? "… " + text.slice(start) : null;
  }

  function fillText(p, text, query) {
    while (p.firstChild) p.removeChild(p.firstChild);
    if (query) appendHighlighted(p, text, query);
    else p.appendChild(document.createTextNode(text));
  }

  function appendMainText(card, row, query) {
    var text = _bodyText(row);          // [다국어] 읽는 언어를 먼저(영어판=규제기관 원문)
    if (!text) return null;
    var snippet = snippetFor(text, query);
    var p = elHL("p", "fnd-text", snippet || text, query);
    if (snippet) {
      // 펼치기가 전문으로 되돌릴 수 있게 원본을 붙여 둔다. dataset 이 아니라 JS 속성인
      // 이유는 본문이 길어 DOM 속성으로 싣는 값이 아니기 때문이다.
      p.grmFullText = text;
      p.grmSnippet = snippet;
      p.grmQuery = query;
    }
    card.appendChild(p);
    return p;
  }

  // [원문·국문 병기 M6d, M10b P1, M14 P0] finding_text_ko 가 있을 때만 원문(영문) 접기가
  // 존재한다 — 접힘 상태에서 숨기는 부가 섹션(extra)에 들어간다. [M14] 번역고지("AI 번역 —
  // 원문 대조 권장")는 details 내부(summary 아래·원문 <p> 위)로 이동했다 — 원문을 펼쳐
  // 대조하는 맥락에서만 보이게 해, 기본(접힌) 화면의 AI 경고 문구 노출을 0회로 줄인다.
  function appendOrigAndNote(extra, row, query) {
    // [다국어] 접기에 들어가는 것은 **본문의 반대편**이다 — 한국어판은 영문 원문,
    // 영어판은 국문 번역. 한쪽이 없으면 접기 자체를 만들지 않는다(빈 상자 금지).
    var altText = _altText(row);
    if (!altText) return;
    var details = document.createElement("details");
    details.className = "fnd-orig";
    var summary = document.createElement("summary");
    // ★[2026-09-06] 한국어 화면의 라벨이 원문을 **영문이라고 단정**하고 있었다.
    //   식약처 지적은 원문이 한국어라(공개 지적의 8.4%) "원문 보기 (영문)"을 펼치면
    //   한국어가 나온다 — 라이브에서 동성제약(주) 프로파일이 실제로 그랬다. 토글
    //   자체는 쓸모가 있다(본문은 정리된 국문, 이쪽은 기록 그대로라 내용이 다르다).
    //   없앨 것이 아니라 **재서 말하면 된다** — 목록이 아니라 그 글에 한글이 있는가로.
    summary.textContent = _isEn ? _t("국문 번역 보기")
      : (_HANGUL.test(altText) ? _t("원문 그대로 보기") : _t("원문 그대로 보기 (영문)"));
    details.appendChild(summary);
    // 번역고지는 **번역문을 보여줄 때만** 뜬다 — 영어판의 접기 안이 번역문이고,
    // 한국어판은 본문이 번역문이라 그 자리에서 이미 고지한다(중복 노출 금지).
    if (row.translation_method === "llm_assisted") {
      details.appendChild(el("span", "fnd-tr-note", _t("AI 번역 — 원문 대조 권장")));
    }
    var p = elHL("p", null, altText, query);
    p.lang = _HANGUL.test(altText) ? "ko" : "en";   // 화면 낭독기가 접기 안의 언어를 맞게 읽게
    details.appendChild(p);
    extra.appendChild(details);
  }

  // [M10b P0] 조항(refs) 상태 명시 — 있으면 기존 칩, 없으면 "조항 미확인" 회색 칩
  // (한글이므로 .fnd-ref 를 재사용하지 않고 별도 클래스 .fnd-ref-missing, mono 미적용).
  function appendRefs(extra, row) {
    var refs = ([]).concat(row.cfr_refs || [], row.mfds_refs || []);
    var refsWrap = el("div", "fnd-refs");
    if (refs.length) {
      refs.forEach(function (r) {
        if (r) refsWrap.appendChild(el("span", "fnd-ref", r));
      });
    } else {
      refsWrap.appendChild(el("span", "fnd-ref-missing", _t("조항 미확인")));
    }
    extra.appendChild(refsWrap);
  }

  // [M10b P0] 메타 줄 — 문서번호(ASCII, mono 허용). 문서번호 표시 위치이므로
  // 매칭어 하이라이트 대상(P1)이기도 하다. [11-15] 추출 신뢰도(%)는 내부 지표라 독자 화면에서 뺐다.
  function appendMetaLine(extra, row, query) {
    var docId = row.document_id || "";
    var meta = document.createElement("p");
    meta.className = "fnd-meta";
    meta.appendChild(document.createTextNode(_t("문서번호 ")));
    var docSpan = elHL("span", "fnd-meta-doc", docId, query);
    meta.appendChild(docSpan);
    extra.appendChild(meta);
  }

  // [M10b P1] "자세히 보기"/"접기" 토글. 상태는 카드(article) 단위 로컬(전역 오염 없음) —
  // 클로저가 card/btn 을 캡처하고, 별도 state 저장소를 쓰지 않는다. 기본은 hidden(판정
  // 전) — render() 가 rAF 1회로 오버플로/부가섹션 존재 여부를 확인한 뒤 필요할 때만
  // 노출하고, 불필요하면 DOM 에서 제거한다("버튼을 만들지 않는다").
  function buildMoreToggle(card) {
    var btn = document.createElement("button");
    btn.type = "button";
    btn.className = "fnd-more-btn";
    btn.setAttribute("aria-expanded", "false");
    btn.textContent = _t("자세히 보기");
    btn.hidden = true;
    btn.addEventListener("click", function () {
      var stillCollapsed = card.classList.toggle("fnd-collapsed");
      var expanded = !stillCollapsed;
      btn.setAttribute("aria-expanded", expanded ? "true" : "false");
      btn.textContent = expanded ? _t("접기") : _t("자세히 보기");
      // ★[검색어 발췌] 접힘일 때만 발췌를 쓴다 — 펼치면 반드시 전문이어야 한다.
      //   발췌가 없는 카드(grmFullText 부재)는 아무것도 하지 않는다.
      var p = card.querySelector(".fnd-text");
      if (p && p.grmFullText) {
        fillText(p, expanded ? p.grmFullText : p.grmSnippet, p.grmQuery);
      }
    });
    return btn;
  }

  // ── ["이 지적과 유사한 사례"] findings_similar_to RPC(021_findings_similar_to.sql) 소비 ──
  // A/B 평가 실측(2026-07-15, 021 마이그레이션 주석 참조)으로 임베딩(S2)이 렉시컬(S1)을 못
  // 이겨 S2 웹 공개가 중단됐다 — 이 버튼은 021(finding_id 기준 렉시컬)을 소비하고,
  // 019(임베딩) 의 단건 유사도 RPC 는 호출하지 않는다(inert 유지 — 그 함수명은 이 파일에
  // 등장하지 않아야 한다, 평가 결과 반영 계약). 서버가 공개 게이트·
  // 같은 문서 제외·중복 붕괴·정렬을 전부 처리하므로 클라이언트는 재정렬·재필터를 하지
  // 않는다(§ S1 관례와 동일 — renderSimilarToState() 는 반환 순서 그대로 렌더). RPC 는
  // ★[2026-09-06 수리] 종전에는 실패를 **조용히 0건과 동일하게** 처리했다(RPC 미적용 404
  // 방어가 원래 의도). 그 결과 서버가 500(`57014 statement timeout`)을 돌려주는 동안 화면은
  // "유사 사례를 찾지 못했습니다"라고 단언했고, 같은 문구가 수천 건 있는 지적(21 CFR 211.192
  // 등)에서도 사용자는 **유사 사례가 없다고 믿었다**. 오류와 빈 결과는 서로 다른 사실이므로
  // 화면에서도 구분한다 — 실패는 "지금 불러오지 못했습니다 · 다시 시도"(renderSimilarToError)
  // 로, 빈 결과만 0건 문구로 간다. 404(RPC 미적용)도 오류로 취급한다: 그것도 "없음"이 아니다.
  // 카드 89개 전체에 자동 조회하지 않도록 on-demand(클릭 전 fetch 없음) + **성공** 1회 후
  // 캐시(재클릭은 토글만)로 구현한다.
  var SIMILAR_TO_LIMIT = 5;

  function fetchSimilarTo(findingId, limit) {
    return _fetchT(url.replace(/\/$/, "") + "/rest/v1/rpc/findings_similar_to", {
      method: "POST",
      headers: { apikey: key, Authorization: "Bearer " + key, "Content-Type": "application/json" },
      body: JSON.stringify({ p_finding_id: findingId, p_limit: limit }),
    }).then(function (r) {
      if (!r.ok) throw new Error("findings_similar_to " + r.status);
      return r.json();
    });
  }

  // ── [유사 사례 품질 2026-11-05 · GRM_유사사례_정확도점검] 표시 층 정제 ──────────────────────
  // ★임계값(0.35·0.50)은 **표본 65건(195쌍) 눈 판정 기반**이다 — 더 큰 표본으로 재확정이 필요하다.
  //   483 실측: 점수 ≥0.50 정밀도 98% · 0.35~0.50 85% · 0.35 미만 24%(0.20 미만 0%).
  //   점수 눈금은 출처마다 다르다(경고서한·식약처는 본문이 길어 적합인데도 0.1대) — 그래서 하한과
  //   확실도 문구는 **점수 눈금이 검증된 483·HC 에만** 건다. 다른 출처는 종전대로 보이되 확실도 문구는 없다.
  // RPC 반환·순서는 그대로고(서버 가산 없음, 사전계산 캐시와 어긋날 일 없음), 이 함수는 받은 items 로
  // 새 배열을 만들 뿐 원본을 바꾸지 않는다. renderSimilarToState 는 여전히 재정렬·재필터를 하지 않는다.
  var SIMILAR_GATED_SOURCES = { "FDA 483": true, "Health Canada Inspection": true };
  var SIMILAR_MIN_SCORE = 0.35;      // 미만 = 숨김("유사한 사례를 찾지 못했습니다")
  var SIMILAR_STRONG_SCORE = 0.5;    // 이상 = "같은 요건 문구", 미만 = "비슷한 요건"
  var SIMILAR_COMMON_DOCS = 10;      // dup_documents 가 이 이상이면 사례가 아니라 "자주 나오는 지적"
  var SIMILAR_VARIANT_DICE = 0.8;    // 결과끼리 글자 유사도가 이 이상이면 번역 변형으로 보고 한 칸으로 묶는다

  function similarBigrams(s) {
    var t = String(s || "").replace(/[\s.,;:()\[\]'"“”‘’·\-]+/g, "");
    var m = {}, n = 0;
    for (var i = 0; i < t.length - 1; i++) {
      var g = t.substr(i, 2);
      m[g] = (m[g] || 0) + 1;
      n++;
    }
    return { m: m, n: n };
  }

  // 글자 2-gram Dice 계수(0~1). 둘 중 하나가 너무 짧으면 0(묶지 않는다 — 틀리게 묶느니 안 묶는다).
  function similarDice(a, b) {
    var A = similarBigrams(a), B = similarBigrams(b);
    if (A.n < 4 || B.n < 4) return 0;
    var inter = 0;
    for (var g in A.m) {
      if (Object.prototype.hasOwnProperty.call(A.m, g) && Object.prototype.hasOwnProperty.call(B.m, g)) {
        inter += Math.min(A.m[g], B.m[g]);
      }
    }
    return (2 * inter) / (A.n + B.n);
  }

  function similarFirmKey(name) {
    return String(name || "").replace(/\s+/g, " ").trim().toLowerCase();
  }

  // items: 서버 응답 순서. base: 기준 지적 행(firm_name). 반환: 장식된 새 배열
  //   _level ("strong"|"similar"|"") · _variants(묶인 변형 수) · _repeat(같은 업체) · _common(자주 나오는 지적)
  // 순서: 다른 업체 먼저, 같은 업체 반복은 뒤로(각 묶음 안은 서버 순서 유지).
  function refineSimilarItems(items, base) {
    var baseFirm = similarFirmKey(base && base.firm_name);
    var kept = [];
    (items || []).forEach(function (src) {
      var score = Number(src.score);
      if (SIMILAR_GATED_SOURCES[src.source] && !(score >= SIMILAR_MIN_SCORE)) return; // 하한 미달 숨김
      var it = {};
      for (var k in src) if (Object.prototype.hasOwnProperty.call(src, k)) it[k] = src[k];
      it._repeat = !!baseFirm && similarFirmKey(src.firm_name) === baseFirm;
      it._common = Number(src.dup_documents) >= SIMILAR_COMMON_DOCS;
      it._variants = 0;
      it._level = "";
      if (SIMILAR_GATED_SOURCES[src.source] && !it._common) {
        it._level = score >= SIMILAR_STRONG_SCORE ? "strong" : "similar";
      }
      for (var j = 0; j < kept.length; j++) {
        if (kept[j]._repeat === it._repeat && similarDice(kept[j].text, it.text) >= SIMILAR_VARIANT_DICE) {
          kept[j]._variants += 1; // 표현만 다른 변형 — 먼저 온(점수 높은) 항목에 접는다
          return;
        }
      }
      kept.push(it);
    });
    var others = [], repeats = [];
    kept.forEach(function (it) { (it._repeat ? repeats : others).push(it); });
    return others.concat(repeats);
  }

  function similarPill(text, tint) {
    var p = el("span", null, text);
    p.style.cssText =
      "display:inline-flex;align-items:center;height:20px;font-size:11px;font-weight:600;" +
      "line-height:1;border-radius:var(--rad-s);padding:0 7px;border:1px solid " +
      (tint ? "rgba(194,96,63,.22);background:var(--coral-tint);color:var(--coral-2)"
            : "var(--line);background:transparent;color:var(--muted)");
    return p;
  }

  // 항목 1개 — 업체명·발행일·본문(2줄 클램프)·중복 배지("동일 문구 N개 문서", N=
  // dup_documents, dup_findings>1 인 경우만)·해당 문서 보기(PR-0 딥링크, S1 이 이미 만든
  // similarItemDeepLinkUrl() 재사용 — 신규 URL 스킴 없음). 신뢰도 배지(Evidence 등급)는
  // 공간 제약상 표시하지 않는다(§2 명세). review_status==='needs_review' 는 .fnd-card--review
  // 관례(왼쪽 3px coral 보더)를 grm.css 를 건드리지 않고 인라인 스타일로 재현한다(§7 XSS
  // 계약 — textContent/createElement 만, HTML 문자열 데이터 주입 금지).
  function buildSimilarToItem(item) {
    var row = document.createElement("div");
    row.className = "fnd-simto-item";
    var needsReview = item.review_status === "needs_review";
    row.style.cssText =
      "margin-top:9px;padding:9px 0 0 " + (needsReview ? "9px" : "0") + ";" +
      "border-top:1px solid var(--line)" +
      (needsReview ? ";border-left:3px solid var(--coral)" : "");
    var head = document.createElement("div");
    head.style.cssText = "display:flex;flex-wrap:wrap;align-items:baseline;gap:8px;margin-bottom:4px";
    if (item.firm_name) {
      var firm = el("span", null, decodeFirmDisplay(item.firm_name));
      firm.style.cssText = "font-weight:600;font-size:12.5px;color:var(--ink)";
      head.appendChild(firm);
    }
    if (item.published_date) {
      var date = el("span", null, _pubDateText(item));
      date.style.cssText = "font-family:var(--mono);font-size:11.5px;color:var(--muted)";
      head.appendChild(date);
    }
    if (item._level) {
      head.appendChild(similarPill((item._level === "strong" ? _t("같은 요건 문구") : _t("비슷한 요건")), item._level === "strong"));
    }
    if (item._repeat) head.appendChild(similarPill(_t("같은 업체 반복"), false));
    if (item._common) {
      // 문서 10개 이상에 똑같이 나오는 문구 — 특정 사례가 아니라 흔한 지적이다(사례처럼 보이지 않게 회색).
      head.appendChild(similarPill(_t("자주 나오는 지적 · {n}개 문서", { n: item.dup_documents || 0 }), false));
    } else if (Number(item.dup_findings) > 1) {
      var badge = el("span", null, _t("동일 문구 {n}개 문서", { n: item.dup_documents || 0 }));
      badge.style.cssText =
        "display:inline-flex;align-items:center;height:20px;font-size:11px;font-weight:600;" +
        "line-height:1;border-radius:var(--rad-s);padding:0 7px;border:1px solid rgba(194,96,63,.22);" +
        "background:var(--coral-tint);color:var(--coral-2)";
      head.appendChild(badge);
    }
    if (item._variants > 0) head.appendChild(similarPill(_t("표현만 다른 {n}건", { n: item._variants }), false));
    row.appendChild(head);
    var text = el("p", null, item.text || "");
    text.style.cssText =
      "font-size:12.5px;line-height:1.5;color:var(--body);margin:0 0 6px;" +
      "display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden";
    row.appendChild(text);
    if (item.finding_id) {
      var link = document.createElement("a");
      link.href = similarItemDeepLinkUrl(item.finding_id);
      link.textContent = _t("해당 문서 보기");
      link.style.cssText = "font-size:12px;font-weight:600;color:var(--coral-2);text-decoration:none";
      row.appendChild(link);
    }
    return row;
  }

  // 상태 렌더 — items===null 이면 로딩 문구, 빈 배열이면 **진짜 0건** 문구. 실패는 이 경로로
  // 오지 않는다(renderSimilarToError 가 따로 받는다 — 오류≠빈 결과).
  // items 를 재정렬·재필터하지 않고 서버가 반환한 순서 그대로 forEach 렌더한다.
  function renderSimilarToState(block, items) {
    block.textContent = "";
    if (items === null) {
      var loading = el("p", null, _t("불러오는 중…"));
      loading.style.cssText = "font-size:12.5px;color:var(--muted);margin:0";
      block.appendChild(loading);
      return;
    }
    if (!items.length) {
      var empty = el("p", null, _t("유사한 사례를 찾지 못했습니다"));
      empty.style.cssText = "font-size:12.5px;color:var(--muted);margin:0";
      block.appendChild(empty);
      return;
    }
    items.forEach(function (item) { block.appendChild(buildSimilarToItem(item)); });
  }

  // 오류 상태 — 0건과 **문구도 동작도** 다르다. 사실을 단언하지 않고("찾지 못했습니다" 금지)
  // 불러오기가 실패했음만 말한 뒤 재시도 수단을 준다. onRetry 는 같은 fetch 를 다시 태운다
  // (성공 전까지 캐시 플래그가 서지 않으므로 재시도는 항상 실제 요청이다).
  function renderSimilarToError(block, onRetry) {
    block.textContent = "";
    var msg = el("p", null, _t("유사 사례를 지금 불러오지 못했습니다"));
    msg.style.cssText = "font-size:12.5px;color:var(--muted);margin:0 0 6px";
    block.appendChild(msg);
    var retry = document.createElement("button");
    retry.type = "button";
    retry.className = "fnd-simto-retry";
    retry.textContent = _t("다시 시도");
    retry.style.cssText =
      "font:inherit;font-size:12.5px;font-weight:600;color:var(--coral-2);" +
      "background:transparent;border:0;padding:0;cursor:pointer;text-decoration:underline";
    retry.addEventListener("click", onRetry);
    block.appendChild(retry);
  }

  // 카드 액션 행에 붙는 "유사 사례" 토글 — on-demand(클릭 전 fetch 없음), **성공** 1회 후
  // 캐시(재클릭은 접기/펼치기만, 재요청 금지). finding_id 가 없는 방어적 행(레거시 폴백
  // 등)은 버튼 자체를 만들지 않는다(evidence_url 조건부와 동형 관례 — 카드 깨짐 없음).
  function buildSimilarCasesControl(row) {
    var findingId = row.finding_id;
    if (!findingId) return null;
    var block = document.createElement("div");
    block.className = "fnd-simto";
    block.hidden = true;
    block.style.cssText = "margin-top:12px;padding-top:12px;border-top:1px solid var(--line)";
    var btn = document.createElement("button");
    btn.type = "button";
    btn.className = "fnd-simto-btn";
    btn.setAttribute("aria-expanded", "false");
    btn.textContent = _t("유사 사례");
    btn.style.cssText =
      "font:inherit;font-size:12.5px;font-weight:600;color:var(--coral-2);" +
      "background:transparent;border:0;padding:0;cursor:pointer";
    var fetched = false;  // [on-demand+캐시] **성공** 1회 이후 재클릭은 토글만(재요청 금지)
    var inFlight = false; // 재시도 버튼 연타로 요청이 겹치지 않게 한다

    // [F-08] fetched=true 는 성공(then)에서만 세운다 — 클릭 시점에 미리 세우면 일시 오류 후
    // 재클릭이 새로고침 전까지 영구 봉쇄된다. 실패는 오류 상태로 렌더하고 재시도를 남긴다.
    function load() {
      if (inFlight) return;
      inFlight = true;
      renderSimilarToState(block, null); // 로딩 표시
      fetchSimilarTo(findingId, SIMILAR_TO_LIMIT)
        .then(function (data) {
          inFlight = false;
          fetched = true;
          var items = (data && Array.isArray(data.items)) ? data.items : [];
          renderSimilarToState(block, refineSimilarItems(items, row));
        })
        .catch(function () {
          inFlight = false;
          fetched = false;            // 재시도 허용(멱등 GET성 POST라 재요청은 무해)
          renderSimilarToError(block, load); // ★오류는 0건으로 위장하지 않는다
        });
    }

    btn.addEventListener("click", function () {
      var opening = block.hidden;
      block.hidden = !opening;
      btn.setAttribute("aria-expanded", opening ? "true" : "false");
      if (!opening || fetched) return; // 접는 조작이거나 이미 성공 — 재요청 금지
      load();
    });
    return { btn: btn, block: block };
  }

  // 판독 잔해 표지 — 대체 문자·깨진 기호(¢ ¤ ¦ ¨), "(판독 누락)" 표기, 그리고 상표·저작권 기호가
  // 낱말에 엉겨 붙은 꼴("GMP-™@", "®4")만. 상표 기호 자체는 정상 제품명("Colic Calm® Plus")에 흔해 잡지 않는다 — 공개 지적 실측: 단독 기호로 잡으면 193건 중 165건이 오탐, 이 규칙은 12건 전부 실제 잔해(11-12).
  var OCR_NOISE_RE = /[\u00a2\u00a4\u00a6\u00a8\ufffd]|\((?:\ud310\ub3c5 \ub204\ub77d|illegible)\)|[\u2122\u00ae\u00a9][@\d~]|-[\u2122\u00ae\u00a9]/i;
  function hasOcrNoise(text) { return OCR_NOISE_RE.test(String(text || "")); }

  function buildCard(row, query, inDoc) {
    var card = el("article", "fnd-card");
    // [PR-0 딥링크] 안정 DOM id — 일반 모드 포함 항상 부여한다(무해). 딥링크 자동 도달
    // (revealAndFocusTarget)이 document.getElementById("f-"+finding_id) 로 대상을 찾는다.
    if (row.finding_id) card.id = "f-" + row.finding_id;
    if (row.review_status === "needs_review") card.classList.add("fnd-card--review");
    card.classList.add("fnd-collapsed"); // 기본 접힘(카드 단위 로컬 상태, 재렌더시 초기화 허용)

    // [UI 2단 2026-11-12 지적 한 줄] 문장이 먼저다. 그 아래 한 줄에 [분류][증거][검토]와
    // 판독 깨짐 표기. 문서 카드 안(inDoc)에서는 업체·소스·공개일을 다시 적지 않는다 — 문서
    // 머리(buildDocHead)에 한 번 있다. 홀로 쓰이는 카드(유사 사례 등)는 업체 줄과 소스·날짜를
    // 그대로 둔다. [M14 §5] date 는 배지 줄 마지막 자식(margin-left:auto 우측 고정).
    var textEl = appendMainText(card, row, query);
    if (!inDoc && row.firm_name) card.appendChild(elHL("h3", "fnd-firm", decodeFirmDisplay(row.firm_name), query));
    var head = el("div", "fnd-card-head");
    if (!inDoc && row.source) head.appendChild(el("span", "fnd-b", row.source));
    var cat = CATEGORY_LABELS[row.category_code];
    // 표에 없는 코드일 때의 폴백은 DB 의 한국어 라벨이라, 영어 화면에는 싣지 않는다
    // — 라벨 하나를 잃는 것보다 영어 화면에 한국어를 남기는 쪽이 나쁘다(firm.js 와 동일 계약).
    var fallbackCat = row.category_label_ko || "";
    var catText = cat ? cat.ko
      : (_isEn && _HANGUL.test(fallbackCat) ? "" : fallbackCat);
    if (catText) head.appendChild(el("span", "fnd-cat", catText));
    var evLabel = EVIDENCE_LABEL[row.evidence_level] || row.evidence_level || "";
    if (evLabel) {
      var evBadge = el("span", "fnd-b" + (row.evidence_level === "A" ? " ev-a" : ""), evLabel);
      var evTitle = EVIDENCE_TITLE[row.evidence_level];
      if (evTitle) evBadge.setAttribute("title", evTitle);
      head.appendChild(evBadge);
    }
    if (row.review_status === "needs_review") {
      var reviewBadge = el("span", "fnd-b needs-review", STATUS_LABEL.needs_review);
      reviewBadge.setAttribute("title", STATUS_TITLE.needs_review);
      head.appendChild(reviewBadge);
    } else if (row.review_status && row.review_status !== "accepted" && STATUS_LABEL[row.review_status]) {
      // [D5 배지 정리] accepted 는 전체 공개 findings 의 사실상 보편 상태(자동 게이트
      // 통과)라 카드마다 반복해 붙이면 신호가 아니라 소음이다 — 필터 facet 라벨
      // (STATUS_LABEL 자체·ACTIVE_FILTER_DEFS·selectOptionLabel)에서는 그대로 쓴다.
      var statusBadge = el("span", "fnd-b", STATUS_LABEL[row.review_status]);
      var statusTitle = STATUS_TITLE[row.review_status];
      if (statusTitle) statusBadge.setAttribute("title", statusTitle);
      head.appendChild(statusBadge);
    }
    // 판독 깨짐 — 원문 PDF 판독(OCR)이 남긴 잔해가 본문에 보이면 따로 알린다(본문은 고치지 않는다).
    if (hasOcrNoise(_bodyText(row))) {
      var ocrBadge = el("span", "fnd-b fnd-ocr", _t("판독 깨짐 포함"));
      ocrBadge.setAttribute("title", _t("원문 PDF 판독 과정에서 깨진 글자가 섞여 있습니다. 원문과 대조가 필요합니다."));
      head.appendChild(ocrBadge);
    }
    if (!inDoc) head.appendChild(el("span", "fnd-b date", _pubDateText(row)));
    card.appendChild(head);

    var extra = el("div", "fnd-extra"); // 접힘 상태에서 숨기는 부가 섹션(원문/refs/번역고지/메타)
    appendOrigAndNote(extra, row, query);
    appendRefs(extra, row);
    appendMetaLine(extra, row, query);
    card.appendChild(extra);

    var actions = el("div", "fnd-actions");
    if (safeUrl(row.evidence_url)) {
      var a = document.createElement("a");
      a.className = "fnd-link";
      a.href = row.evidence_url;
      a.target = "_blank";
      a.rel = "noopener noreferrer";
      var icon = document.createElement("i");
      icon.className = "ti ti-external-link";
      icon.setAttribute("aria-hidden", "true");
      a.appendChild(icon);
      // ★[2026-09-18] 같은 카드 안에서 **접기 토글과 이 링크의 이름이 둘 다
      //   "원문 보기"** 였다 — 하나는 기록된 문장, 하나는 규제기관이 공개한
      //   문서라 가리키는 것이 아예 다른데 이름이 같았다(라이브 문의로 확인).
      //   문서 링크의 이름은 사이트 전체에서 이 한 벌로 통일한다(문서 페이지
      //   findings_doc.html 이 쓰던 문구 — 누가 공개한 것인지까지 말한다).
      a.appendChild(document.createTextNode(_t("규제기관 공개 원문 보기")));
      actions.appendChild(a);
    }
    // ["이 지적과 유사한 사례"] 기존 "자세히 보기"(moreBtn) 관례와 나란히, 그 앞에 배치
    // (원문 보기 링크 뒤·자세히 보기 앞) — finding_id 없는 방어적 행은 null 이라 버튼이
    // 생기지 않는다(evidence_url 조건부와 동형, 카드 깨짐 없음).
    var simCases = buildSimilarCasesControl(row);
    if (simCases) actions.appendChild(simCases.btn);
    var moreBtn = buildMoreToggle(card);
    actions.appendChild(moreBtn);
    card.appendChild(actions);
    if (simCases) card.appendChild(simCases.block); // actions 바로 아래 인라인 펼침 블록

    return { card: card, textEl: textEl, extraEl: extra, moreBtn: moreBtn };
  }

  // [FDA 483 실사관 표기] inspector_names 는 문서 단위 사실(문서 내 모든 finding 이 동일
  // 값)이라 published_date 와 완전히 동일하게 대표값(rows[0])만 쓴다(바로 아래 buildDocHead
  // 주석 참조). 036(findings_search/findings_document RPC)이 아직 라이브에 없을 수 있으므로
  // 완전히 방어적으로 정제한다 — 배열이 아니거나, 원소가 비문자열·빈 문자열(공백뿐 포함)이면
  // 버리고, 6개를 넘으면 잘라낸다. 필드 자체가 없을 때와 완전히 동일하게(빈 배열) 취급되어
  // 호출부가 "표시할 이름이 없으면 요소를 만들지 않는다"는 한 가지 조건만 신경 쓰면 된다 —
  // 빈 라벨·"미확인" 같은 자리표시자는 만들지 않는다(★부재 어휘 원칙과 동일 정신: 값이
  // 없으면 침묵한다, 가짜 값을 지어내지 않는다).
  var INSPECTOR_NAMES_LIMIT = 6;

  // [실사관 프로파일 진입] inspector.html/inspector.js 의 미러 대상 — 코호트(문서 5건
  // 이상 확인된 실사관)에 있는 이름만 프로파일 페이지 링크로 바꾼다. inspectorCohort=
  // null(아직 미도착/실패) 이면 전부 평문 렌더(기능 저하만, 오류 없음 — 이름 표시 자체는
  // 절대 사라지지 않는다). fetchInspectorCohort() 는 페이지 진입 시 **한 번만** 호출한다
  // (카드마다 재조회 금지 — 문서 카드가 수십 장이어도 요청은 1건).
  var inspectorCohort = null;

  // ★정체성 키 정규화 — findings_inspector_index()/findings_inspector_profile() RPC(서버)
  // 와 반드시 동일한 규칙: 소문자 → 마침표(.) 제거 → 공백 연속을 1칸으로 → 앞뒤 공백
  // 제거. 예) "Eileen A. Liu" → "eileen a liu". 이 함수 하나만 이 정규화를 담당한다
  // (호출부가 각자 규칙을 재구현하지 않는다) — inspector.js 에도 동일 규칙의 독립
  // 복제본이 있다(별도 정적 자산이라 공유 불가, 계약만 복제).
  function normalizeInspectorKey(name) {
    return String(name || "")
      .toLowerCase()
      .replace(/\./g, "")
      .replace(/\s+/g, " ")
      .trim();
  }

  function fetchInspectorCohort() {
    _fetchT(url.replace(/\/$/, "") + "/rest/v1/rpc/findings_inspector_index", {
      method: "POST",
      headers: { apikey: key, Authorization: "Bearer " + key, "Content-Type": "application/json" },
      body: "{}",
    })
      .then(function (r) {
        if (!r.ok) throw new Error("findings_inspector_index " + r.status);
        return r.json();
      })
      .then(function (list) {
        if (!Array.isArray(list)) return;
        var cohort = Object.create(null);
        list.forEach(function (item) {
          var k = normalizeInspectorKey(item && item.inspector_key);
          if (k) cohort[k] = true;
        });
        inspectorCohort = cohort;
      })
      .catch(function () {
        // 조용히 무시 — inspectorCohort 는 null 유지, 이름은 계속 평문으로 렌더된다.
      });
  }

  function sanitizeInspectorNames(value) {
    if (!Array.isArray(value)) return [];
    var out = [];
    for (var i = 0; i < value.length && out.length < INSPECTOR_NAMES_LIMIT; i++) {
      var name = value[i];
      if (typeof name === "string" && name.trim()) out.push(name.trim());
    }
    return out;
  }

  // 문서 카드 헤더 — 업체명이 주인공(기존 .fnd-firm 과 동일한 세리프 규칙, 문서 단위라
  // 조금 더 크게), 소스·발행일·지적 건수는 보조 메타. 문서 내 모든 행이 firm_name/source/
  // published_date 를 공유하므로 대표값(rows[0])만 쓴다.
  // [업체 프로파일 진입] head.firm_key(013_findings_firm_key.sql generated 컬럼)가 있으면
  // 업체명을 /findings/firm/?key= 링크로 만든다 — findings/index.html 과 findings/firm/
  // index.html 은 같은 findings/ 디렉터리의 부모·자식 경로라 rel_root 계산 없이
  // "firm/index.html" 상대경로 하나로 충분하다. 013 미적용 라이브에서는 row 에 firm_key
  // 가 아예 없으므로(방어) 링크 없이 기존 텍스트 그대로 렌더한다(하위호환).
  // [부적합 문서 개수 2026-12-25] EU·MHRA 문서에 기관이 적은 결함 개수. 빌드가 페이지에 실은 값만 쓴다(없으면 종전 "지적 N건").
  var _STATED = null;
  function statedLabel(head) {
    if (!/GMP NCR/.test(String(head.source || ""))) return "";   // 숫자 문서 id 는 FDA 483 과 겹칠 수 있다
    if (_STATED === null) {
      try { _STATED = JSON.parse(cfg.getAttribute("data-stated")) || {}; }
      catch (e) { _STATED = {}; }
    }
    var v = Object.prototype.hasOwnProperty.call(_STATED, String(head.document_id)) ? _STATED[String(head.document_id)] : "";
    return typeof v === "string" ? v : "";
  }

  function buildDocHead(rows) {
    var head = rows[0];
    var docHead = el("div", "fnd-doc-head");
    if (head.firm_name) {
      var firmDisplay = decodeFirmDisplay(head.firm_name);
      if (head.firm_key) {
        var h2 = document.createElement("h2");
        h2.className = "fnd-doc-firm";
        var firmLink = document.createElement("a");
        firmLink.href = "firm/index.html?key=" + encodeURIComponent(head.firm_key);
        firmLink.textContent = firmDisplay;
        h2.appendChild(firmLink);
        docHead.appendChild(h2);
      } else {
        docHead.appendChild(el("h2", "fnd-doc-firm", firmDisplay));
      }
    }
    var meta = el("div", "fnd-doc-meta");
    if (head.source) meta.appendChild(el("span", "fnd-b", head.source));
    if (head.published_date) meta.appendChild(el("span", "fnd-doc-date", head.published_date));
    if (head.document_id) {
      var inspSpot = el("span", "fnd-doc-count fnd-doc-insp");
      inspSpot.setAttribute("data-doc-id", String(head.document_id));
      var inspD = _INSP_DATES && _INSP_DATES[String(head.document_id)];
      inspSpot.hidden = true;
      meta.appendChild(inspSpot);
      if (inspD) _showInspDate(inspSpot, inspD);
    }
    meta.appendChild(el("span", "fnd-doc-count", _t("지적 {n}건", { n: rows.length })));
    // 개수가 있는 EU·MHRA 문서만 같은 칸의 글을 바꾼다 — 칸은 늘지 않는다.
    var stated = statedLabel(head);
    if (stated) meta.lastChild.textContent = stated;
    // [FDA 483 실사관 표기] 값이 있을 때만 span 을 만든다(빈 라벨 금지). 기존 .fnd-doc-count
    // 클래스를 그대로 재사용해 신규 CSS 0(§ 최소화 원칙) — 시각적으로 동일한 보조 메타
    // 텍스트다. 이름은 textContent 로만 대입하므로 HTML 특수문자가 있어도 안전하게
    // 이스케이프되고, elHL() 이 아니라 검색어 하이라이트 대상에도 포함되지 않는다(사람 이름은
    // 검색 매칭 대상이 아니다).
    // [실사관 프로파일 진입] 정규화한 이름이 inspectorCohort 에 있으면(코호트=문서 5건
    // 이상 확인된 실사관, findings_inspector_index 캐시) 프로파일 페이지(inspector/
    // index.html?key=)로 가는 링크로, 없거나 인덱스가 아직 없으면(null) 기존처럼 평문으로
    // 렌더한다 — 인덱스 미도착/실패는 곧 "전부 평문"이라 이름 표시 자체가 사라지지 않는다.
    // rel="nofollow" — 실명 개인 집계 페이지라 이 링크로 크롤러 탐색 신호를 보내지 않는다
    // (inspector.html 자체엔 noindex 를 별도 배선).
    var inspectors = sanitizeInspectorNames(head.inspector_names);
    if (inspectors.length) {
      var inspectorSpan = el("span", "fnd-doc-count");
      inspectorSpan.appendChild(document.createTextNode(_t("실사관: ")));
      inspectors.forEach(function (name, idx) {
        if (idx > 0) inspectorSpan.appendChild(document.createTextNode(" · "));
        var ik = normalizeInspectorKey(name);
        if (inspectorCohort && inspectorCohort[ik]) {
          var iLink = document.createElement("a");
          iLink.href = "inspector/index.html?key=" + encodeURIComponent(ik);
          iLink.rel = "nofollow";
          iLink.textContent = name;
          inspectorSpan.appendChild(iLink);
        } else {
          inspectorSpan.appendChild(document.createTextNode(name));
        }
      });
      meta.appendChild(inspectorSpan);
    }
    // [문서 페이지 간선] 이 문서를 통째로 담은 정적 페이지가 있으면 그리로 보낸다 —
    // 검색 결과는 질의에 걸린 지적만 보여주므로, 같은 문서의 나머지 지적·실사일·조항은
    // 그 페이지에만 있다. 명단이 아직/끝내 도착하지 않으면 링크 없이 그대로 간다.
    var docHref = _docPageHref(root, head.document_id);
    if (docHref) {
      var docLink = document.createElement("a");
      docLink.className = "fnd-doc-page";
      docLink.href = docHref;
      docLink.appendChild(document.createTextNode(_t("이 문서의 지적 전체 보기")));
      var docIcon = document.createElement("i");
      docIcon.className = "ti ti-arrow-right";
      docIcon.setAttribute("aria-hidden", "true");
      docLink.appendChild(docIcon);
      meta.appendChild(docLink);
    }
    docHead.appendChild(meta);
    return docHead;
  }

  // [긴 문서 접기] 한 문서에 지적사항이 DOC_OBS_VISIBLE_LIMIT(6)개 이상이면 처음 5개만
  // 펼치고 "지적 N건 모두 보기" 버튼으로 나머지를 토글한다(textContent/createElement만,
  // innerHTML 금지 — 기존 XSS 계약과 동일).
  var DOC_OBS_VISIBLE_LIMIT = 6;
  var DOC_OBS_INITIAL_SHOW = 5;

  function buildDocObsToggle(hiddenWrap, totalCount) {
    var btn = document.createElement("button");
    btn.type = "button";
    btn.className = "fnd-doc-toggle";
    btn.setAttribute("aria-expanded", "false");
    btn.textContent = _t("지적 {n}건 모두 보기", { n: totalCount });
    btn.addEventListener("click", function () {
      var expanded = hiddenWrap.hidden; // 현재 숨김이면 이번 클릭으로 펼쳐짐
      hiddenWrap.hidden = !expanded;
      btn.setAttribute("aria-expanded", expanded ? "true" : "false");
      btn.textContent = expanded ? _t("접기") : _t("지적 {n}건 모두 보기", { n: totalCount });
    });
    return btn;
  }

  // 문서 카드 1장 조립 — 헤더 + 소속 observation 카드들(기존 buildCard() 렌더를 그대로
  // 재사용: 카테고리 칩·국문 우선·원문 details 접기 전부 무변경).
  // 반환한 built 배열은 render() 의 rAF 오버플로 판정(자세히 보기 버튼 표시 여부)에 쓰인다.
  function buildDocCard(rows, query) {
    var doc = el("article", "fnd-doc");
    doc.appendChild(buildDocHead(rows));

    var obsWrap = el("div", "fnd-doc-obs");
    var built = [];
    var overflows = rows.length >= DOC_OBS_VISIBLE_LIMIT;
    var visibleCount = overflows ? DOC_OBS_INITIAL_SHOW : rows.length;
    rows.slice(0, visibleCount).forEach(function (row) {
      var b = buildCard(row, query, true);
      obsWrap.appendChild(b.card);
      built.push(b);
    });
    doc.appendChild(obsWrap);

    var rest = rows.slice(visibleCount);
    if (rest.length) {
      var hiddenWrap = el("div", "fnd-doc-obs fnd-doc-obs-more");
      hiddenWrap.hidden = true;
      rest.forEach(function (row) {
        var b = buildCard(row, query, true);
        hiddenWrap.appendChild(b.card);
        built.push(b);
      });
      doc.appendChild(hiddenWrap);
      var toggleWrap = el("div", "fnd-doc-more");
      toggleWrap.appendChild(buildDocObsToggle(hiddenWrap, rows.length));
      doc.appendChild(toggleWrap);
    }

    return { card: doc, built: built };
  }

  // [FIND-1 M10c] 활성 필터 개수(검색어·정렬 제외) — 모바일 "필터·정렬 (N)" 배지에 쓴다.
  function countActiveFilters() {
    var keys = ["agency", "category_code", "source", "evidence_level", "review_status", "month"];
    return keys.reduce(function (n, k) { return n + (state[k] ? 1 : 0); }, 0);
  }

  function updateFiltersToggleBadge() {
    if (!filtersBadgeEl) return;
    var n = countActiveFilters();
    filtersBadgeEl.textContent = n > 0 ? " (" + n + ")" : "";
  }

  // [FIND-1 M10c] state→URL(query string) — 기본값이 아닌 키만 반영, replaceState 로만
  // 갱신한다(pushState 금지 — 뒤로가기 히스토리 오염 방지). render() 마다 호출.
  var URL_KEYS = {
    q: "q", agency: "agency", category_code: "cat", source: "src",
    evidence_level: "ev", review_status: "status", month: "m", country: "country", sort: "sort",
    orig_lang: "orig",
  };

  function syncStateToUrl() {
    if (typeof history === "undefined" || !history.replaceState || typeof URLSearchParams === "undefined") return;
    var params = new URLSearchParams();
    Object.keys(URL_KEYS).forEach(function (k) {
      var v = state[k];
      if (v && v !== DEFAULT_STATE[k]) params.set(URL_KEYS[k], v);
    });
    // [#804 본문 전용 검색] 불리언이라 위 제네릭 루프(문자열 값 전용)에 넣지 않는다 —
    // 값은 항상 "1"이어야 한다. 검색어(q)가 바뀌어도 계속 URL 에 남는다(clearAllFilters
    // 나 text=1 없는 URL 재방문에서만 꺼진다) — glossary_cases_refresh.py 가 같은
    // p_text_only 로 센 숫자와 화면이 계속 같은 모드를 유지해야 하기 때문이다.
    if (state.text_only) params.set(TEXT_ONLY_PARAM, "1");
    // [문서 단위 페이지네이션] 1페이지(기본값)는 URL 을 더럽히지 않는다 — 딥링크/뒤로가기는
    // 2페이지 이상일 때만 의미가 있다.
    if (currentPage > 1) params.set("page", String(currentPage));
    // [PR-0 딥링크] finding_id 는 URL_KEYS 필터 파라미터가 아니라 exitDeepLinkMode() 가
    // 지울 때까지 보존해야 하는 별도 계약이다 — 여기서 챙기지 않으면 이 함수가 새로
    // 만드는 URLSearchParams 가 기존 finding_id 를 조용히 지워버린다(§6).
    if (deepLinkParam) params.set(DEEP_LINK_PARAM, deepLinkParam);
    var qs = params.toString();
    var newUrl = location.pathname + (qs ? "?" + qs : "") + location.hash;
    history.replaceState(null, "", newUrl);
  }

  // URL→state(초기 로드 1회). ★첫 fetch **이전**에 호출한다 — 이 state 가 곧 첫 요청의
  // 파라미터이기 때문이다(URL 상태 없이 한 번 요청하고 다시 요청하면 왕복 2회 + 깜빡임).
  // 그래서 파셋 값 목록(collectFacetValues)에 의존할 수 없다: 그 목록은 서버 응답에만 있고,
  // 응답은 이 함수가 만든 state 로 요청해야 온다(순환).
  // 필터 값은 검증 없이 그대로 싣는다 — 서버가 모르는 값이면 결과가 0건이 되고, 적용 필터
  // 칩 행(#fnd-active)에 그 값이 그대로 드러나 한 번의 클릭으로 해제된다. 종전처럼 조용히
  // 무시하면 URL 이 말하는 필터와 화면이 어긋난다(URL 은 걸렸다는데 결과는 전량). 파셋
  // 목록으로 사후 검증하는 방법도 있으나 축은 자기 자신을 제외하므로 "다른 필터 때문에
  // 0건이라 축에서 빠진 정상 값"과 "존재하지 않는 값"을 구분하지 못한다 = 사용자가 건
  // 필터를 임의로 푸는 오검출이 생긴다.
  // sort 만 예외로 클라이언트에서 검증한다 — 서버도 클램프하지만 sortSel.value 대입이
  // 성립하려면 <option> 에 있는 값이어야 하고, 그 목록은 정적 셸에 있어 이미 안다.
  function readStateFromUrl() {
    if (typeof URLSearchParams === "undefined") return;
    var params = new URLSearchParams(location.search);
    var qv = params.get(URL_KEYS.q);
    if (qv !== null) state.q = qv;
    ["agency", "category_code", "source", "evidence_level", "review_status", "month", "country"].forEach(function (k) {
      var raw = params.get(URL_KEYS[k]);
      if (raw !== null) state[k] = raw;
    });
    var sortRaw = params.get(URL_KEYS.sort);
    if (sortRaw !== null && SORT_VALUES.indexOf(sortRaw) !== -1) state.sort = sortRaw;
    // [#804 본문 전용 검색] "1"일 때만 켠다 — 그 외 값(오타·구버전 링크)은 조용히 꺼진
    // 상태로 취급한다(다른 필터처럼 서버에 그대로 보내 0건을 만들 이유가 없다 — 이건
    // 검색 대상 자체를 바꾸는 모드 스위치다).
    var textOnlyRaw = params.get(TEXT_ONLY_PARAM);
    if (textOnlyRaw !== null) state.text_only = textOnlyRaw === "1";
  }

  // [문서 단위 페이지네이션] URL ?page= → 초기 페이지(양의 정수만, 그 외/누락은 1 —
  // syncStateToUrl() 과 짝을 이루는 딥링크·뒤로가기 지원). 최종 유효 범위(로드된 문서
  // 수 대비 클램프)는 render() 가 보정한다.
  function readPageFromUrl() {
    if (typeof URLSearchParams === "undefined") return 1;
    var raw = new URLSearchParams(location.search).get("page");
    if (raw === null) return 1;
    var n = parseInt(raw, 10);
    return !isNaN(n) && n >= 1 ? n : 1;
  }

  // URL 복원값을 검색창/셀렉트 UI 에도 동기화(칩 행은 renderActiveChips()가 매번 재계산).
  function syncControlsFromState() {
    if (qInput) qInput.value = state.q;
    SELECT_FACETS.forEach(function (def) {
      var sel = document.getElementById(def[0]);
      if (sel) sel.value = state[def[1]];
    });
    // [056] country 는 SELECT_FACETS 밖이라 별도 대입 — buildCountrySelect() 가 만든
    // <option> 이 없으면(예: URL 이 아직 응답 안 온 나라를 지정) 조용히 무시된다(다른
    // 필드와 동일 관례 — 위 주석 readStateFromUrl 참조).
    var countrySel = document.getElementById("fnd-f-country");
    if (countrySel) countrySel.value = state.country;
    if (sortSel) sortSel.value = state.sort;
  }

  // [M15] 적용 필터 칩 행(#fnd-active) — 활성 필터(검색어 포함, 정렬 제외) 각각을 제거
  // 가능한 칩으로 보여주고, 끝에 "모두 지우기" 텍스트 버튼을 붙인다. 활성 필터가 0개면
  // 컨테이너 자체를 hidden 처리한다. 전부 textContent/createElement(XSS 계약).
  function clearActiveFilter(key) {
    exitDeepLinkMode(); // [PR-0 딥링크] 필터 해제 조작 → 딥링크 모드 종료(§4)
    exitSimilarMode(); // [FIND-1 S1] 필터 해제 조작 → 유사검색 모드 종료(§6)
    state[key] = "";
    syncControlsFromState();
    currentPage = 1; // [페이지네이션] 필터 해제 → 1페이지로 리셋
    goToPage(1);
  }

  function clearAllFilters() {
    exitDeepLinkMode(); // [PR-0 딥링크] 필터 전체 초기화 조작 → 딥링크 모드 종료(§4)
    exitSimilarMode(); // [FIND-1 S1] 필터 전체 초기화 조작 → 유사검색 모드 종료(§6)
    state = {
      q: "", agency: "", category_code: "", source: "", evidence_level: "",
      review_status: "", month: "", country: "", sort: "relevance",
      // ★"모두 지우기"는 **그 트리의 기본**으로 돌아가는 것이지 영어판을 한국어 섞인
      //   상태로 만드는 것이 아니다(DEFAULT_STATE 와 같은 값이어야 URL 도 깨끗해진다).
      orig_lang: ORIG_LANG_DEFAULT,
      text_only: false, // [#804] 필터 전체 초기화는 본문 전용 모드도 함께 푼다.
    };
    syncControlsFromState();
    currentPage = 1; // [페이지네이션] 전체 초기화 → 1페이지로 리셋
    goToPage(1);
  }

  function buildActiveChip(label, value, onClear) {
    var btn = document.createElement("button");
    btn.type = "button";
    btn.className = "fnd-active-chip";
    btn.setAttribute("aria-label", _t("{label} 필터 해제", { label: label }));
    btn.appendChild(document.createTextNode(label + ": " + value + " "));
    var x = document.createElement("span");
    x.className = "fnd-active-x";
    x.setAttribute("aria-hidden", "true");
    x.textContent = "×";
    btn.appendChild(x);
    btn.addEventListener("click", onClear);
    return btn;
  }

  // [다국어 2026-09-04] 원문 언어 공지 — **무엇을 안 보여주고 있는지 화면이 말한다.**
  // 걸러내는 것 자체는 옳지만(영어 셸에 한국어 본문을 내지 않는다), 말없이 걸러내면
  // 사용자는 코퍼스가 작다고 오해한다. 한 줄로 밝히고 한 번의 클릭으로 풀 수 있게 둔다.
  // 요소는 영어 트리에만 렌더되므로(findings.html) 없으면 조용히 건너뛴다.
  function renderLangNote() {
    if (!langNoteEl) return;
    var on = state.orig_lang === "en";
    var total = (LAST && LAST.totals && LAST.totals.findings) || 0;
    langNoteEl.innerHTML = "";
    var text = document.createElement("span");
    text.textContent = on
      ? _t("원문이 영어인 지적만 보고 있습니다({n}건).", { n: nfmt(total) })
      : _t("원문 언어를 가리지 않고 보고 있습니다({n}건) — 원문이 한국어인 지적이 섞여 있습니다.",
           { n: nfmt(total) });
    langNoteEl.appendChild(text);
    var btn = document.createElement("button");
    btn.type = "button";
    btn.className = "fnd-langnote-btn";
    btn.textContent = on ? _t("전체 보기") : _t("영어 원문만 보기");
    btn.addEventListener("click", function () {
      state.orig_lang = on ? "all" : "en";
      currentPage = 1;      // 모집단이 바뀌면 페이지 번호는 의미를 잃는다
      goToPage(1);
    });
    langNoteEl.appendChild(btn);
    langNoteEl.hidden = false;
  }

  // [#804 본문 전용 검색] 용어사전 링크(?text=1)로 들어왔을 때만 노출 — 무엇을 보고
  // 있는지 밝히고(분류 코드·document_id 등은 매치 대상에서 빠졌다) 링크 하나로 전체
  // 검색으로 되돌아갈 수 있게 한다(langnote 와 같은 결 — 말없이 좁히지 않는다).
  // 실제 URL 이동이라 정적 `<a href>` 로 만든다(딥링크 배너 showDeepLinkFoundBanner()
  // 와 동형) — state 를 직접 뒤집는 버튼(renderLangNote)과 달리, 새 요청 없이 나가는
  // 링크는 클릭 시 그 URL 을 처음부터 다시 읽는 편이 별도 상태 전이 코드보다 단순하다.
  function renderTextOnlyNote() {
    if (!textOnlyNoteEl) return;
    if (!state.text_only) {
      textOnlyNoteEl.hidden = true;
      return;
    }
    textOnlyNoteEl.innerHTML = "";
    textOnlyNoteEl.appendChild(document.createTextNode(_t("본문 일치만 표시 중") + " · "));
    var link = document.createElement("a");
    link.href = urlWithoutTextOnly();
    link.textContent = _t("전체 검색으로 보기");
    textOnlyNoteEl.appendChild(link);
    textOnlyNoteEl.hidden = false;
  }

  function renderActiveChips() {
    // 상세 필터 값이 걸려 있으면(URL·칩) 접힌 줄을 펼쳐 둔다 — 걸린 필터를 숨기지 않는다.
    if (state.evidence_level || state.review_status) setAdvOpen(true);
    if (!activeEl) return;
    activeEl.innerHTML = "";
    var entries = ACTIVE_FILTER_DEFS.filter(function (def) { return !!state[def[0]]; });
    if (!entries.length) {
      activeEl.hidden = true;
      return;
    }
    entries.forEach(function (def) {
      var key = def[0], label = def[1], formatFn = def[2];
      var chip = buildActiveChip(label, formatFn(state[key]), function () { clearActiveFilter(key); });
      activeEl.appendChild(chip);
    });
    var clearAllBtn = document.createElement("button");
    clearAllBtn.type = "button";
    clearAllBtn.className = "fnd-active-clearall";
    clearAllBtn.textContent = _t("모두 지우기");
    clearAllBtn.addEventListener("click", clearAllFilters);
    activeEl.appendChild(clearAllBtn);
    activeEl.hidden = false;
  }

  // ── [PR-0 딥링크] /findings/?finding_id=finding-<24hex> 공유 링크 ──────────────────────
  // 우선순위: ①형식 불일치 → fetch 없이 즉시 notfound ②findings_document RPC 1회 →
  // null(RLS 비공개 포함) = notfound ③문서 전체를 buildDocCard() 로 카드 1장 렌더.
  // found/notfound 는 사용자가 필터·검색·정렬·페이지를 조작하는 순간 exitDeepLinkMode()
  // 로 종료되고 일반 모드로 전환된다(§4). 비공개·미존재·형식오류는 전부 동일한 notfound
  // 배너로 수렴한다(§7, 존재 여부 정보 누설 금지).
  function isValidFindingId(id) {
    return typeof id === "string" && FINDING_ID_RE.test(id);
  }

  function getDeepLinkParam() {
    if (typeof URLSearchParams === "undefined") return null;
    var v = new URLSearchParams(location.search).get(DEEP_LINK_PARAM);
    v = v ? v.trim() : "";
    return v || null;
  }

  function urlWithoutDeepLink() {
    if (typeof URLSearchParams === "undefined") return location.pathname;
    var params = new URLSearchParams(location.search);
    params.delete(DEEP_LINK_PARAM);
    var qs = params.toString();
    return location.pathname + (qs ? "?" + qs : "") + location.hash;
  }

  // [#804 본문 전용 검색] "전체 검색으로 보기" 링크의 href — 지금 URL 에서 text=1 만 뗀다
  // (다른 필터·검색어·페이지는 그대로 유지 — 사용자가 본문 전용 모드에서 조작해 둔
  // 상태를 잃지 않는다).
  function urlWithoutTextOnly() {
    if (typeof URLSearchParams === "undefined") return location.pathname;
    var params = new URLSearchParams(location.search);
    params.delete(TEXT_ONLY_PARAM);
    var qs = params.toString();
    return location.pathname + (qs ? "?" + qs : "") + location.hash;
  }

  // 결과 영역(#fnd-loading 위) 상단에 삽입하는 안내 바 — grm.css 는 불가침이라 인라인
  // style.cssText 로만 꾸민다(§4 한글안전: letter-spacing/text-transform/mono 미사용,
  // 순수 배경·보더·패딩뿐). findings.html 템플릿은 건드리지 않는다(§8).
  function ensureDeepLinkBanner() {
    if (bannerEl) return bannerEl;
    bannerEl = document.createElement("div");
    bannerEl.id = "fnd-deeplink-banner";
    bannerEl.hidden = true;
    bannerEl.style.cssText =
      "display:flex;flex-wrap:wrap;align-items:center;gap:10px;" +
      "background:var(--strong);border:1px solid var(--line-2);border-radius:var(--rad-s);" +
      "padding:12px 16px;margin:0 0 16px;font-size:13px;color:var(--body)";
    var text = document.createElement("span");
    text.id = "fnd-deeplink-banner-text";
    bannerEl.appendChild(text);
    var link = document.createElement("a");
    link.id = "fnd-deeplink-banner-link";
    link.style.cssText = "font-weight:600;color:var(--coral-2)";
    link.textContent = _t("전체 목록 보기");
    link.hidden = true;
    bannerEl.appendChild(link);
    if (loadingEl && loadingEl.parentNode) loadingEl.parentNode.insertBefore(bannerEl, loadingEl);
    return bannerEl;
  }

  function hideDeepLinkBanner() {
    if (bannerEl) bannerEl.hidden = true;
  }

  function showDeepLinkFoundBanner() {
    var b = ensureDeepLinkBanner();
    document.getElementById("fnd-deeplink-banner-text").textContent = _t("공유된 지적사항의 문서를 표시 중입니다.");
    var link = document.getElementById("fnd-deeplink-banner-link");
    link.href = urlWithoutDeepLink(); // [4] finding_id 파라미터 제거한 URL
    link.hidden = false;
    b.hidden = false;
  }

  function showDeepLinkNotFoundBanner() {
    var b = ensureDeepLinkBanner();
    document.getElementById("fnd-deeplink-banner-text").textContent =
      _t("공유된 지적사항을 찾을 수 없습니다(비공개이거나 존재하지 않는 항목일 수 있습니다). 전체 목록을 표시합니다.");
    document.getElementById("fnd-deeplink-banner-link").hidden = true;
    b.hidden = false;
  }

  // 필터·검색·정렬·페이지 조작 진입점(wire()/clearAllFilters()/clearActiveFilter()/
  // toggleXFilter()/goToPageFromPager())이 공통으로 호출한다 — deepLinkParam 이 없으면
  // (일반 모드) 즉시 no-op 이라 기존 동작에 회귀가 없다(§7).
  function exitDeepLinkMode() {
    if (!deepLinkParam) return;
    deepLinkParam = null;
    deepLinkStatus = "";
    deepLinkDocRows = null;
    hideDeepLinkBanner();
  }

  // findings_document RPC(026) — finding_id 로 그 지적이 속한 문서 전체를 **1회 왕복**으로
  // 받는다. 비공개/부재는 구분 없이 null 이다(존재 여부 누설 금지 계약을 서버가 RLS 로
  // 강제한다 — 클라이언트가 두 경우를 구분할 수단 자체가 없다).
  function fetchDocument(findingId) {
    return _fetchT(url.replace(/\/$/, "") + "/rest/v1/rpc/findings_document", {
      method: "POST",
      headers: { apikey: key, Authorization: "Bearer " + key, "Content-Type": "application/json" },
      body: JSON.stringify({ p_finding_id: findingId }),
    }).then(function (r) {
      if (!r.ok) throw new Error("findings_document " + r.status);
      return r.json();
    });
  }

  function resolveDeepLink(id) {
    if (!isValidFindingId(id)) {
      deepLinkStatus = "notfound";
      deepLinkPending = false;
      maybeFinishInit();
      return;
    }
    fetchDocument(id)
      .then(function (doc) {
        // null(비공개/부재) · 빈 findings · 네트워크 실패 — 전부 같은 notfound 로 수렴한다(§7).
        if (!doc || !Array.isArray(doc.findings) || !doc.findings.length) {
          deepLinkStatus = "notfound";
          deepLinkPending = false;
          maybeFinishInit();
          return;
        }
        deepLinkDocRows = doc.findings;
        deepLinkStatus = "found";
        deepLinkPending = false;
        maybeFinishInit();
      })
      .catch(function () {
        deepLinkStatus = "notfound";
        deepLinkPending = false;
        maybeFinishInit();
      });
  }

  // 대상 observation 요소(#f-<finding_id>)까지 자동 도달 — ①"N건 모두 보기" 뒤에 숨어
  // 있으면 펼침 ②카드 기본 접힘(3줄 요약)이면 펼침 ③goToPage() 의 기존 sticky 오프셋
  // 보정 스크롤 공식(§5)을 재사용 ④tabindex=-1 focus + 2초 일시 강조(인라인 style —
  // grm.css 불가침, 순수 outline 이라 §4 한글안전과 무관).
  function revealAndFocusTarget(built, targetId) {
    var item = null;
    for (var i = 0; i < built.length; i++) {
      if (built[i].card && built[i].card.id === "f-" + targetId) { item = built[i]; break; }
    }
    var targetEl = item ? item.card : document.getElementById("f-" + targetId);
    if (!targetEl) return;
    var moreWrap = targetEl.closest ? targetEl.closest(".fnd-doc-obs-more") : null;
    if (moreWrap && moreWrap.hidden) {
      moreWrap.hidden = false;
      var toggleBtn = moreWrap.parentNode ? moreWrap.parentNode.querySelector(".fnd-doc-toggle") : null;
      if (toggleBtn) {
        toggleBtn.setAttribute("aria-expanded", "true");
        toggleBtn.textContent = _t("접기");
      }
    }
    if (targetEl.classList.contains("fnd-collapsed")) {
      targetEl.classList.remove("fnd-collapsed");
      if (item && item.moreBtn) {
        item.moreBtn.hidden = false;
        item.moreBtn.setAttribute("aria-expanded", "true");
        item.moreBtn.textContent = _t("접기");
      }
    }
    var toolsBar = document.getElementById("fnd-tools");
    var stickyBottom = toolsBar ? toolsBar.getBoundingClientRect().bottom : 0;
    var scrollTarget = window.scrollY + targetEl.getBoundingClientRect().top - stickyBottom - 10;
    window.scrollTo({ top: Math.max(0, scrollTarget), behavior: "auto" });
    targetEl.setAttribute("tabindex", "-1");
    targetEl.focus({ preventScroll: true });
    targetEl.style.outline = "2px solid var(--coral)";
    targetEl.style.outlineOffset = "2px";
    setTimeout(function () {
      targetEl.style.outline = "";
      targetEl.style.outlineOffset = "";
    }, 2000);
  }

  // 문서 카드 1장 단독 렌더 — 페이지네이션·대시보드와 무관(§2: 딥링크 모드가 페이지네이션과
  // 무관하게 단독 렌더). findings_document 가 이미 문서 1건의 지적만 묶어 보내므로 클라이언트
  // 그룹핑 없이 buildDocCard() 를 그대로 재사용한다(§3 — 신규 렌더러를 만들지 않는다).
  function renderDeepLinkDoc() {
    showState("none");
    hidePager();
    if (hasDash) dashEl.hidden = true; // 문서 1건뿐이라 대시보드는 의미가 없다(파괴 아님 — 숨김만)
    clearResults();
    countEl.textContent = "";
    var doc = buildDocCard(deepLinkDocRows, "");
    fillResults([doc.card]);
    showDeepLinkFoundBanner();
    var targetId = deepLinkParam;
    // 마무리(펼침·측정·도달)는 rAF + setTimeout 이중 스케줄(finalized 가드로 1회만 실행)
    // — rAF 단독이면 백그라운드 탭(공유 링크를 새 탭으로 여는 흔한 경로)·헤드리스 환경에서
    // 유예/미발화되어 자동 도달이 죽는다. setTimeout 은 그 두 경우 모두에서 발화한다.
    // 실행 순서 계약: ①대상이 "N건 모두 보기" 래퍼 뒤면 래퍼부터 펼친다 — hidden 요소는
    // scrollHeight/clientHeight 가 0이라, 펼치기 전에 ②의 clamp 측정을 하면 래퍼 안 전
    // 카드의 "자세히 보기" 버튼이 오판(remove)된다 ②clamp 측정으로 moreBtn 표시/제거
    // ③대상 카드 펼침+스크롤+포커스+강조(revealAndFocusTarget — ①과 겹치는 래퍼 처리는
    // 멱등이라 무해).
    var finalized = false;
    function finalizeDeepLinkDoc() {
      if (finalized) return;
      finalized = true;
      var targetEl = document.getElementById("f-" + targetId);
      var moreWrap = targetEl && targetEl.closest ? targetEl.closest(".fnd-doc-obs-more") : null;
      if (moreWrap && moreWrap.hidden) {
        moreWrap.hidden = false;
        var toggleBtn = moreWrap.parentNode ? moreWrap.parentNode.querySelector(".fnd-doc-toggle") : null;
        if (toggleBtn) {
          toggleBtn.setAttribute("aria-expanded", "true");
          toggleBtn.textContent = _t("접기");
        }
      }
      doc.built.forEach(function (item) {
        var overflow = !!item.textEl && item.textEl.scrollHeight - item.textEl.clientHeight > 1;
        var hasExtra = !!item.extraEl && item.extraEl.childNodes.length > 0;
        // ★[검색어 발췌] render() 와 **같은 조건**이어야 한다. 지금 이 경로는
        //   buildDocCard(deepLinkDocRows, "") — 빈 검색어라 발췌가 생기지 않으므로
        //   snipped 는 언제나 false 이고 동작은 달라지지 않는다. 그래도 넣어 두는 이유는,
        //   여기 검색어를 넘기는 변경이 훗날 생기면 **발췌 카드가 펼치기 버튼을 잃고
        //   전문이 영영 잠기는** 실패가 조용히 살아나기 때문이다(발췌는 3줄을 안 넘길 수
        //   있어 overflow 가 false 가 된다). 판정이 두 곳인 한 두 곳 다 같은 조건을 쓴다.
        var snipped = !!item.textEl && !!item.textEl.grmFullText;
        if (overflow || hasExtra || snipped) { item.moreBtn.hidden = false; } else { item.moreBtn.remove(); }
      });
      revealAndFocusTarget(doc.built, targetId);
    }
    if (typeof requestAnimationFrame === "function") requestAnimationFrame(finalizeDeepLinkDoc);
    setTimeout(finalizeDeepLinkDoc, 120);
  }

  // 첫 검색 응답(rowsReady)과 딥링크 해석(!deepLinkPending) 이 둘 다 끝나야 최종 렌더를
  // 확정한다 — 어느 쪽이 먼저 끝나든(네트워크 순서 무관) 깜빡임 없이 한 번만 렌더한다.
  // finding_id 파라미터가 애초에 없었으면 deepLinkPending 은 시작부터 false 라 이 함수는
  // rowsReady 만 기다리는 기존 흐름과 완전히 동일하게 동작한다(§7 회귀 0).
  // ★render() 를 직접 부른다(goToPage 가 아니다) — 첫 응답이 이미 LAST 에 있으므로
  // goToPage 를 부르면 같은 페이지를 한 번 더 요청하게 된다(왕복 2회).
  function maybeFinishInit() {
    if (!rowsReady || deepLinkPending) return;
    if (deepLinkStatus === "found") {
      renderDeepLinkDoc();
      return;
    }
    if (deepLinkStatus === "notfound") showDeepLinkNotFoundBanner();
    // URL ?page= 가 범위를 넘었으면(옛 북마크 등 — 첫 요청은 pages 를 모른 채 나간다)
    // 마지막 페이지를 다시 요청한다. 그대로 그리면 빈 목록 + 페이저 숨김이라 되돌아갈
    // 길이 없다(goToPage 의 동일 보정과 같은 이유). 아직 "불러오는 중" 상태이므로
    // 중간 깜빡임도 없다.
    if (!LAST.documents.length && LAST.totals.documents > 0 && currentPage > LAST.pages) {
      goToPage(LAST.pages);
      return;
    }
    render();
  }

  // ── [FIND-1 S1] 유사 문구 검색(렉시컬) — findings_similar RPC 소비 ──────────────────────
  // 서버(018)가 공개 게이트·중복 붕괴·정렬을 전부 처리한다 — 클라이언트는 재정렬·재필터를
  // 하지 않는다(계약). 결과는 문서 그룹핑 없이 finding 단위 카드 목록으로, 기존 buildCard()
  // 를 그대로 재사용해 렌더한다(신규 렌더러 금지 — §2).

  // RPC item(finding_id/raw_signal_id/source/agency/published_date/firm_name/category_code/
  // text/score/dup_documents/dup_findings) → buildCard() 가 기대하는 row 모양 최소 어댑터.
  // RPC 의 text 는 원문/국문 구분이 없는 단일 텍스트라 finding_text_ko 에만 채우고
  // finding_text 는 비운다 — appendOrigAndNote() 는 row.finding_text 가 falsy 면 즉시
  // return 이라(파일 상단 §XSS 계약 인접 로직 재확인) "원문 보기" 접기가 조용히 나타나지
  // 않는다(깨진 접기 없음). evidence_level/review_status/cfr_refs/mfds_refs/document_id/
  // confidence/evidence_url 은 RPC 가 반환하지 않으므로 undefined 로 남고, buildCard() 의
  // 기존 방어적 조건부(if (row.xxx))가 각각 조용히 생략한다(카드 깨짐 없음).
  function mapSimilarItemToRow(item) {
    return {
      finding_id: item.finding_id,
      raw_signal_id: item.raw_signal_id,
      source: item.source,
      agency: item.agency,
      published_date: item.published_date,
      firm_name: item.firm_name,
      category_code: item.category_code,
      // 신뢰도 배지 2종(M13 — Evidence 등급/검토 필요 경계)은 목록 모드와 동일하게
      // 유지해야 한다. RPC 가 이 두 서지 필드를 반환하지 않으면 유사검색 결과에서만
      // "검토 필요" 경고가 조용히 사라진다(018 주석의 반환 계약 참조).
      evidence_level: item.evidence_level || "",
      review_status: item.review_status || "",
      // [FDA 483 실사관 표기] buildCard() (이 경로가 렌더하는 카드)는 문서 헤더가 아니라
      // observation 카드라 inspector_names 를 화면에 그리지 않는다 — 이 필드는 현재
      // 시각 효과가 없는 순수 계약 전달(evidence_level/review_status 와 동일한 방어적
      // forward 관례)이다. sanitizeInspectorNames() 로 방어 정제해 undefined/비배열/
      // 오염 원소가 row 에 그대로 새지 않게 한다.
      inspector_names: sanitizeInspectorNames(item.inspector_names),
      finding_text_ko: item.text || "",
      finding_text: "",
    };
  }

  // [S1 중복 배지] dup_findings>1 인 경우에만 "동일 문구 N개 문서"(N=dup_documents) 배지를
  // 카드 헤드에 추가한다 — grm.css 불가침이라 인라인 style 뿐(§4 한글안전: letter-spacing/
  // text-transform/mono 미사용). date 배지(margin-left:auto, 항상 head 끝)보다 앞에 꽂아
  // 우측 끝 고정을 깨지 않는다.
  function appendSimilarDupBadge(card, item) {
    if (!item || !(Number(item.dup_findings) > 1)) return;
    var head = card.querySelector(".fnd-card-head");
    if (!head) return;
    var badge = document.createElement("span");
    badge.style.cssText =
      "display:inline-flex;align-items:center;height:22px;font-size:11.5px;font-weight:600;" +
      "line-height:1;border-radius:var(--rad-s);padding:0 8px;border:1px solid rgba(194,96,63,.22);" +
      "background:var(--coral-tint);color:var(--coral-2)";
    badge.textContent = _t("동일 문구 {n}개 문서", { n: item.dup_documents || 0 });
    var dateBadge = head.querySelector(".fnd-b.date");
    if (dateBadge) head.insertBefore(badge, dateBadge);
    else head.appendChild(badge);
  }

  // [딥링크 연계 §4] PR-0 이 만든 /findings/?finding_id=<id> 공유 링크를 그대로 재사용 —
  // 각 결과 카드에서 해당 finding 이 속한 문서로 이동할 수 있는 착지점. buildCard() 자체는
  // 건드리지 않고(§2 재사용 원칙), actions 푸터에 링크 하나만 추가로 꽂는다.
  function similarItemDeepLinkUrl(id) {
    return location.pathname + "?" + DEEP_LINK_PARAM + "=" + encodeURIComponent(id);
  }

  function appendSimilarDeepLink(card, findingId) {
    if (!findingId) return;
    var actions = card.querySelector(".fnd-actions");
    if (!actions) return;
    var a = document.createElement("a");
    a.className = "fnd-link";
    a.href = similarItemDeepLinkUrl(findingId);
    var icon = document.createElement("i");
    icon.className = "ti ti-file-text";
    icon.setAttribute("aria-hidden", "true");
    a.appendChild(icon);
    a.appendChild(document.createTextNode(_t("해당 문서 보기")));
    actions.insertBefore(a, actions.firstChild);
  }

  function fetchSimilarItems(q, limit) {
    return _fetchT(url.replace(/\/$/, "") + "/rest/v1/rpc/findings_similar", {
      method: "POST",
      headers: { apikey: key, Authorization: "Bearer " + key, "Content-Type": "application/json" },
      body: JSON.stringify({ p_query: q, p_limit: limit }),
    }).then(function (r) {
      if (!r.ok) throw new Error("findings_similar " + r.status);
      return r.json();
    });
  }

  // 결과 렌더 — 문서 그룹핑 없이 finding 단위 카드 목록(서버 정렬 순서 그대로, 재정렬 없음).
  // 대시보드·페이저는 이 모드와 무관하므로 숨긴다(딥링크 단독 렌더(renderDeepLinkDoc)와
  // 동일한 관례).
  function renderSimilarResults(items) {
    showState("none");
    hidePager();
    if (hasDash) dashEl.hidden = true;
    clearResults();
    countEl.textContent = "";
    countEl.appendChild(document.createTextNode(_t("유사 문구 {n}건", { n: items.length.toLocaleString("ko-KR") })));
    var cards = [];
    items.forEach(function (item) {
      var row = mapSimilarItemToRow(item);
      var built = buildCard(row, "");
      appendSimilarDupBadge(built.card, item);
      appendSimilarDeepLink(built.card, item.finding_id);
      cards.push(built.card);
    });
    fillResults(cards);
  }

  // 토글 아이콘/on-상태만 갱신(DOM 재생성 없음) — buildFacetSkeleton() 옵션 갱신 관례와 동형.
  function updateSimilarToggleUI() {
    if (!similarToggleBtn) return;
    similarToggleBtn.setAttribute("aria-pressed", similarMode ? "true" : "false");
    if (similarMode) {
      similarToggleBtn.style.background = "var(--coral-tint)";
      similarToggleBtn.style.borderColor = "rgba(194,96,63,.35)";
      similarToggleBtn.style.color = "var(--coral-2)";
    } else {
      similarToggleBtn.style.background = "var(--canvas)";
      similarToggleBtn.style.borderColor = "var(--line-2)";
      similarToggleBtn.style.color = "var(--body)";
    }
  }

  // 질의 2자 미만이면 목록 모드로(§ 모드 이탈 "질의 삭제"). 그 외엔 RPC 를 호출하고,
  // 실패든 빈 결과든 전부 조용히 goToPage(1)(기존 키워드 검색, 토글 OFF 상태와 동일 동작)
  // 로 폴백한다 — 콘솔 에러 노출도, 사용자에게 보이는 에러 상태도 없다(§5 폴백 계약).
  function runSimilarSearch() {
    var q = state.q.trim();
    currentPage = 1;
    if (q.length < SIMILAR_MIN_QUERY_LEN) {
      goToPage(1);
      return;
    }
    similarFetchToken += 1;
    var myToken = similarFetchToken;
    fetchSimilarItems(q, SIMILAR_LIMIT)
      .then(function (data) {
        if (myToken !== similarFetchToken) return; // 더 최근 토글/입력으로 취소됨
        var items = (data && Array.isArray(data.items)) ? data.items : [];
        if (!items.length) {
          goToPage(1); // 조용한 폴백(§5) — 빈 결과
          return;
        }
        renderSimilarResults(items);
      })
      .catch(function () {
        if (myToken !== similarFetchToken) return;
        goToPage(1); // 조용한 폴백(§5) — RPC 미적용(404)/네트워크 오류 전부 여기로 수렴
      });
  }

  function setSimilarMode(on) {
    if (similarMode === on) return;
    similarMode = on;
    similarFetchToken += 1; // 진행 중이던 이전 모드의 fetch 응답을 무시
    updateSimilarToggleUI();
    if (similarMode) runSimilarSearch();
    else { currentPage = 1; goToPage(1); } // §6 모드 이탈 — 기존 목록 모드로 복귀
  }

  // §6 모드 이탈 — 필터/정렬/페이지 조작 시 유사검색 모드를 끄고 목록 모드로 복귀한다.
  // exitDeepLinkMode() 와 동형 관례(비활성 상태면 즉시 no-op, 회귀 0).
  function exitSimilarMode() {
    if (!similarMode) return;
    similarMode = false;
    similarFetchToken += 1;
    updateSimilarToggleUI();
  }

  // 검색창 옆(sticky 툴바 .fnd-tools 내부) 토글 버튼 — findings.html 템플릿엔 자리가 없어
  // (§ 템플릿 최소 변경 원칙, PR-0 딥링크 배너와 동일 관례) findings.js 가 런타임에 DOM
  // 삽입한다. 명칭은 반드시 "유사 문구 검색"으로 고정한다 — trigram+FTS 렉시컬 매칭일 뿐
  // 뜻을 이해해 찾아주는 방식이 아니므로, 그렇게 오인시키는 다른 표현은 쓰지 않는다.
  function buildSimilarToggle() {
    if (!qInput || !qInput.parentNode || document.getElementById("fnd-similar-toggle")) return;
    var btn = document.createElement("button");
    btn.type = "button";
    btn.id = "fnd-similar-toggle";
    btn.setAttribute("aria-pressed", "false");
    btn.setAttribute("aria-label", _t("유사 문구 검색 켜기/끄기"));
    btn.textContent = _t("유사 문구 검색");
    btn.style.cssText =
      "flex:none;height:34px;padding:0 14px;font:inherit;font-size:12.5px;font-weight:600;" +
      "color:var(--body);background:var(--canvas);border:1.5px solid var(--line-2);" +
      "border-radius:999px;cursor:pointer;white-space:nowrap";
    btn.addEventListener("click", function () {
      exitDeepLinkMode(); // [S1] 유사검색 진입 → 딥링크 모드 종료(자연스러운 모드 전환)
      setSimilarMode(!similarMode);
    });
    qInput.parentNode.insertBefore(btn, countEl || null);
    similarToggleBtn = btn;
  }

  // LAST(가장 최근 서버 응답)만으로 화면 전체를 그린다 — 재필터·재정렬·재집계·슬라이스가
  // 전부 없다(서버가 이미 이 페이지의 문서만 잘라 보냈다).
  function render() {
    buildFacetSkeleton(); // 이번 응답에서 새로 드러난 파셋 값 반영(멱등)
    buildCountrySelect(); // [056] 국가 옵션(LAST.dash.by_country, 멱등) 반영
    renderDash(); // [FIND-1 M7] 현재 결과 집합 기준 대시보드(LAST.dash, 결과 0건이면 hidden)
    refreshFacetUI(); // [M15] 셀렉트 건수 갱신(표준 파세팅)
    refreshCountrySelectUI(); // [056] 국가 셀렉트 건수 갱신
    renderActiveChips(); // [M15] 적용 필터 칩 행 재계산
    renderLangNote();    // [다국어] 원문 언어 공지·해제 줄(영어 트리에만 존재)
    renderTextOnlyNote(); // [#804] 본문 전용 검색 공지·해제 줄(두 트리 공통)
    updateFiltersToggleBadge();

    // totals 는 검색·필터 적용 후 exact 다(추정치가 아니다) — "이상" 접미사 같은 불확실성
    // 표기가 존재할 이유가 없다. pages 도 서버가 같은 모집단에서 계산해 보낸다.
    var totalDocs = LAST.totals.documents;
    var totalFindings = LAST.totals.findings;
    var totalPages = Math.max(1, LAST.pages || 1);
    if (currentPage > totalPages) currentPage = totalPages; // 방어적 클램프(표시용 — goToPage 가 범위 밖 요청을 이미 되돌린다)
    if (currentPage < 1) currentPage = 1;

    // [문서 중심 열람] "전체 N문서 · M지적 · 페이지 X / Y"
    // [총계 하나로 2026-11-12] 실시간 총계가 그려지면 검색창 아래 스냅샷 줄(.fnd-total, 기준일
    // 표기)은 숨긴다 — 같은 화면에 총계가 둘(6,694 vs 6,747)이던 것. 스냅샷 줄은 HTML 에는
    // 남는다(JS 가 안 돌거나 RPC 가 실패한 화면·크롤러의 총계, 영문은 영문 말뭉치 기준).
    var snapTotal = document.querySelector(".fnd-total");
    if (snapTotal) snapTotal.hidden = true;
    countEl.textContent = "";
    countEl.appendChild(document.createTextNode(_t("전체 ")));
    var bDocs = document.createElement("b");
    bDocs.textContent = totalDocs.toLocaleString("ko-KR");
    countEl.appendChild(bDocs);
    countEl.appendChild(document.createTextNode(_t("문서 · ")));
    var bObs = document.createElement("b");
    bObs.textContent = totalFindings.toLocaleString("ko-KR");
    countEl.appendChild(bObs);
    countEl.appendChild(document.createTextNode(_t("지적 · 페이지 ")));
    var bCur = document.createElement("b");
    bCur.textContent = String(currentPage);
    countEl.appendChild(bCur);
    countEl.appendChild(document.createTextNode(" / "));
    var bTotal = document.createElement("b");
    bTotal.textContent = String(totalPages);
    countEl.appendChild(bTotal);

    syncStateToUrl(); // [페이지네이션] ?page= 도 여기서 함께 반영(currentPage 확정 이후)

    clearResults();
    if (!LAST.documents.length) {
      showState("empty");
      hidePager();
      return;
    }
    showState("none");
    var query = state.q.trim().toLowerCase(); // [M10b P1] 하이라이트 검색어(trim+대소문자무시)
    // [12-03] 같은 뜻으로 함께 찾은 표기(서버 needles)도 강조한다 — 띄어 쓴 꼴·붙여 쓴 꼴 둘 다.
    HL_EXTRA = [];
    (Array.isArray(LAST.needles) ? LAST.needles : []).forEach(function (n) {
      n = String(n || "").toLowerCase();
      if (n.length >= 2 && n !== query) HL_EXTRA.push(n);
      if (n.indexOf(" ") !== -1) HL_EXTRA.push(n.replace(/\s+/g, ""));
    });
    if (query && query.indexOf(" ") === -1 && /[가-힣]/.test(query)) HL_EXTRA.push(query);
    var cards = [];
    var built = [];
    // doc.findings = 이 문서에서 **매치된 지적만**(문서 전체가 아니다). 페이지 경계에서
    // 문서가 쪼개지지 않는 것은 서버가 문서 단위로 페이지를 나눈 결과다.
    LAST.documents.forEach(function (doc) {
      var d = buildDocCard(doc.findings, query);
      cards.push(d.card);
      built = built.concat(d.built);
    });
    fillResults(cards);
    renderPager(currentPage, totalPages, false); // moreMayExist=false — 총 페이지가 exact 라 "+" 표기가 성립하지 않는다
    // [M10b P1] "자세히 보기" 버튼 표시 여부 — DOM 삽입 후(레이아웃 확정) 1회 rAF 로 판정.
    // 본문이 3줄을 넘겨 잘렸거나(scrollHeight>clientHeight) 부가 섹션이 있으면 노출,
    // 둘 다 아니면 DOM 에서 제거한다(버튼 없음).
    if (typeof requestAnimationFrame === "function") {
      requestAnimationFrame(function () {
        built.forEach(function (item) {
          var overflow = !!item.textEl && item.textEl.scrollHeight - item.textEl.clientHeight > 1;
          var hasExtra = !!item.extraEl && item.extraEl.childNodes.length > 0;
          // ★[검색어 발췌] 발췌 카드는 **반드시** 버튼을 남긴다. 발췌가 3줄을 안 넘기면
          //   overflow 가 false 가 되어 버튼이 제거되고, 그러면 잘라낸 앞부분으로 돌아갈
          //   길이 영영 사라진다(발췌를 넣어서 전문을 감추는 꼴).
          var snipped = !!item.textEl && !!item.textEl.grmFullText;
          if (overflow || hasExtra || snipped) {
            item.moreBtn.hidden = false;
          } else {
            item.moreBtn.remove();
          }
        });
      });
    }
  }

  function wire() {
    buildSimilarToggle(); // [FIND-1 S1] 검색창 옆 "유사 문구 검색" 토글(런타임 DOM 삽입)
    // [M15] 6개 셀렉트(소스·증거등급·검토상태·카테고리·발행월·정렬 중 정렬 제외 5개)가
    // 전부 SELECT_FACETS 단일 경로로 change 배선된다(칩 그룹 배선 없음).
    SELECT_FACETS.forEach(function (def) {
      var sel = document.getElementById(def[0]);
      if (!sel) return;
      sel.addEventListener("change", function () {
        exitDeepLinkMode(); // [PR-0 딥링크] 필터 조작 → 딥링크 모드 종료(§4)
        exitSimilarMode(); // [FIND-1 S1] 필터 조작 → 유사검색 모드 종료(§6)
        state[def[1]] = sel.value;
        currentPage = 1; // [페이지네이션] 필터 변경 → 1페이지로 리셋
        goToPage(1);
      });
    });
    // [056] 국가 셀렉트 — SELECT_FACETS 밖에서 개별 배선(buildCountrySelect 주석 참조).
    var countrySel = document.getElementById("fnd-f-country");
    if (countrySel) {
      countrySel.addEventListener("change", function () {
        exitDeepLinkMode(); // [PR-0 딥링크] 필터 조작 → 딥링크 모드 종료(§4)
        exitSimilarMode(); // [FIND-1 S1] 필터 조작 → 유사검색 모드 종료(§6)
        state.country = countrySel.value;
        currentPage = 1; // [페이지네이션] 필터 변경 → 1페이지로 리셋
        goToPage(1);
      });
    }
    if (sortSel) {
      sortSel.addEventListener("change", function () {
        exitDeepLinkMode(); // [PR-0 딥링크] 정렬 조작 → 딥링크 모드 종료(§4)
        exitSimilarMode(); // [FIND-1 S1] 정렬 조작 → 유사검색 모드 종료(§6)
        state.sort = sortSel.value;
        currentPage = 1; // [페이지네이션] 정렬 변경 → 1페이지로 리셋
        goToPage(1);
      });
    }
    if (qInput) {
      qInput.addEventListener("input", function () {
        exitDeepLinkMode(); // [PR-0 딥링크] 검색 조작 → 딥링크 모드 종료(§4, 디바운스 전 즉시)
        state.q = qInput.value;
        clearTimeout(debounceTimer);
        debounceTimer = setTimeout(function () {
          // [FIND-1 S1] 유사검색 모드면 RPC 로, 아니면 기존 키워드 검색 목록 모드로.
          if (similarMode) { runSimilarSearch(); return; }
          currentPage = 1; // [페이지네이션] 검색어 변경 → 1페이지로 리셋
          goToPage(1);
          // 250ms — 매 입력이 서버 왕복이라 종전 150ms 보다 길게 잡는다(로컬 배열 필터링
          // 이던 시절의 값이라 그대로 두면 타이핑 중 요청이 과하게 나간다).
        }, 250);
      });
    }
    // [M15] 전체 초기화는 #fnd-reset 버튼이 아니라 적용 필터 칩 행의 "모두 지우기"
    // (renderActiveChips() 가 매 render() 마다 동적으로 만든다) — clearAllFilters() 참조.
    // [FIND-1 M10c] 모바일(≤700px) 필터·정렬 접기 — JS 는 클래스/aria 토글만, 표시/숨김은
    // CSS 미디어쿼리(.fnd-filters.open)가 담당한다.
    if (filtersToggleBtn && filtersEl) {
      filtersToggleBtn.addEventListener("click", function () {
        var open = filtersEl.classList.toggle("open");
        filtersToggleBtn.setAttribute("aria-expanded", open ? "true" : "false");
      });
    }
    // [상세 필터 2026-11-16] 근거 수준·확인 상태는 접힌 둘째 줄 — 버튼으로 펼친다.
    if (advToggleBtn && advEl) {
      advToggleBtn.addEventListener("click", function () {
        setAdvOpen(advEl.hidden);
      });
    }
    // [FIND-1 M10c → 탭 3묶음 2026-11-11 · 대표 승인] 대시보드 세부지표(3블록 그리드)는 화면 폭과
    // 무관하게 기본 접힘 — 첫 화면은 검색창이 먼저다. 셸(findings.html)이 이미 접힌 상태로 오고,
    // 여기서는 버튼 클릭 토글만 단다.
    if (dashToggleBtn && dashGridEl) {
      dashToggleBtn.addEventListener("click", function () {
        var collapsed = dashGridEl.classList.toggle("fnd-dash-grid--collapsed");
        dashToggleBtn.setAttribute("aria-expanded", collapsed ? "false" : "true");
      });
    }
  }

  // findings_search RPC(026/027) — 검색·필터·정렬·페이지네이션·파셋·대시보드의 단일 정본.
  // 인자는 전부 기본값이 있어 생략 가능하지만 명시적으로 전부 싣는다(서버가 클램프·정규화
  // 하므로 클라이언트 검증은 불필요 — 신뢰 경계는 서버다).
  // 응답을 LAST 에 대입하지 않고 그대로 반환한다 — 대입 시점은 호출부가 navToken 세대
  // 검사를 통과시킨 뒤여야 한다(늦게 도착한 옛 응답이 최신 결과를 덮어쓰는 것 방지).
  var SEARCH_ATTEMPT_MS = 9000, SEARCH_TOTAL_MS = 15000, searchDeadline = 0;
  function searchAttemptMs() {
    if (!searchDeadline) searchDeadline = Date.now() + SEARCH_TOTAL_MS;
    return Math.max(2000, Math.min(SEARCH_ATTEMPT_MS, searchDeadline - Date.now()));
  }
  // ── [한국어 검색 품질 2026-12-03 · 대표 확인 "동의어인데 전혀 연관 검색이 진행되지는 않음"] ──
  // 검색어가 있으면 findings_search_ranked(175)를 부른다 — 같은 뜻의 표기(p_alts)를 함께 찾고,
  // 띄어쓰기를 무시하고, 관련도순으로 준다. 같은 뜻의 표기는 통합 검색(/search/, search.js)과
  // **같은 원천** assets/lookup*.json(빌드 파생 — 용어사전 표제어·영문·동의어)에서 고른다.
  // · 용어 일치 규칙도 search.js 와 같다: 공백·기호를 지운 비교에서 표기 하나와 **완전히** 같을 때만.
  //   (부분 일치로 펼치면 '시정'이 '시정 및 예방조치'를 끌고 오는 식으로 엉뚱한 결과가 섞인다.)
  // · 오타("data intergrity"·"validaton")는 결과가 0건일 때만, 사전 낱말과 한두 글자 차이면
  //   고친 말로 한 번 더 찾고 그 사실을 알린다(멀쩡한 낱말을 먼저 바꾸지 않는다).
  // · 검색어가 없을 때·본문 전용(?text=1, 용어 카드의 사례 수와 같은 기준)일 때는 종전
  //   findings_search 그대로다(캐시·건수 계약 유지). 175 가 아직 없으면(404) 종전 함수로 돌아간다.
  var RANKED_OFF = false, LOOKUP_P = null, HL_EXTRA = [], SEARCH_INFO = null;
  function _cmp(s) {   // search.js compact() 와 같은 규칙
    return String(s || "").toLowerCase().normalize("NFC").replace(/[\s\-_·.,()\[\]{}'"\/:;§]+/g, "");
  }
  function loadLookup() {
    if (LOOKUP_P) return LOOKUP_P;
    LOOKUP_P = (typeof fetch === "function" && (assetRoot || root))
      ? fetch(assetRoot + "assets/" + (_isEn ? "lookup.en.json" : "lookup.json"))
          .then(function (r) { return r.ok ? r.json() : null; })
          .then(function (d) { return d && d.schema === "grm-lookup/v1" ? d : null; })
          .catch(function () { return null; })
      : Promise.resolve(null);
    return LOOKUP_P;
  }
  // 표기 하나 → 찾을 꼴들: 그대로 · 괄호 뺀 꼴 · 괄호 안 약어("Out-of-Specification (OOS) Result" → OOS).
  function _forms(name) {
    var out = [name], m = /^(.*?)\s*\(([^()]+)\)\s*(.*)$/.exec(name);
    if (m) {
      out.push((m[1] + " " + m[3]).trim());
      if (m[1].trim()) out.push(m[1].trim());
      m[2].split(/\s*,\s*/).forEach(function (x) { out.push(x); });
    }
    return out.filter(function (x) { return x && _cmp(x).length >= 2; });
  }
  function _termNames(t) {
    return [t.n, t.s].concat(String(t.m || "").split(" | ")).filter(Boolean);
  }
  function _matchTerm(lk, q) {
    var qc = _cmp(q), best = null;
    if (qc.length < 2) return null;
    (lk.terms || []).forEach(function (t) {
      // t.x = 통합 검색과 같이 쓰는 다른 표기(알코아 · APR) — 용어를 알아보는 데만 쓰고 문장을 찾는 말로는 보내지 않는다.
      var names = _termNames(t).concat(t.x ? t.x.split(" | ") : []), hit = false;
      names.forEach(function (n) {
        if (hit) return;
        if (_forms(n).some(function (f) { return _cmp(f) === qc; })) hit = true;
        // '무균공정 모의시험·배지충전' 의 '배지충전'처럼 가운뎃점으로 이어 쓴 표기 — 조각과 **완전히** 같을 때.
        // [12-13] 3글자 이상으로 낮춤: '내독소'(엔도톡신·내독소)·'원자료'(원자료·기초자료)가 표제어 조각인데
        // 4글자 기준에 걸려 같은 뜻 표기를 못 붙였다(내독소 9건 vs 엔도톡신 90건). 2글자는 그대로 막는다 —
        // '시정·예방조치'·'차압·양압'·'방충·방서'처럼 가운뎃점이 '및'인 표기에서 '시정'→CAPA 로 잘못 펼쳐진다.
        else if (n.split("·").some(function (x) { return _cmp(x).length >= 3 && _cmp(x) === qc; })) hit = true;
      });
      if (hit && (!best || (t.c || 0) > (best.c || 0))) best = t;
    });
    return best;
  }
  function expandQuery(lk, q) {
    // 한글 업체명(lookup firm_ko — data/firm_names_ko.json): '화이자' → 'pfizer'. DB 의 해외 업체명은 영문뿐이다.
    var qc0 = _cmp(q);
    var fk = lk && (lk.firm_ko || []).filter(function (r) {
      return (r.k || []).some(function (k) { return _cmp(k) === qc0; });
    })[0];
    if (fk) return (fk.q || []).slice(0, 4);
    var t = lk ? _matchTerm(lk, q) : null;
    if (!t) return [];
    var seen = {}, alts = [];
    _termNames(t).concat(t.q ? [t.q] : []).forEach(function (n) {
      _forms(n).forEach(function (f) {
        // '무균공정·무균조작' 처럼 가운뎃점으로 이어 쓴 표제어는 본문에 그대로 나오지 않는다 —
        // 조각(3글자 이상)으로 찾는다. '함량·역가시험'의 '함량' 같은 두 글자 조각은 너무 넓어 뺀다.
        var parts = f.indexOf("·") >= 0
          ? f.split("·").filter(function (x) { return _cmp(x).length >= 3; })
          : [f];
        parts.forEach(function (p) {
          var k = _cmp(p);
          if (k && !seen[k]) { seen[k] = 1; alts.push(p.trim()); }
        });
      });
    });
    return alts.slice(0, 15);
  }
  // 오타 고치기 — 사전 낱말 = 용어 표기와 업체 이름의 영문 낱말(5자 이상). 한 낱말이라도 고쳐지면
  // 고친 검색어를, 아니면 "" 를 준다. 편집 거리(인접 바꿈 포함) 5~7자는 1, 8자 이상은 2 까지.
  var VOCAB = null;
  function _vocab(lk) {
    if (VOCAB) return VOCAB;
    VOCAB = {};
    var add = function (s) {
      String(s || "").toLowerCase().split(/[^a-z]+/).forEach(function (w) {
        if (w.length >= 5) VOCAB[w] = (VOCAB[w] || 0) + 1;
      });
    };
    (lk.terms || []).forEach(function (t) { _termNames(t).forEach(add); });
    (lk.firms || []).forEach(function (f) { add(f.n); });
    return VOCAB;
  }
  function _dist(a, b, max) {
    if (Math.abs(a.length - b.length) > max) return max + 1;
    var d = [], i, j;
    for (i = 0; i <= a.length; i++) { d[i] = [i]; }
    for (j = 1; j <= b.length; j++) d[0][j] = j;
    for (i = 1; i <= a.length; i++) {
      var rowMin = Infinity;
      for (j = 1; j <= b.length; j++) {
        var c = a.charAt(i - 1) === b.charAt(j - 1) ? 0 : 1;
        var v = Math.min(d[i - 1][j] + 1, d[i][j - 1] + 1, d[i - 1][j - 1] + c);
        if (i > 1 && j > 1 && a.charAt(i - 1) === b.charAt(j - 2) && a.charAt(i - 2) === b.charAt(j - 1)) {
          v = Math.min(v, d[i - 2][j - 2] + 1);
        }
        d[i][j] = v;
        if (v < rowMin) rowMin = v;
      }
      if (rowMin > max) return max + 1;
    }
    return d[a.length][b.length];
  }
  // [12-25] 멀쩡한 낱말은 고치지 않는다 — 문장 50개 점검에서 9문장이 released→release·paint→point·There→thera 로 바뀌었다.
  // 아는 낱말 = 사전 낱말 · 그 낱말의 꼴바꿈(operators·documented·rewritten) · 흔한 영어 낱말.
  var COMMON = " about above after again against almost already although always among another around because been before began being below between beyond both cannot could doing during either enough every found further given having however later least might missing never often other others ought paint place rather right seven several shall should since still their theirs them then there these thing things think third those three through together toward towards under until using water wants where whether which while whole whose within without would write wrong years ";
  function _knownWord(voc, w) {
    if (voc[w] || COMMON.indexOf(" " + w + " ") >= 0) return true;
    var has = function (x) { return x.length >= 4 && !!(voc[x] || (voc[x + "s"] && !/s$/.test(x))); };
    var stems = function (x) {
      var out = [x], m = /^(.+?)(ies|ied)$/.exec(x);
      if (m) out.push(m[1] + "y");
      m = /^(.+?)(ing|ed|es|ers|er|ors|or|ly|s)$/.exec(x);
      if (m) {
        out.push(m[1], m[1] + "e");
        if (/(.)\1$/.test(m[1])) out.push(m[1].slice(0, -1));   // stopped → stop
      }
      return out;
    };
    var bare = w.replace(/^(?:re|un|non|pre|dis|mis)(?=[a-z]{4})/, "");
    return stems(w).concat(bare !== w ? stems(bare) : []).some(has);
  }
  function fixTypos(lk, q) {
    if (!lk) return "";
    var voc = _vocab(lk), changed = 0, unknown = 0;
    var out = q.split(/(\s+)/).map(function (w) {
      var lw = w.toLowerCase();
      if (!/^[a-z]{5,}$/.test(lw) || _knownWord(voc, lw)) return w;
      unknown++;
      var max = lw.length >= 8 ? 2 : 1, best = "", bd = max + 1, bf = 0;
      Object.keys(voc).forEach(function (cand) {
        var dd = _dist(lw, cand, max);
        if (dd < bd || (dd === bd && voc[cand] > bf)) { bd = dd; best = cand; bf = voc[cand]; }
      });
      if (best && bd <= max) { changed++; return best; }
      return w;
    }).join("");
    // 다섯 낱말부터는 문장으로 본다 — 모르는 낱말이 딱 하나일 때만 그 낱말을 오타로 고친다.
    if (q.trim().split(/\s+/).length >= 5 && unknown > 1) return "";
    return changed ? out : "";
  }
  // [12-13] 여러 낱말 검색어가 0건이면 — 낱말을 줄여 **용어사전 표제어·동의어와 완전히 같은** 가장 긴 이어진
  // 부분을 찾는다('컴퓨터 시스템 밸리데이션' → '컴퓨터 시스템', 'IQ OQ PQ' → 'IQ'). 사전에 없는 부분
  // ('데이터'·'수기')으로는 좁히지 않는다 — 엉뚱하게 넓은 결과보다 0건 안내가 낫다. 사례가 1,000건 이상인
  // 넓은 용어('기록' 4,300·'오염'·'밸리데이션')로도 좁히지 않는다('수기 기록' → '기록' 은 상위 10건이 무관했다).
  var NARROW_MAX_CASES = 1000;
  function narrowQuery(lk, q) {
    if (!lk) return "";
    var w = q.trim().split(/\s+/);
    if (w.length < 2) return "";
    for (var len = w.length - 1; len >= 1; len--) {
      var best = null, bestC = -1;
      for (var i = 0; i + len <= w.length; i++) {
        var sub = w.slice(i, i + len).join(" ");
        var t = _matchTerm(lk, sub);
        if (t && (t.c || 0) < NARROW_MAX_CASES && (t.c || 0) > bestC) { best = sub; bestC = t.c || 0; }
      }
      if (best) return best;
    }
    return "";
  }

  function _bareFirm(n) {
    return n.replace(/\(주\)|㈜|주식회사/g, " ").trim() /* i18n-ignore */
      .replace(/(?:[\s,]+(?:incorporated|inc|limited|ltd|llc|corporation|corp|company|co|gmbh|ag|plc|pvt|private)\.?)+$/i, "").trim();
  }
  // [12-25] 0건일 때만 — 문장에 없는 꼴로 적힌 이름을 문장에 있는 꼴로 바꾼다({q, alts}). 통합 검색(search.js)과 같은 규칙.
  // '21CFR211.100' → 211.100 · '부속서 1' → EU GMP Annex 1 · 'Dr Reddys' → Dr. Reddy's … · '셀트리옹' → 셀트리온
  function renameQuery(lk, q) {
    if (!lk) return null;
    var qc = _cmp(q), m = /^(?:21\s*)?cfr\s*(?:part\s*)?(\d{1,4}\.\d+)/i.exec(q.trim());
    if (m) return { q: m[1], alts: [] };
    var doc = (lk.docs || []).filter(function (d) {
      return String(d.m || "").split(" | ").some(function (n) { return _cmp(n) === qc; });
    })[0];
    if (doc) {
      return { q: doc.n, alts: doc.m.split(" | ").filter(function (n) {
        return n !== String(doc.t || "").toLowerCase() && _cmp(n) !== qc && _cmp(n) !== _cmp(doc.n);
      }).slice(0, 15) };
    }
    if (qc.length >= 5) {
      var firm = (lk.firms || []).filter(function (f) { return _cmp(f.n).indexOf(qc) === 0; })
        .sort(function (a, b) { return (b.f || 0) - (a.f || 0); })[0];
      if (firm && _cmp(_bareFirm(firm.n)) !== qc) return { q: _bareFirm(firm.n), alts: [] };
    }
    if (qc.length < 4 || !/^[가-힣]+$/.test(qc)) return null; /* i18n-ignore */
    var qj = qc.normalize("NFD"), best = "", many = false;
    var look = function (n) {
      var c = _cmp(n);
      if (!c || Math.abs(c.length - qc.length) > 1 || _dist(qj, c.normalize("NFD"), 1) !== 1) return;
      if (best && _cmp(best) !== c) many = true;
      best = best || n;
    };
    (lk.terms || []).forEach(function (t) { _termNames(t).forEach(look); });
    (lk.firms || []).forEach(function (f) { look(_bareFirm(f.n)); });
    (lk.firm_ko || []).forEach(function (r) { (r.k || []).forEach(look); });
    return best && !many ? { q: best, alts: [] } : null;   // 비슷한 이름이 둘 이상이면 고르지 않는다
  }

  // [12-29] 끝까지 0건일 때 권할 말 — 사전 용어·업체 이름 가운데 검색어에 들어 있거나(가장 긴 것부터) 표기가 가까운 말.
  // 넓은 말(1,000건 이상)은 권하지 않는다. 지금 켜 둔 거르개까지 넣어 실제로 세어 보고, 0건인 말은 뺀다.
  function suggestCandidates(lk, q) {
    var qc = _cmp(q), w = q.trim().split(/\s+/), seen = {}, out = [];
    if (!lk || qc.length < 2) return out;
    var add = function (word, c, rank, id) {
      var k = id ? "t:" + id : _cmp(word), old = seen[k];   // 같은 용어의 다른 표기는 하나만
      if (!_cmp(word) || _cmp(word) === qc || (c || 0) >= NARROW_MAX_CASES) return;
      if (!old) { out.push(seen[k] = { q: word, c: c || 0, rank: rank }); return; }
      if (rank < old.rank) { old.q = word; old.rank = rank; }
    };
    var firms = (lk.firms || []).map(function (f) { return { n: _bareFirm(f.n), c: f.f }; });
    for (var i = 0; i < w.length; i++) {
      for (var len = 1; len <= w.length - i; len++) {
        var sub = w.slice(i, i + len).join(" "), t = _matchTerm(lk, sub), sc = _cmp(sub);
        if (t) { add(sub, t.c, 100 - sc.length, t.id); continue; }
        firms.forEach(function (f) { if (_cmp(f.n) === sc) add(f.n, f.c, 100 - sc.length); });
      }
    }
    // 표기가 가까운 말은 검색어 전체와 낱말 하나하나로 본다(자모 하나 차이, 긴 말은 둘까지).
    var typed = (w.length > 1 ? [qc].concat(w.map(_cmp)) : [qc]).filter(function (x) { return x.length >= 3; })
      .map(function (x) { var j = x.normalize("NFD"); return { j: j, max: j.length >= 12 ? 2 : 1 }; });
    var near = function (n, c, id) {
      var nc = _cmp(n), nj = nc.normalize("NFD");
      if (nc.length < 3) return;
      if (qc.indexOf(nc) >= 0) { add(n, c, 200 - nc.length, id); return; }   // 붙여 쓴 '세척밸리데이션기준'
      typed.forEach(function (x) {
        var d = _dist(x.j, nj, x.max);
        if (d <= x.max) add(n, c, 300 + d, id);
      });
    };
    (lk.terms || []).forEach(function (t) {
      _termNames(t).forEach(function (n) { if (n.length <= 40) n.split("·").forEach(function (x) { near(x.trim(), t.c, t.id); }); });
    });
    firms.forEach(function (f) { near(f.n, f.c); });
    return out.sort(function (a, b) { return a.rank - b.rank || b.c - a.c; }).slice(0, 6);
  }
  // → Promise [{q, n}] 최대 3개. n = 그 말을 눌렀을 때 나오는 건수. 실패하면 빈 목록.
  function suggestWords(lk, q) {
    var list = suggestCandidates(lk, String(q || "")), got = [];
    if (!list.length || RANKED_OFF || state.text_only) return Promise.resolve([]);
    var next = function (from) {
      var part = list.slice(from, from + 3);
      if (!part.length || got.length >= 3) return Promise.resolve(got.slice(0, 3));
      return Promise.all(part.map(function (x) {
        return fetchRanked(1, x.q, expandQuery(lk, x.q)).then(function (d) { return d.totals.findings || 0; }, function () { return 0; });
      })).then(function (n) {
        part.forEach(function (x, k) {
          if (n[k] > 0 && n[k] < NARROW_MAX_CASES) got.push({ q: x.q, n: n[k] });
        });
        return next(from + 3);
      });
    };
    return next(0).catch(function () { return []; });
  }

  function fetchSearch(page) {
    var q = state.q.trim();
    if (!q || state.text_only || RANKED_OFF) return fetchSearchPlain(page);
    return loadLookup().then(function (lk) {
      var alts = expandQuery(lk, q);
      return fetchRanked(page, q, alts).then(function (d) {
        var named = !d.totals.findings ? renameQuery(lk, q) : null;
        var fixed = named ? named.q : (!d.totals.findings) ? (fixTypos(lk, q) || narrowQuery(lk, q)) : "";
        if (!fixed) { d._info = alts.length ? { alts: alts } : null; return d; }
        var alts2 = named && named.alts.length ? named.alts : expandQuery(lk, fixed);
        return fetchRanked(page, fixed, alts2).then(function (d2) {
          if (!d2.totals.findings) { d._info = null; return d; }   // 바꿔도 0건이면 바꿨다고 알리지 않는다
          d2._info = { fixed: fixed, from: q, alts: alts2 };
          return d2;
        });
      });
    }, function () { return fetchSearchPlain(page); }).catch(function (err) {
      // 175 가 아직 적용 전이면(PostgREST 404 · 함수 없음) 종전 검색으로 — 이번 방문 내내.
      if (err && err.status === 404) { RANKED_OFF = true; return fetchSearchPlain(page); }
      throw err;
    });
  }

  function fetchRanked(page, q, alts) {
    var ctl = typeof AbortController === "function" ? new AbortController() : null;
    var timer = ctl ? setTimeout(function () { ctl.abort(); }, searchAttemptMs()) : null;
    return _fetchT(url.replace(/\/$/, "") + "/rest/v1/rpc/findings_search_ranked", {
      signal: ctl ? ctl.signal : undefined,
      method: "POST",
      headers: { apikey: key, Authorization: "Bearer " + key, "Content-Type": "application/json" },
      body: JSON.stringify({
        p_q: q, p_alts: alts,
        p_source: state.source, p_category: state.category_code, p_month: state.month,
        p_evidence: state.evidence_level, p_review_status: state.review_status, p_agency: state.agency,
        p_sort: state.sort, p_page: page, p_docs_per_page: DOCS_PER_PAGE, p_country: state.country,
        p_orig_lang: state.orig_lang === "en" ? "en" : "", p_text_only: !!state.text_only,
      }),
    }).then(function (r) {
      if (timer) clearTimeout(timer);
      if (!r.ok) {
        var httpErr = new Error("findings_search_ranked " + r.status);
        httpErr.status = r.status;
        throw httpErr;
      }
      return r.json();
    }).then(function (data) {
      if (!data || !Array.isArray(data.documents) || !data.totals) {
        var shapeErr = new Error("findings_search_ranked shape");
        shapeErr.noRetry = true;
        throw shapeErr;
      }
      return data;
    });
  }

  function fetchSearchPlain(page) {
    // [11-15 사용성 점검] 검색어가 있는 질의가 서버에서 20초 가까이 걸린 뒤 끊기는 일이 있었다.
    // 시도마다 9초 상한을 두고 넘으면 끊어 재시도로 넘긴다(재시도 규칙은 retrySearchFrom 그대로).
    var ctl = typeof AbortController === "function" ? new AbortController() : null;
    var timer = ctl ? setTimeout(function () { ctl.abort(); }, searchAttemptMs()) : null;
    return _fetchT(url.replace(/\/$/, "") + "/rest/v1/rpc/findings_search", {
      signal: ctl ? ctl.signal : undefined,
      method: "POST",
      headers: { apikey: key, Authorization: "Bearer " + key, "Content-Type": "application/json" },
      body: JSON.stringify({
        p_q: state.q.trim(),
        p_source: state.source,
        p_category: state.category_code,
        p_month: state.month,
        p_evidence: state.evidence_level,
        p_review_status: state.review_status,
        p_agency: state.agency,
        // 종전 함수는 relevance 를 모른다(최신순으로 클램프) — 명시적으로 최신순을 보낸다
        // (검색어 없는 첫 화면의 캐시 키(086)가 종전과 같아야 미리 계산된 답을 받는다).
        p_sort: state.sort === "relevance" ? "date_desc" : state.sort,
        p_page: page,
        p_docs_per_page: DOCS_PER_PAGE,
        // [056] state.country 는 이미 서버 계약과 같은 값 3종을 그대로 담는다: ''(필터
        // 없음) · 'UNKNOWN'(country_key='' 미확인 버킷, COUNTRY_UNKNOWN_VALUE) · ISO2 코드.
        // 변환 없이 그대로 전달.
        p_country: state.country,
        // [다국어] 'en' = 원문에 한글이 없는 지적만(마이그 074). 그 밖의 값은 '' 로
        // 보내 서버 기본(제한 없음)을 쓴다 — 클라이언트가 새 값을 지어내지 않는다.
        p_orig_lang: state.orig_lang === "en" ? "en" : "",
        // [#804 본문 전용 검색] true 면 매치 대상이 본문(finding_text/finding_text_ko)
        // 뿐이다(082 마이그레이션) — 분류 코드·라벨·document_id 등은 빠진다. 용어사전
        // 사례 링크(?text=1)가 이 모드로 진입해 카드에 적힌 N 과 클릭 결과를 다시 맞춘다.
        p_text_only: !!state.text_only,
      }),
    })
      .then(function (r) {
        if (timer) clearTimeout(timer);
        if (!r.ok) {
          var httpErr = new Error("findings_search " + r.status);
          httpErr.status = r.status;
          throw httpErr;
        }
        return r.json();
      })
      .then(function (data) {
        // 봉투 계약 검증 — 형태가 어긋나면 부분 렌더로 화면을 망가뜨리지 말고 실패로 다룬다.
        if (!data || !Array.isArray(data.documents) || !data.totals) {
          var shapeErr = new Error("findings_search shape");
          shapeErr.noRetry = true;
          throw shapeErr;
        }
        return data;
      });
  }
  // [157 · 2026-11-13 식은 첫 호출 재시도] 오래 쉰 뒤 첫 검색은 DB 페이지가 식어 서버 시간
  // 제한(57014 → HTTP 500)에 걸리는 일이 있다. 같은 질의를 다시 보내면 첫 시도가 데운 페이지를
  // 읽어 대개 1~3초 안에 성공한다(11-12~13 edge 로그: 500 뒤 4초 안팎 재요청 성공). search.js 와
  // 같은 규칙으로 5xx·네트워크 오류만 간격을 두고 두 번 더 시도한다. 4xx·봉투 모양 오류는 즉시 실패.
  // 호출부는 `fetchSearch(page).catch(retrySearch(page))` 로 쓴다(fetchSearch 본문은 1회 호출 그대로).
  function retrySearch(page) {
    return function (err) { return retrySearchFrom(page, err, 0); };
  }

  function retrySearchFrom(page, err, a) {
    var transient = !(err && err.noRetry) && !(err && err.status && err.status < 500);
    // [11-15] 재시도까지 합쳐 15초(SEARCH_TOTAL_MS) 안에 성공·실패를 정한다 — 넘으면 바로 실패 안내.
    if (a >= 2 || !transient || Date.now() + 700 * (a + 1) + 2000 > searchDeadline) return Promise.reject(err);
    return new Promise(function (res) { setTimeout(res, 700 * (a + 1)); })
      .then(function () { return fetchSearch(page); })
      .catch(function (err2) { return retrySearchFrom(page, err2, a + 1); });
  }


  // [페이지 이동] navToken 세대 카운터로 연타(빠른 재클릭)를 방어한다 — 오래된 요청의
  // 응답은 LAST/currentPage/render() 를 건드리지 않고 조용히 버려지므로, 항상 "가장
  // 최근 조작"만 화면에 반영된다.
  // ★진행 중에 이전 결과를 지우지 않는다 — setPagerLoading(true) 로 진행만 알리고, 교체는
  // 응답이 도착한 뒤 render() 가 한 번에 한다(입력할 때마다 목록이 사라졌다 나타나는 깜빡임 방지).
  // [11-15 사용성 점검] 검색이 실패하면 예전엔 이전 목록을 말없이 다시 그렸다 — 검색어를 넣은
  // 사람은 그 목록을 자기 검색 결과로 읽는다. 지금은 결과 위에 한 줄로 알리고 다시 시도하게 한다.
  // 오래 걸릴 때(2.5초~)도 같은 자리에서 진행 중임을 알린다.
  var noticeEl = null, slowTimer = null;
  function searchNotice(kind, retryPage) {
    if (!noticeEl) {
      noticeEl = document.createElement("div");
      noticeEl.id = "fnd-searchmsg";
      noticeEl.className = "fnd-searchmsg";
      noticeEl.setAttribute("role", "status");
      resultsEl.parentNode.insertBefore(noticeEl, resultsEl);
    }
    while (noticeEl.firstChild) noticeEl.removeChild(noticeEl.firstChild);
    noticeEl.hidden = !kind;
    noticeEl.className = "fnd-searchmsg" + (kind === "fail" ? " is-fail" : "");
    if (kind === "info") {
      // [12-03] 무엇을 함께 찾았는지 한 줄로 — 고친 오타 · 같은 뜻의 표기(검색어와 다른 것만, 최대 4개).
      var info = retryPage || {};
      var qc = _cmp(state.q);
      var shown = (info.alts || []).filter(function (a) { return _cmp(a) !== qc; }).slice(0, 4);
      var bits = [];
      if (info.fixed) bits.push(_t("‘{from}’ 결과가 없어 ‘{fixed}’(으)로 찾았습니다.", { from: info.from, fixed: info.fixed }));
      if (shown.length) bits.push(_t("같은 뜻으로 함께 찾은 표기: {terms}", { terms: shown.join(" · ") }));
      if (!bits.length) { noticeEl.hidden = true; return; }
      noticeEl.appendChild(document.createTextNode(bits.join(" ")));
    } else if (kind === "slow") {
      noticeEl.appendChild(document.createTextNode(_t("검색 중입니다. 검색어가 있으면 시간이 조금 걸릴 수 있습니다.")));
    } else if (kind === "fail") {
      noticeEl.appendChild(document.createTextNode(LAST
        ? _t("검색 결과를 가져오지 못했습니다. 아래 목록은 검색어가 반영되지 않은 이전 결과입니다.")
        : _t("검색 결과를 가져오지 못했습니다.")));
      var btn = document.createElement("button");
      btn.type = "button";
      btn.className = "fnd-searchmsg-retry";
      btn.textContent = _t("다시 시도");
      btn.addEventListener("click", function () { goToPage(retryPage); });
      noticeEl.appendChild(btn);
    }
  }

  // [12-29] 고쳐 찾아도 0건이면 '검색 결과가 없습니다.' 아래에 건수가 있는 말을 권한다. 없으면 아무것도 더하지 않는다.
  var offerEl = null;
  function clearOffer() {
    if (offerEl && offerEl.parentNode) offerEl.parentNode.removeChild(offerEl);
    offerEl = null;
  }
  function offerWords(token) {
    var q = state.q.trim();
    if (!q || similarMode) return;
    loadLookup().then(function (lk) { return suggestWords(lk, q); }).then(function (words) {
      if (token !== navToken || similarMode || state.q.trim() !== q || !words.length) return;
      clearOffer();
      offerEl = document.createElement("div");
      offerEl.className = "fnd-offer";
      var head = document.createElement("p");
      head.textContent = _t("비슷한 검색어");
      offerEl.appendChild(head);
      words.forEach(function (w) {
        var btn = document.createElement("button");
        btn.type = "button";
        var name = document.createElement("span");
        name.textContent = w.q;
        btn.appendChild(name);
        btn.appendChild(document.createTextNode(" · " + _t("지적 {n}건", { n: w.n.toLocaleString("ko-KR") })));
        btn.addEventListener("click", function () {
          clearTimeout(debounceTimer);
          state.q = w.q;
          if (qInput) qInput.value = w.q;
          currentPage = 1;
          goToPage(1);
        });
        offerEl.appendChild(btn);
      });
      emptyEl.appendChild(offerEl);
    }).catch(function () {});
  }

  function goToPage(n) {
    var target = Math.max(1, Math.floor(n) || 1);
    navToken += 1;
    var myToken = navToken;
    searchDeadline = Date.now() + SEARCH_TOTAL_MS;
    clearTimeout(slowTimer);
    searchNotice(null);
    slowTimer = setTimeout(function () { if (myToken === navToken) searchNotice("slow"); }, 2500);
    var doScroll = pendingScrollAfterNav;
    pendingScrollAfterNav = false;
    setPagerLoading(true);
    fetchSearch(target)
      .catch(retrySearch(target))
      .then(function (data) {
        if (myToken !== navToken) return; // 더 최근 조작에 의해 취소됨
        clearTimeout(slowTimer);
        searchNotice(null);
        // 범위 밖 페이지(옛 북마크·손으로 고친 ?page= 등): 서버는 빈 documents 를 준다.
        // 그대로 그리면 "결과 없음"에 페이저까지 숨겨져 되돌아갈 길이 사라진다 — 결과가
        // 존재하는데 페이지만 넘친 경우에 한해 마지막 페이지로 1회 되돌린다(재귀 아님:
        // 목표가 pages 라 두 번째 응답은 범위 안이다).
        if (!data.documents.length && data.totals.documents > 0 && target > data.pages) {
          goToPage(data.pages);
          return;
        }
        LAST = data;
        currentPage = target;
        clearOffer();
        render(); // render() 가 pager 를 통째로 재생성하므로 로딩 상태는 자연히 정리된다.
        if (data._info) searchNotice("info", data._info);
        if (!data.totals.findings) offerWords(myToken);
        // [212] 검색어 모으기(켜진 빌드에서만 있다). 조건을 건 결과 건수는 검색어의 건수가 아니라서 싣지 않는다.
        if (window.GRM_TERM && !similarMode) {
          var narrowed = state.text_only || ACTIVE_FILTER_DEFS.some(function (def) { return def[0] !== "q" && !!state[def[0]]; });
          window.GRM_TERM.result(state.q, narrowed ? null : data.totals.findings);
        }
        // [로딩 UX b′] fetch 완료 후 목표 페이지 렌더가 끝나면 결과 목록 상단으로 스크롤한다
        // — 페이지네이션 바 클릭(goToPageFromPager())에서만(doScroll), 필터/검색/정렬 변경발
        // goToPage(1) 리셋은 스크롤하지 않는다. ★실사용자 신고 반영 2건: ①.fnd-tools 가
        // sticky(top:66px)라 단순 scrollIntoView(start)는 결과 상단이 sticky 툴바 밑에
        // 가려지고 상단 페이저는 화면 위로 밀려나 "매번 위로 되돌아가 다음을 눌러야" 했다
        // → 결과 상단을 sticky 툴바 바닥 바로 아래에 정렬(오프셋 보정). ②smooth 애니메이션
        // 은 연타 시 버튼 위치가 흘러다녀 instant(auto)로 교체 — sticky 미니 내비(#fnd-pnav)
        // 와 결합하면 커서를 움직이지 않고 같은 자리에서 연속으로 페이지를 넘길 수 있다.
        if (doScroll && resultsEl) {
          var toolsBar = document.getElementById("fnd-tools");
          var stickyBottom = toolsBar ? toolsBar.getBoundingClientRect().bottom : 0;
          var scrollTarget = window.scrollY + resultsEl.getBoundingClientRect().top - stickyBottom - 10;
          window.scrollTo({ top: Math.max(0, scrollTarget), behavior: "auto" });
        }
      })
      .catch(function () {
        if (myToken !== navToken) return;
        // 이전 결과가 있으면 그대로 두고 조용히 실패한다 — 일시적 네트워크 오류로 사용자가
        // 보던 목록을 통째로 날리지 않는다. render() 재호출은 로딩 표시(setPagerLoading)를
        // 되돌리기 위한 것이다. 그릴 것이 아예 없을 때만 오류 상태로 간다.
        clearTimeout(slowTimer);
        if (!LAST) { showState("none"); searchNotice("fail", target); return; }
        render();
        searchNotice("fail", target);
      });
  }

  // [로딩 UX b] 페이지네이션 바(처음/이전/번호/다음/끝) 전용 진입점 — goToPage() 를 그대로
  // 위임하되, 완료 후 스크롤 플래그만 세팅한다(goToPage() 자체 시그니처는 다른 호출부
  // 다수가 공유하므로 변경하지 않는다).
  function goToPageFromPager(n) {
    exitDeepLinkMode(); // [PR-0 딥링크] 페이지 조작 → 딥링크 모드 종료(§4)
    exitSimilarMode(); // [FIND-1 S1] 페이지 조작 → 유사검색 모드 종료(§6)
    pendingScrollAfterNav = true;
    goToPage(n);
  }

  // [단독 렌더 모드 공통] 페이저 3종을 함께 숨긴다 — 상/하단 페이저 + sticky 미니 내비
  // (#fnd-pnav, PR#231). ★pnav 를 빼먹으면 딥링크·유사검색처럼 "페이지가 없는" 단독
  // 렌더 모드에서 sticky 툴바에 ‹ › 화살표만 덩그러니 남는다(프리뷰 실측으로 발견).
  // 복귀는 render()→renderPager()→updatePnav() 가 상태 기준으로 되살린다.
  function hidePager() {
    if (pagerTopEl) pagerTopEl.hidden = true;
    if (pagerBottomEl) pagerBottomEl.hidden = true;
    if (pnavEl) pnavEl.hidden = true;
  }

  // 페이지 이동 중(네트워크 대기) 버튼을 비활성화한다 — render() 가 뒤이어 pager 를
  // 완전히 새로 그리므로 별도 "재활성화" 처리는 필요 없다. [로딩 UX b] 현재 페이지 pill
  // (.on)이 있으면 그 자리에서 바로 "불러오는 중…"으로 바꿔 보여주고(없으면 — 현재 페이지가
  // "..." 로 축약된 윈도우 밖일 때 — nav 끝에 별도 상태 텍스트를 붙인다), 무반응처럼
  // 보이던 문제를 없앤다.
  function setPagerLoading(loading) {
    // [sticky 미니 내비] 로딩 중 연타 방어 — pnav 도 페이저와 함께 잠근다(해제는
    // 로딩 종료 후 render()→renderPager()→updatePnav() 가 상태 기준으로 되살린다).
    if (loading && pnavPrevBtn) pnavPrevBtn.disabled = true;
    if (loading && pnavNextBtn) pnavNextBtn.disabled = true;
    [pagerTopEl, pagerBottomEl].forEach(function (nav) {
      if (!nav) return;
      nav.setAttribute("aria-busy", loading ? "true" : "false");
      if (loading) {
        Array.prototype.forEach.call(nav.querySelectorAll("button"), function (b) { b.disabled = true; });
        var current = nav.querySelector(".fnd-pager-btn.on");
        if (current) {
          current.textContent = _t("불러오는 중…");
        } else {
          var status = document.createElement("span");
          status.className = "fnd-pager-status";
          status.setAttribute("aria-live", "polite");
          status.textContent = _t("불러오는 중…");
          nav.appendChild(status);
        }
      }
    });
  }

  // "1 … 4 [5] 6 … 20" 식 페이지 윈도우 — 전체 7페이지 이하면 생략 없이 전부, 아니면
  // 처음·끝 고정 + 현재 페이지 좌우 1개씩 + 그 사이는 "..." 로 축약한다.
  function computePageWindow(current, total) {
    if (total <= 7) {
      var all = [];
      for (var i = 1; i <= total; i++) all.push(i);
      return all;
    }
    var items = [1];
    var start = Math.max(2, current - 1);
    var end = Math.min(total - 1, current + 1);
    if (start > 2) items.push("...");
    for (var j = start; j <= end; j++) items.push(j);
    if (end < total - 1) items.push("...");
    items.push(total);
    return items;
  }

  function buildPagerBtn(label, ariaLabel, disabled, onClick) {
    var btn = document.createElement("button");
    btn.type = "button";
    btn.className = "fnd-pager-btn";
    btn.textContent = label;
    btn.setAttribute("aria-label", ariaLabel);
    btn.disabled = !!disabled;
    btn.addEventListener("click", onClick);
    return btn;
  }

  // [문서 단위 페이지네이션] 이전/다음 + 페이지 번호(현재 주변 윈도우) + 처음/끝 점프.
  // moreMayExist 면 마지막(=지금까지 알려진) 페이지 번호에 "+" 를 붙이고(최소 추정 표기)
  // 다음/끝 버튼도 그 지점에서 비활성화하지 않는다 — 항상 열어둬서, 클릭하면 goToPage()
  // 가 필요한 만큼 서버 청크를 이어서 fetch 한다. 상단·하단 두 nav 모두 완전히 동일한
  // 내용을 렌더한다(둘 다 goToPage() 를 공유 — 중복 클릭 방어·로딩 표시가 자동 동기화).
  function renderPager(current, total, moreMayExist) {
    updatePnav(current, total, moreMayExist); // [sticky 미니 내비] 항상 페이저와 동기
    [pagerTopEl, pagerBottomEl].forEach(function (nav) {
      if (!nav) return;
      nav.textContent = "";
      nav.setAttribute("aria-busy", "false");
      if (total <= 1 && !moreMayExist) {
        nav.hidden = true;
        return;
      }
      nav.hidden = false;
      nav.appendChild(buildPagerBtn("«", _t("처음 페이지로 이동"), current === 1, function () { goToPageFromPager(1); }));
      nav.appendChild(buildPagerBtn(_t("‹ 이전"), _t("이전 페이지"), current === 1, function () { goToPageFromPager(current - 1); }));
      computePageWindow(current, total).forEach(function (item) {
        if (item === "...") {
          var gap = document.createElement("span");
          gap.className = "fnd-pager-gap";
          gap.setAttribute("aria-hidden", "true");
          gap.textContent = "…";
          nav.appendChild(gap);
          return;
        }
        var isLastKnown = item === total;
        var label = String(item) + (isLastKnown && moreMayExist ? "+" : "");
        var btn = buildPagerBtn(label, _t("페이지 {n}로 이동", { n: item }), false, function () { goToPageFromPager(item); });
        if (item === current) {
          btn.classList.add("on");
          btn.setAttribute("aria-current", "page");
          btn.disabled = true;
        }
        nav.appendChild(btn);
      });
      var atKnownEnd = current >= total && !moreMayExist;
      nav.appendChild(buildPagerBtn(_t("다음 ›"), _t("다음 페이지"), atKnownEnd, function () { goToPageFromPager(current + 1); }));
      nav.appendChild(buildPagerBtn("»", _t("끝 페이지로 이동"), atKnownEnd, function () { goToPageFromPager(total); }));
    });
  }

  // [공개 범위 투명성] findings_stats RPC(007) — 공개 게이트(006)를 우회해 전량 집계를
  // 반환한다(trends.js 와 동일 계약, 원문 텍스트는 내려주지 않는 안전 계약도 동일). 이
  // 페이지의 공개분(게이트 통과분만)과 이 RPC 의 전량 집계 사이 간극을 사용자에게 정직하게
  // 알리는 것이 목적이다 — 실패해도 독립적으로 조용히 숨김 유지(아래 .catch()).
  // ★이 RPC 는 **커버리지 노트 전용**이다. 파셋·대시보드·총수는 findings_search 가 정본이며
  // (검색·필터가 반영된 값이 필요하다) 여기서 파생시키면 두 진실이 생긴다. 이 노트가
  // findings_search 로 대체되지 않는 이유는 딱 하나 — 비공개분을 포함한 전량(raw_signals
  // 총계 등 findings 밖 정보)은 공개 게이트를 통과하는 findings_search 로는 볼 수 없다.
  // 커버리지 배너 지연 사유 분기 임계 — 격차가 이보다 크면 "다음 날 공개"(일일 유입 가정)
  // 대신 "과거 자료를 순차 공개 중"(대량 백필은 하루로 소진되지 않음). 정상 일일 유입은 소량.
  var _COVERAGE_BACKLOG_GAP = 50;

  function fetchCoverageNote() {
    if (!coverageNoteEl || !coverageTextEl) return;
    _fetchT(url.replace(/\/$/, "") + "/rest/v1/rpc/findings_stats", {
      method: "POST",
      headers: { apikey: key, Authorization: "Bearer " + key, "Content-Type": "application/json" },
      body: "{}",
    })
      .then(function (r) {
        if (!r.ok) throw new Error("findings_stats " + r.status);
        return r.json();
      })
      .then(function (data) {
        var totals = (data && data.totals) || {};
        var pub = Number(totals.public_findings || 0).toLocaleString("ko-KR");
        var total = Number(totals.findings || 0).toLocaleString("ko-KR");
        // [문서 수 병기] totals.documents(010_findings_scope_purity.sql 신규 키)가 있을
        // 때만 "규제 문서 N건 · 지적사항 M건 중 P건 국문 열람 가능"으로 문서-지적 관계를
        // 명시한다. 010 미적용 라이브(undefined)에서는 문서 수 없는 문안을 유지한다(방어적 생략).
        var hasDocs = typeof totals.documents === "number" && !isNaN(totals.documents);
        // [완역 자동 전환] 미번역 잔량이 5건 이하면(번역 3레인 소진 시점 — 잔여는 OCR
        // 완파손 등 번역 불능 원문뿐) 미완료 문안을 완료형으로 스스로 전환한다 — 완역
        // 도달에 맞춘 별도 배포가 필요 없도록 조건을 미리 심어둔 것.
        var gap = Math.max(
          0,
          Number(totals.findings || 0) - Number(totals.public_findings || 0)
        );
        var isComplete = Number(totals.findings || 0) > 0 && gap <= 5;
        // 미완료 지연 사유는 격차 규모에 따라 정직하게 분기한다. 소량(일일 유입 규모)이면
        // 당일 수집분이 다음 날 아침 번역 배치를 기다리는 짧은 구간이라 "다음 날 공개"가
        // 사실이지만, 대량 백필(수백~수천)은 하루로 소진되지 않으므로 "다음 날"이 실태와
        // 어긋난다 — 그때는 "과거 자료를 순차 공개 중"으로 정직하게 알린다. 어느 쪽도 미공개
        // 원문 내용을 단정하지 않는다(VALUE_UNKNOWN 규율 — 사유만, 원문 단정 없음).
        var pendingNote = gap > _COVERAGE_BACKLOG_GAP
          ? _t(" — 과거 수집분을 국문으로 순차 공개하고 있습니다.")
          : _t(" — 신규 수집분은 국문 번역을 거쳐 다음 날 공개됩니다.");
        coverageTextEl.textContent = isComplete
          ? (hasDocs
              ? _t("규제 문서 {docs}건 · 지적사항 {total}건 전체를 국문으로 열람할 수 있습니다.",
                  { docs: Number(totals.documents).toLocaleString("ko-KR"), total: total })
              : _t("전체 {total}건을 국문으로 열람할 수 있습니다.", { total: total }))
          : (hasDocs
              ? _t("규제 문서 {docs}건 · 지적사항 {total}건 중 {pub}건 국문 열람 가능",
                  { docs: Number(totals.documents).toLocaleString("ko-KR"), total: total, pub: pub })
              : _t("지적사항 {total}건 중 {pub}건 국문 열람 가능", { total: total, pub: pub })) +
            pendingNote;
        coverageNoteEl.hidden = false;
      })
      .catch(function () {
        // 조용히 숨김 유지 — 검색 페이지 본기능(검색·필터)과 무관한 독립 폴백.
      });
  }

  showState("loading");
  fetchCoverageNote();
  // [실사관 프로파일 진입] 세션당 1회만 코호트를 받아 캐시(카드마다 재조회 금지) — 다른
  // 초기화 fetch 와 완전히 독립적이라 실패해도 검색 본기능·문서 카드 렌더에 영향 없다.
  fetchInspectorCohort();
  _fetchDocPages(assetRoot);
  _fetchInspDates(assetRoot);
  // [PR-0 딥링크] finding_id 파라미터가 있으면 목록 fetch 와 병렬로 문서 조회를 시작한다 —
  // 어느 쪽이 먼저 끝나든 maybeFinishInit() 이 둘 다 끝난 뒤 한 번만 확정 렌더한다(깜빡임
  // 없음). 파라미터 자체가 없으면 deepLinkPending=false 로 시작해 아래 로직 전체가 기존
  // 동작과 완전히 동일하게(no-op) 흘러간다(§7 회귀 0).
  var requestedFindingId = getDeepLinkParam();
  if (requestedFindingId) {
    deepLinkParam = requestedFindingId;
    deepLinkPending = true;
    resolveDeepLink(requestedFindingId);
  }
  // ★초기화 순서: URL 읽기 → 첫 fetch → 파셋 골격 → 컨트롤 동기화 → 배선 → 확정 렌더.
  // 종전엔 fetch 가 맨 앞이었지만(로드분 위에서 필터링했으므로 URL 상태가 요청과 무관),
  // 이제 state 가 곧 요청 파라미터라 URL 을 **먼저** 읽어야 첫 요청이 옳게 나간다.
  // 파셋 골격은 반대로 서버 응답(LAST.facets)이 있어야 만들 수 있어 fetch 뒤로 간다 —
  // 그래서 readStateFromUrl() 은 파셋 값 검증 의존을 끊었다(해당 함수 주석 참조).
  // 컨트롤 동기화(select.value 대입)는 반드시 골격 **뒤**여야 한다 — <option> 이 없는
  // 값을 대입하면 조용히 무시된다(종전에도 같은 순서였다).
  readStateFromUrl();
  currentPage = readPageFromUrl();
  // [2면 분리 2026-08-27] 발견 허브의 딥링크 착지 스크롤을 제거 — 허브 섹션이
  // 둘러보기 면으로 옮겨져 검색 툴바가 다시 첫 화면에 있다(보정할 거리 소멸).
  navToken += 1;
  var initToken = navToken;
  searchDeadline = Date.now() + SEARCH_TOTAL_MS;
  slowTimer = setTimeout(function () { if (initToken === navToken) searchNotice("slow"); }, 2500);
  fetchSearch(currentPage)
    .catch(retrySearch(currentPage))
    .then(function (data) {
      if (initToken !== navToken) return; // 첫 응답 도착 전에 이미 다른 조작이 앞질렀다
      clearTimeout(slowTimer);
      searchNotice(null);
      LAST = data;
      buildFacetSkeleton();
      buildCountrySelect(); // [056] 국가 옵션 골격 — syncControlsFromState() 보다 먼저(값 대입 전 옵션 존재 필요)
      syncControlsFromState();
      wire();
      rowsReady = true;
      // [PR-0 딥링크] 최종 렌더는 maybeFinishInit() 이 상황에 맞게 부른다(found=문서 카드
      // 단독 렌더, notfound/일반=목록 렌더 — 첫 응답이 이미 LAST 에 있어 재요청 없음).
      maybeFinishInit();
      if (data._info && deepLinkStatus !== "found") searchNotice("info", data._info);
      if (!data.totals.findings && deepLinkStatus !== "found") offerWords(initToken);
    })
    .catch(function () {
      // [PR-0 딥링크] 목록 fetch 가 실패해도 이미 확정된 딥링크 단건 렌더는 덮어쓰지 않는다.
      clearTimeout(slowTimer);
      if (initToken === navToken) searchNotice(null);
      if (deepLinkStatus !== "found") showState("error");
      // ★[첫 응답 실패] syncControlsFromState()·wire() 는 성공 분기에만 있다. 그래서 첫
      //   응답이 실패하면 **URL 의 검색어가 입력창에 들어가지 못한 채** 빈 안내 문구만
      //   남았다 — 용어사전에서 "이 용어로 185건" 을 눌러 온 방문자가 자기가 뭘 찾던
      //   중이었는지조차 화면에서 잃는다(실측 2026-09-21, q=CAPA).
      //   ★실패 원인은 여기서 고치지 않는다(재현 안 됨·간헐). 원인과 무관하게 언제나
      //   옳은 것만 한다: 검색어를 되살리고, 다시 시도할 길을 준다.
      restoreQueryAfterBootFailure();
    });

  // 성공 분기의 syncControlsFromState() 를 부르지 않는다 — 그 함수는 facet 골격(응답
  // 데이터로 세운다)이 있어야 셀렉트에 값을 넣을 수 있다. 실패 시점엔 그 골격이 없다.
  // 그래서 **실패해도 확실히 성립하는 것 하나**, 검색어 입력값만 되돌린다.
  function restoreQueryAfterBootFailure() {
    try {
      var input = document.getElementById("fnd-q");
      if (input && !input.value && state.q) input.value = state.q;
      var box = document.getElementById("fnd-error");
      if (!box || box.querySelector(".fnd-boot-retry")) return;
      var retry = document.createElement("button");
      retry.type = "button";
      retry.className = "fnd-boot-retry";
      retry.textContent = _t("다시 시도");   // en.json 기존 키 재사용(새 문구 없음)
      retry.style.cssText =
        "font:inherit;font-size:12.5px;font-weight:600;color:var(--coral-2);" +
        "background:transparent;border:0;padding:0;margin-left:8px;cursor:pointer;" +
        "text-decoration:underline";
      // 같은 주소를 다시 연다 — 상태가 전부 URL 에 있으므로 재적재가 곧 동일 조건 재시도다.
      retry.addEventListener("click", function () { location.reload(); });
      box.appendChild(retry);
    } catch (e) {}
  }
})();
