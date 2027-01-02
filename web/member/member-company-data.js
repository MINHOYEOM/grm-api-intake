/* 회원 화면의 자료 접점 — 회사·제품·시그널을 부르는 곳은 이 파일 하나다.
   화면(member-company.js)은 GRM_MEMBER_DATA 의 함수만 부르고, 어디서 오는 자료인지 모른다.
   저장 표가 확정되면 GRM_MEMBER_SOURCE 를 채우는 파일(지금은 member-company-sample.js)만 바꾼다.

   GRM_MEMBER_SOURCE 가 갖출 것 — 모두 Promise 를 돌려주고, 실패는 reject 한다.
     onSession(cb)                cb(null | {id, email}) — 로그인 상태가 바뀔 때마다
     searchCompanies(q)           [{id, name, name_en, former[], entps:[{no, name}], total, active, reps[], permits, recalls, actions, certs, cert_kinds[], consigned}]
                                  permits 가 false 면 허가 자료에 없는 업체. 회수·처분을 받았거나(recalls·actions 는 그 건수), 유효한 GMP 적합판정서가 있거나(certs 는 그 수),
                                  사람이 확인한 제조소 명단에 있다(consigned 는 위탁제조업체로 적힌 정상 제품 수, 명단에 없으면 null) (247)
                                  quasi 는 정상 의약외품 수(모르면 null), quasi_on 은 의약외품 판이 끝까지 들어왔는가(그 전에는 지금 문구) (253 뒤 찾기)
                                  former 는 사람이 확인한 옛 이름. 옛 이름으로 찾아도 지금 이름의 줄 하나가 나온다
     getRegistration()            null | {company, registered_at}
     saveRegistration(companyId)  {company, registered_at}
     removeRegistration()
     listProducts(company)        {total, as_of, rows:[허가 줄]}   total 은 식약처가 밝힌 전체 수
     getSites(company)            {certs, sites[], maker} (247 member_firm_sites). 허가 제품이 0개인 회사 화면이 먼저 보일 제조소와 적합판정서
       certs {name, name_en, url, as_of(목록을 받은 날), ok_at, late, listed(이 업체 이름의 판정서 수, 끝난 것 포함), valid, last_ended(끝난 것 가운데 가장 늦은 날)}
         listed 가 0 이면 이 자료에 없는 것이다. 판정서가 없다고 적지 않는다. late 면 목록이 밀렸다.
       sites [{name, addr, certs[{product_kind(원료의약품·완제의약품), scope(판정서의 제형군 그대로, 비면 null), valid_until}]}]   유효한 것만
       maker null | {entp_name, entp_eng_name, former_names[], basis, evidence_url, checked_on, total, firms, items[{item_seq, item_name, entp_name, several}]}
         위탁제조업체로 적힌 정상 제품. several 이면 제조소가 여럿이라 어느 곳에서 만들었는지 모른다. items 는 200줄까지, 전체 수는 total
     searchForeign(q)             [{id "US:<holder_key>", country, name, n_permits, n_other, n_unmarked, n_discontinued, n_tentative, entp_keys[], reps[]}] (249 foreign_firm_find)
                                  foreignPick 이 참인 방식에서만 해외 회사를 찾고 등록한다
     extras(company)              {sites: getSites 의 답|null, foreign|null, missed {sites, foreign}} — 있으면 보이는 것. null 은 없는 것, missed 는 받지 못한 것이다(화면에 '조회 실패').
                                  늦으면 화면을 먼저 보이고 '조회 중'으로 적는다. 뒤에 온 것은 회원이 '보기'를 누르거나 화면을 옮길 때 더한다
       foreign {lists:[{country US·EU, holder(해외 회사를 등록했을 때만), own, status active·discontinued·tentative, as_of, items:[249 foreign_items_for_entp 의 줄]}],
                made:{rx:[], otc:[]}(246 foreign_made_items 의 줄. 라벨에 제조소로 적힌 미국 제품), signals: {total, recall_from, items}|null(확인하지 못함)}
         서버가 confirmed·auto 로 이은 회사만 준다. 국내·미국·EU 의 수는 단위가 달라 더하지 않는다. made 는 전부가 아니라 개수를 적지 않는다.
         signals.items(249) {id, kind fda_recall·fda_483·fda_warning_letter·fda_import_alert, level product·company·site, by ndc·permit·firm_name·site, date, title, firm, holder, permits[], ndcs[],
           products[{name, strengths[]}], class, reason, recall_no, lots(글 한 덩어리), inspected_on, public_findings(공개된 지적 수), cfr_refs[](번호만), site{fei, city, state, country}, alert_no, listed_as_of, url}
         recall_from = 회수를 모으기 시작한 날. 그 전의 회수는 없으므로 '0' 옆에 이 날짜를 적는다.
         signals.checked(250) = {fda_483, fda_warning_letter, fda_recall, fda_import_alert} 각각 {at 시각·날짜(수입경보)·null, late}. 250 을 적용하기 전에는 이 칸이 없다.
     getProduct(seq)              허가 줄 + 상세 칸 + doc_links {ee, ud, nb, ii}
     listQuasi(company)           있으면: {total, synced(끝까지 받은 때, 없으면 null), rows:[의약외품 줄 — 허가 줄과 같은 칸 이름 + class_no·class_name]} (253). 없거나 실패하면 묶음 없이 지금 화면
     listDmf(company)             있으면: {total, rows:[{dmf_no, ingr_name, maker_name, maker_country, reg_date, reg_date_raw}]} 신청인이 이 회사인 원료 등록(253)
     listSignals(company)         {sources:[{name, name_en, ok_at|null, kinds:[own·inspection·term·regs·cases·limit], held}], items:[시그널]}
                                  held = 이 회사에 이어졌으나 공개된 국문이 없어 싣지 않은 회수·처분(kinds inspection 이면 실사) 수. 0 과 가른다
                                  ok_at 이 null 이면 확인 시각이 없는 자료다. 확인한 자료로도, 0 으로도 적지 않는다
                                  kinds = 그 자료로 확인하는 갈래. 없으면 재평가 공고만 term 으로 보고, 나머지 갈래는 확인하지 못한 것으로 보인다
     getNotes() / saveNote(signalId, {status, memo, at})   화면은 부르지 않는다(12-30 '확인함' 뺌). 원천은 두고 표·함수도 그대로
     getAlerts()                  {enabled, lang, last_ok, lost_since, lost_count, reason, lost:[{day, items:[{signal, kind, title, title_en}]}]}
     saveAlerts(on, "ko"|"en")    {enabled, reason}   수신 거부한 주소면 reject 하고 오류에 blocked: true
     reason 은 bounce(반송)·unsubscribed(수신 거부)·null, kind 는 late·due7·due30·due90·new.
   removeRegistration 은 알림 메일과 확인함 기록까지 함께 지운다. saveRegistration(회사 바꾸기)은 지우지 않는다.
   시그널: {id, kind, src, title, summary, published, url, match, asks[], ref, due, due_label, stages[{key, due|null, due_text, track, label}], steps[], refs[]} (글 칸은 _en 짝)
     있으면 보이는 칸(없으면 그 자리가 없다): scope(공고 대상), closed(기관이 원문 공개를 끝낸 날)·closed_by(기관 이름), tag(첨가제 옆 짧은 이름), lines[{text}](제조번호 등), tables[{title, head[{text}], rows[[{text, sub, cut}]], after(할 일 뒤에 놓기)}],
       steps[].sub, refs[].kr(국내 자료)·note·consult{from, until}(EMA 초안 지침의 의견 받는 날짜. 회사의 기한이 아니라 due·stages 에 넣지 않는다), match.form(제형. 회수는 제형까지 맞춘다, 제제총칙의 이름. 모르는 이름이면 제형으로 빼지 않는다), title_short(한 건 화면 제목), match.en {국문 성분: 영문}, asks[].listed·mark·column·swap(등급 줄과 표의 이름), options[].swap(대체 등급).
     회사 단위 처분: kind_code(recall·action)와 reach 배열(firm 회사 전체·gmp_cert 적합판정·dosage_form 제형 전체), forms 배열(제형 이름). 하나라도 있으면 회사 단위이고, 모르는 코드는 화면에 적지 않는다. summary 는 문서 화면과 같은 글이라 길거나 여러 줄일 수 있다. 이어진 제품이 없어도 회수·처분 맨 앞에 보인다.
     등록 회사 제조소의 GMP 실사: kind_code inspection. inspected_on(실사일)·site(제조소)·observations(지적 수, 모르면 null)·document_id(문서 화면을 찾는 이름). 제품에 잇지 않고, 글은 원문 차례가 아니어서 싣지 않는다.
     reach 의 unlisted_item 는 등록 회사의 회수·처분인데 제품을 허가 목록에서 찾지 못했다는 뜻이고(표기가 달라 못 찾은 것도 있다) 회사 단위가 아니다. unlisted_items 배열(원문 제품명)을 그대로 보이고 제품 화면으로 잇지 않는다.
     제품과 잇지 못한 시그널은 버리지 않고 그 갈래를 확인하지 못한 것으로 적는다. 성분 이름으로 견줘 걸리지 않은 것만 해당 없음으로 뺀다.
     url 이 없는 시그널은 보이지 않고, 그 갈래는 확인하지 못한 것으로 적는다. closed 가 있으면 url 대신 끝난 날을 보인다.
     ref 는 다른 회사 사례라는 뜻이다. unlinked 는 공고 대상 가운데 제품과 잇지 못한 줄 수(0 이면 칸이 없다).
     다른 회사 회수(236, kind_code case): 한 줄 = 주성분 조합 + 제형. match.case_seqs(성분·제형이 같은 등록 회사 제품)에만 잇는다 — 성분 이름으로 다시 견주지 않는다.
     case_count(회수 수)·case_firms(업체 수)·cases[{title, published, url}](원문, 최근 것부터). title·summary·url 은 가장 최근 회수의 것.
     회사 단위 reach 에 clinical(임상시험)·narcotic(마약류)도 온다(236). 제품에 잇지 않는다.
     reach 의 unplaced(248)는 이 회사가 받은 회수·처분인데 제품에 잇지 못했다는 뜻(예: 처분문이 "붙임 참조"), api 는 원료의약품 처분. 둘 다 회사 전체 처분이 아니다. 이름을 지어내지 않는다.
     위탁 제조소가 받은 처분(238, consign true): match.seqs 는 그 제조소에 맡긴 제품, several 은 그 가운데 제조소가 여럿인 제품. 어느 제조소에서 만들었는지는 자료에 없다.
       허가 자료는 지금 것뿐이라 처분 때의 위탁 관계와 다를 수 있다. 화면에 생산이 멈춘다고 적지 않는다.
     기한 묶음의 만료 예정(238): kind_code cert(자기 GMP 적합판정서 — 제품에 잇지 않고 site 에 업체·제조소)와 reexam(재심사 종료). 공고가 아니라 published 가 없다.
     품목허가 갱신(245, id mfds-renew:<날짜>): kind_code renewal, 의약품 품목 유효기간 정보의 갱신 신청 기한. published 가 없다.
     유럽 EMA 니트로사민 허용량 표(239, kind_code limit): 한 줄 = EMA 가 표에 올린 날. match.limit_seqs(성분이 같은 정상 제품), via {품목기준코드: [허가 자료의 주성분 영문명]}, tables 에 EMA 값 그대로.
       성분이 같다는 것까지만 말한다. 국내 의무나 이 제품의 불순물로 읽히는 말을 붙이지 않는다. refs 첫 줄이 EMA 출처 표기다(재사용 조건).
     유럽 EMA 안전성 신호 권고(242, kind_code limit, id ema-signal:…): 한 줄 = 권고 한 건. 모양은 239 와 같다. 국내 허가사항에 들어 있는지는 자료에 없어 적지 않는다.
     영국 MHRA 안전성 안내(243, kind_code limit, id mhra:…): 한 줄 = 사람이 확인한 글 한 건. 같은 권고가 EMA 줄에 있으면 줄 대신 그 줄의 refs 에 더해진다. refs 의 이용 조건 문구(OGL)를 빼지 않는다.
     GMP 고시(244, kind_code gmp_notice, id gmp:…): 제품이 아니라 제조소에 잇는다. sites[{site, scope}] 는 등록 회사 자신의 유효한 적합판정서 — 제조소와 판정서에 적힌 제형 그대로.
       in_force(기관이 낸 글에 적힌 시행일)는 목록의 날짜와 차례에만 쓴다. 기한이 아니라 due·stages 에 넣지 않고 남은 날수도 세지 않는다. in_force_text 가 무엇의 날짜이고 어디에 적혔는지다.
       어느 공정을 쓰는지는 자료에 없다. 해당한다거나 무엇을 하라는 말을 붙이지 않는다.
     약전 각조(241, id kp:…): 237 과 같은 auto 줄이다. 허가 자료의 원료 규격이 KP 이고 성분명이 각조 이름과 같은 정상 제품만. 시행일은 표 안에만 있고 기한이 아니다.
       tables 의 칸에 seqs(품목기준코드)가 있으면 그 칸에 제품 이름을 적는다. clauses {title, lines[]} 는 부칙 원문이다.
     원천 줄의 late 가 있으면(한 달이나 한 주에 한 번 받는 자료) 시각이 아니라 그 값으로 밀림을 가르고, 화면의 확인 시각 셈에 넣지 않는다.
     stages 의 due 가 null 이면 공고에 날짜가 없는 단계다. asks 는 회원에게 묻지 않는다 — 갈래 이름과 공지에 적힌 등급을 읽는 데만 쓴다.
   저장: 회원이 남기는 것은 회사 등록, 알림 메일 켬·끔뿐이다(12-30 시그널의 '확인함'은 화면에서 뺐다).
   회사는 한 회사가 가진 업체번호를 모두 묶은 단위다(번호가 둘이면 entps 도 둘, 제품은 둘을 합친다).
   허가 줄의 칸 이름은 저장 표 mfds_permit_item 과 같다.
     목록: item_seq item_name item_eng_name entp_name entp_no cancel_name cancel_date item_permit_date change_date
           etc_otc make_material_flag permit_kind main_ingr_raw main_ingr_eng ingr_raw
     상세: 위 칸 + material_raw chart storage_method valid_term pack_unit cnsgn_manuf change_history_raw
           validity {valid_until valid_until_raw renew_due renew_due_raw seen_on}(245, 끝까지 받은 마지막 판에 없으면 null)
     doc_links.ii(첨부문서)는 열리는 것을 확인한 제품에만 넣는다. 식약처 칸에 주소가 있어도 404 인 제품이 있다.
   회원이 남긴 것은 계정마다 따로 저장한다. 주소창·통계·오류 기록에 이름을 남기지 않는다.
   local 이 true 인 GRM_MEMBER_SOURCE(member-company-local.js)는 회사 등록·확인함을 브라우저에만 두고 getAlerts·saveAlerts 를 갖추지 않는다. */
(function (root) {
  "use strict";
  var TIMEOUT_MS = 30000, EXTRA_MS = 6000;   // EXTRA_MS = 해외 제품·제조소를 기다리는 동안. 넘으면 화면을 먼저 보이고 조회 중으로 적는다
  var STALE_MS = 36 * 3600 * 1000;   // 허가 자료는 하루 한 번 받는다 — 예약이 늦는 날을 멈춤으로 보지 않게 여유를 둔다

  function clean(s) { return String(s == null ? "" : s).replace(/[\s\u3000]+/g, " ").trim(); }

  // 회사 이름 비교 — 법인꼴·띄어쓰기·기호·대소문자를 뗀다.
  function companyKey(s) {
    return clean(s).normalize("NFKC").toLowerCase()
      .replace(/\(주\)|\(유\)|주식회사|유한책임회사|유한회사/g, "")
      .replace(/\b(co|company|ltd|limited|inc|incorporated|corp|corporation|llc)\b\.?/g, "")
      .replace(/[^0-9a-z가-힣]/g, "");
  }
  // 성분 이름 비교 — 글자 포함이 아니라 완전 일치로만 쓴다(이름이 더 긴 다른 성분이 섞이지 않게).
  // 시그널마다 품목 수백 개와 견주므로 같은 이름은 한 번만 다듬는다.
  var keys = new Map();
  function ingrKey(s) {
    var k = keys.get(s);
    if (k === undefined) keys.set(s, k = clean(s).normalize("NFKC").toLowerCase().replace(/[\s·\-]/g, ""));
    return k;
  }

  function ymd(s) {
    var m = /^(\d{4})-?(\d{2})-?(\d{2})/.exec(clean(s));
    return m ? m[1] + "-" + m[2] + "-" + m[3] : "";
  }
  // "[M007131]정제수|[M040043]글리세린" → [{code, name}]. 같은 이름은 코드가 달라도 한 번만 보인다.
  function parseIngr(s) {
    var seen = {}, out = [];
    clean(s).split("|").forEach(function (part) {
      var m = /^\s*(?:\[([^\]]*)\])?\s*(.+)$/.exec(part);
      if (!m) return;
      var name = clean(m[2]), k = ingrKey(name);
      if (!k) return;
      if (seen[k]) { if (m[1] && seen[k].codes.indexOf(m[1]) < 0) seen[k].codes.push(m[1]); return; }
      seen[k] = { name: name, codes: m[1] ? [m[1]] : [] };
      out.push(seen[k]);
    });
    return out;
  }
  // "총량 : …|성분명 : …|분량 : …|단위 : …|규격 : …;총량 : …" → 주성분 줄
  function parseMaterial(s) {
    return clean(s).split(";").map(function (row) {
      var o = {};
      row.split("|").forEach(function (kv) {
        var i = kv.indexOf(":");
        if (i > 0) o[clean(kv.slice(0, i))] = clean(kv.slice(i + 1));
      });
      return { name: o["성분명"] || "", amount: clean((o["분량"] || "") + (o["단위"] || "")),
        per: (o["총량"] || "").replace(/\s*중$/, ""), spec: o["규격"] || "" };
    }).filter(function (m) { return m.name; });
  }
  function parseHistory(s) {
    // 변경 이름 안에도 빗금이 있을 수 있어 날짜 뒤의 빗금에서만 나눈다(뒤돌아보기는 옛 사파리에서 파일 전체를 멈춘다).
    return clean(s).replace(/(\d{4}-\d{2}-\d{2})\//g, "$1\n").split("\n").map(function (x) {
      var m = /^(.*),\s*(\d{4}-\d{2}-\d{2})$/.exec(x);
      return m ? { what: clean(m[1]), date: m[2] } : null;
    }).filter(Boolean);
  }
  function status(name) {
    var n = clean(name);
    if (n === "정상") return "active";
    if (n === "유효기간만료") return "expired";
    if (/취하|취소|폐업/.test(n)) return "withdrawn";
    return "unknown";   // 모르는 말은 정상으로 보지 않고 원문 그대로 보인다
  }

  // 제형 — 허가 자료에 따로 온 칸이 없어 제품명 끝의 제형 말로만 안다. 모르면 null 이고, 짐작하지 않는다.
  // 이름은 대한민국약전 제제총칙을 따른다. 위에서부터 먼저 맞는 것을 쓴다. 이름이 빈 줄은 뜻이 갈려 모르는 제형으로 두는 말이다
  // (수액 = 주사제·렌즈용 식염수액, 스프레이 = 구강·외용·코, 소프트겔 = 연질캡슐). '질정'은 도네페질정 같은 먹는 정제와 갈려 정제로 둔다.
  // 세기 도구 mfds_signal_volume.py 가 같은 표를 쓴다 — 바꾸면 함께 바꾼다.
  var DOSE = [
    ["흡입[가-힣]*", "흡입제", "Inhalation"],
    ["점안[가-힣]*겔", "", ""],
    ["점안[가-힣]*", "점안제", "Eye drops"],
    ["안연고", "안연고제", "Eye ointment"],
    ["점이[가-힣]*", "점이제", "Ear drops"],
    ["(?:나잘|비강)[가-힣]*(?:연고|크림|겔)", "", ""],
    ["점비[가-힣]*|(?:나잘|비강)[가-힣]*(?:스프레이|분무)액?|(?:나잘|비강)액", "점비제", "Nasal preparation"],
    ["투석[가-힣]*", "투석제", "Dialysis solution"],
    ["관류[가-힣]*", "관류제", "Irrigation"],
    ["관장액?", "관장제", "Enema"],
    ["외용[가-힣]*에어로[솔졸]", "에어로솔제", "Topical aerosol"],
    ["스프레이액?|에어로[솔졸]|수액|유액|소프트겔", "", ""],
    ["현탁액", "현탁제", "Suspension"],
    ["시럽", "시럽제", "Syrup"],
    ["엘릭서", "엘릭서제", "Elixir"],
    ["주사액|주사|주|프리필드[가-힣]*", "주사제", "Injection"],
    ["캡슐|캅셀|캅슐", "캡슐제", "Capsule"],
    ["연고", "연고제", "Ointment"],
    ["크림", "크림제", "Cream"],
    ["로션", "로션제", "Lotion"],
    ["리니멘트", "리니멘트제", "Liniment"],
    ["겔", "겔제", "Gel"],
    ["과립", "과립제", "Granules"],
    ["엑스산|외용산|산제", "산제", "Powder"],
    ["유동엑스", "유동엑스제", "Fluid extract"],
    ["연조엑스|건조엑스", "엑스제", "Extract"],
    ["팅크|틴크", "틴크제", "Tincture"],
    ["환", "환제", "Pill"],
    ["트로키", "트로키제", "Lozenge"],
    ["껌", "껌제", "Gum"],
    ["구강[가-힣]*필름", "구강용해필름", "Orodispersible film"],
    ["좌제|좌약", "좌제", "Suppository"],
    ["패취|패치|첩부제|플라스타|플라스터|카타플라스마", "첩부제", "Patch"],
    ["정", "정제", "Tablet"],
    ["액", "액제", "Solution"]
  ].map(function (d) { return { re: new RegExp("(?:" + d[0] + ")(?=[\\d\\s]|$)"), ko: d[1], en: d[2] }; });
  function dose(name) {
    var n = clean(name).normalize("NFKC").replace(/\([^()]*\)/g, " ").trim(), d = DOSE.filter(function (x) { return x.re.test(n); })[0];
    return d && d.ko ? { ko: d.ko, en: d.en } : null;
  }
  // 회수·처분에 적힌 제형 이름을 위 표의 이름으로 — 제품명만으로는 가르지 못하는 갈래는 넓은 쪽으로 모은다.
  // 표에 없는 이름이면 빈 글이고, 그때는 제형으로 제품을 빼지 않는다.
  var FORM = { "외용액제": "액제", "내용액제": "액제", "경구용액제": "액제", "구강용액제": "액제", "가글제": "액제", "경질캡슐제": "캡슐제", "연질캡슐제": "캡슐제", "건조시럽제": "시럽제", "시럽용제": "시럽제",
    "카타플라스마제": "첩부제", "경피흡수제": "첩부제", "패취제": "첩부제", "패치제": "첩부제", "경고제": "첩부제", "점안액": "점안제", "점안현탁제": "점안제", "점비액제": "점비제", "점비분말제": "점비제",
    "흡입분말제": "흡입제", "흡입액제": "흡입제", "흡입에어로솔제": "흡입제", "복막투석제": "투석제", "혈액투석제": "투석제", "외용산제": "산제", "외용에어로솔제": "에어로솔제", "질용좌제": "좌제",
    "동결건조주사제": "주사제", "분말주사제": "주사제", "수액제": "주사제", "연조엑스제": "엑스제", "건조엑스제": "엑스제", "팅크제": "틴크제" };
  function formName(text) {
    var t = clean(text).normalize("NFKC").replace(/\s/g, "");
    return FORM.hasOwnProperty(t) ? FORM[t] : DOSE.some(function (d) { return d.ko && d.ko === t; }) ? t : "";
  }
  function product(r) {
    var ex = parseIngr(r.ingr_raw);
    return {
      seq: clean(r.item_seq), name: clean(r.item_name), name_en: clean(r.item_eng_name),
      entp_no: clean(r.entp_no), entp: clean(r.entp_name),
      actives: parseIngr(r.main_ingr_raw),
      actives_en: clean(r.main_ingr_eng).split("/").map(clean).filter(Boolean),
      excipients: ex, excipients_known: ex.length > 0,
      status: status(r.cancel_name), status_raw: clean(r.cancel_name), ended: ymd(r.cancel_date),
      otc: clean(r.etc_otc), form: clean(r.make_material_flag), permit_kind: clean(r.permit_kind),
      // 수출용은 따로 온 칸이 없고 제품명 안의 표기로만 안다.
      dose: dose(r.item_name),
      exported: /수출용/.test(clean(r.item_name)),
      permit_date: ymd(r.item_permit_date), change_date: ymd(r.change_date)
    };
  }
  function detail(r) {
    var p = product(r);
    p.materials = parseMaterial(r.material_raw);
    p.chart = clean(r.chart); p.storage = clean(r.storage_method); p.valid_term = clean(r.valid_term);
    p.pack = clean(r.pack_unit); p.contract = clean(r.cnsgn_manuf);
    // 245 품목허가 유효기간·갱신 신청 기한 — 자료에 적힌 값 그대로. 날짜로 읽히지 않으면 원문 글자
    var vd = r.validity || {};
    p.licence_until = ymd(vd.valid_until) || clean(vd.valid_until_raw);
    p.renew_due = ymd(vd.renew_due) || clean(vd.renew_due_raw);
    p.history = parseHistory(r.change_history_raw);
    // 원문은 식약처 PDF 로만 잇는다. 다른 주소가 섞여 오면 버린다.
    p.docs = {};
    ["ee", "ud", "nb", "ii"].forEach(function (k) {
      var u = clean((r.doc_links || {})[k]);
      if (/^https:\/\/nedrug\.mfds\.go\.kr\//.test(u)) p.docs[k] = u;
    });
    p.url = /^\d+$/.test(p.seq) ? "https://nedrug.mfds.go.kr/pbp/CCBBB01/getItemDetail?itemSeq=" + p.seq : "";
    return p;
  }

  // ── 이어진 까닭 — 회원에게 묻지 않는다. 허가 자료와 공고에 적힌 사실만 남기고 해당 여부를 판정하지 않는다.
  //   field: product(품목기준코드) · name(제품명과 업체명) · active · excipient · blank(첨가제 칸이 비어 모름). 걸리는 데가 없으면 null.
  // 시그널의 match: seqs(품목기준코드), check_seqs(제품명·업체명으로 맞춘 품목), actives·excipients(이름 완전 일치), codes(성분 코드),
  //   families [{stems, ask}] — 이름 앞부분이 같고 뒤가 등급 표기뿐인 것. ask 질문의 선택지 중 hit 인 것이 공지에 적힌 등급이다.
  function graded(name, fam) {
    var k = ingrKey(name).replace(/[()\[\]]/g, ""), best = "";
    fam.stems.forEach(function (s) { s = ingrKey(s); if (k.indexOf(s) === 0 && s.length > best.length) best = s; });
    if (!best) return null;
    var rest = k.slice(best.length);
    return /^(타입|type)?[0-9a-z]*$/.test(rest) ? { grade: rest } : null;
  }
  function judge(sig, p) {
    var m = sig.match || {}, hits = [], field = "", listed = false, bare = false, swap = "";
    // 다른 회사 회수(236) — 서버가 성분 조합·제형으로 고른 제품만
    if (sig.kind_code === "case") return (m.case_seqs || []).indexOf(p.seq) >= 0 ? { seq: p.seq, field: "product", text: p.name, names: [] } : null;
    if (sig.kind_code === "limit") return (m.limit_seqs || []).indexOf(p.seq) >= 0 ? { seq: p.seq, field: "active", text: ((sig.via || {})[p.seq] || []).join(", "), names: [] } : null;
    if ((m.seqs || []).indexOf(p.seq) >= 0) {
      // 저절로 이은 공고(237) — via 는 원문과 허가 자료에 함께 적힌 성분 이름. 회수·처분이 아니다.
      // via_role 이 note 면 공고 표의 비고(대조약 취소 등)다. 성분이 아니라 그 제품 옆에 원문 그대로 적는다.
      var note = sig.via_role === "note" && (sig.via || {})[p.seq], via = !note && (sig.via || {})[p.seq];
      return { seq: p.seq, field: via ? sig.via_role : "product", text: via ? via.join(", ") : p.name, names: via || [], own: !sig.stages && !sig.ref && !sig.auto, note: note ? note.join(", ") : "" };
    }
    if ((m.check_seqs || []).indexOf(p.seq) >= 0) return { seq: p.seq, field: "name", text: p.name, names: [] };
    // 정제 회수를 시럽에 잇지 않는다. 제형을 모르는 제품은 빼지 않고, 화면이 '주성분이 같은 제품'으로만 적는다.
    var form = formName(m.form);
    if (form && p.dose && p.dose.ko !== form) return null;
    [["active", p.actives, m.actives], ["excipient", p.excipients, m.excipients]].forEach(function (x) {
      var names = (x[2] || []).map(ingrKey), fams = x[0] === "excipient" ? m.families || [] : [];
      if (!x[2] && !fams.length) return;
      x[1].forEach(function (i) {
        var on = names.indexOf(ingrKey(i.name)) >= 0 || i.codes.some(function (c) { return (m.codes || []).indexOf(c) >= 0; });
        fams.forEach(function (f) {
          var g = graded(i.name, f), q = (sig.asks || []).filter(function (a) { return a.id === f.ask; })[0];
          if (!g) return;
          on = true;
          if (!g.grade) bare = true;
          else (q ? q.options : []).forEach(function (o) { if (o.hit && o.v.toLowerCase() === g.grade) { listed = true; swap = swap || o.swap || ""; } });
        });
        if (on) { hits.push(i.name); field = field || x[0]; }
      });
    });
    // 첨가제 칸이 빈 제품은 안 쓰는 것이 아니라 모르는 것이다.
    if (!hits.length) return (m.excipients || m.families) && !p.excipients_known ? { seq: p.seq, field: "blank", text: "", names: [] } : null;
    return { seq: p.seq, field: field, text: hits.join(", "), names: hits, grade: listed ? "listed" : bare ? "blank" : "", swap: swap };
  }
  function kstToday() { return new Date(Date.now() + 9 * 3600000).toISOString().slice(0, 10); }
  // 시그널 하나의 기한표 — 메일이 쓰는 mfds_reeval.deadlines 와 같은 규칙이다. 두 쪽을 한 시험 자료로 견준다.
  //   갈래마다 날짜가 달라도 하나로 고르지 않고 모두 준다. passed 는 날짜 사실(due < today)만 뜻한다 — 냈는지는 모른다.
  function deadlines(sig, today) {
    var list = sig.stages && sig.stages.length ? sig.stages : sig.due ? [{ key: "due", due: sig.due, label: sig.due_label, label_en: sig.due_label_en }] : [];
    var names = {}, by = {}, tracks = [], or = function (v) { return v == null ? null : v; };
    (sig.asks || []).forEach(function (a) { if (a.id === "track") (a.options || []).forEach(function (o) { names[o.v] = o; }); });
    list.forEach(function (x) {
      var t = or(x.track), k = "t|" + t, o = names[t] || {};
      if (!by[k]) tracks.push(by[k] = { track: t, label: or(o.ko), label_en: or(o.en), stages: [] });
      var row = { key: x.key, label: or(x.label), label_en: or(x.label_en), due: x.due || null, passed: x.due ? x.due < today : null };
      if (x.due_text) { row.due_text = x.due_text; row.due_text_en = or(x.due_text_en); }
      by[k].stages.push(row);
    });
    var next = list.map(function (x) { return x.due; }).filter(function (d) { return d && d >= today; }).sort()[0] || null;
    return { next_due: next, next: list.filter(function (x) { return next && x.due === next; }).map(function (x) { return { track: or(x.track), key: x.key }; }), tracks: tracks };
  }

  // 회사 단위 처분의 제목 "[행정처분] 처분 이름(시작 ~ 끝) — 업체명" 을 처분 이름과 기간으로 가른다.
  // 화면에서만 줄인다. 꼴이 조금이라도 다르거나 업체명이 등록 회사와 다르면 null — 제목을 그대로 보인다.
  function brief(title, company) {
    var d = "(\\d{4})\\. ?(\\d{1,2})\\. ?(\\d{1,2})\\.", m = new RegExp("^\\[행정처분\\] (?:[○￮] ?)?([가-힣一-龥0-9 ()]{2,40}?) ?\\(" + d + " ?~ ?" + d + "\\) — ([^—]+)$").exec(clean(title));
    if (!m || !company || companyKey(m[8]) !== companyKey(company.name)) return null;
    var on = function (i) { return m[i] + "-" + ("0" + m[i + 1]).slice(-2) + "-" + ("0" + m[i + 2]).slice(-2); };
    return { name: m[1], from: on(2), to: on(5) };
  }

  // 회수·처분을 받은 업체 — 식약처 제목은 모두 " — 업체명" 으로 끝난다. 확인 필요이거나 등록 회사와 다른 업체일 때 화면에 따로 적는다.
  function target(v, company) {
    var m = !v.own || !/^(recall|action)$/.test(v.kind_code || "") ? null : / — ([^—]+)$/.exec(clean(v.title)), k = m && companyKey(m[1]);
    if (!m) return "";
    var mine = [company.name].concat(company.former || [], (company.entps || []).map(function (e) { return e.name; })).map(companyKey).indexOf(k) >= 0;
    return !mine || v.hits.concat(v.ended).some(function (h) { return h.field === "name"; }) ? m[1] : "";
  }

  // 규제 줄의 차례 — 다가오는 날짜가 이른 순, 나머지는 화면에 보이는 날짜(지난 시행일, 없으면 공개일)가 최근인 것부터
  function byRule(a, b) {
    var t = kstToday(), on = function (x) { return x.due && x.due >= t ? x.due : ""; }, at = function (x) { return x.due || x.in_force || x.published || ""; }, x = on(a), y = on(b);
    if (x || y) return !y ? -1 : !x ? 1 : x < y ? -1 : x > y ? 1 : 0;
    return at(a) < at(b) ? 1 : at(a) > at(b) ? -1 : 0;
  }
  // 처분 제목에 든 과징금 계산식과 대상 품목 목록은 뺀다 — 품목은 제품 줄에, 원문 전체는 상세의 근거에 있다.
  function headline(g) {
    var t = String(g.title || ""), drop = false;
    if (g.kind_code !== "action" || t.indexOf("\n") < 0) return t;
    return t.split("\n").filter(function (l) {
      // 제품에 잇지 못했으면(248) 제품 줄이 없으니 '(대상품목) 붙임 참조' 를 그대로 둔다
      if ((g.unplaced ? /^\s*[-*]\s*\(과징금 산정\)/ : /^\s*[-*]\s*\((과징금 산정|대상\s*품목)\)/).test(l)) drop = true;
      else if (/^\s*[○\-*\[]/.test(l)) drop = false;
      return !drop && l.trim();
    }).map(function (l) { return l.trim(); }).join("\n").replace(/○\s*/g, "").replace(/\n(?=[^*\-])/g, ", ");
  }
  // 같은 고시·공고가 거듭 나온 것을 한 줄로 묶는 열쇠. 저절로 이은 공고(237)는 고시 이름(없으면 연월·번호를 뺀 제목), 판정서는 제목과 만료일이 같을 때만.
  function series(g) {
    if (g.kind_code === "cert") return "cert|" + g.title + "|" + (g.plan && g.plan.next_due || "");
    if (!g.auto) return "";
    var t = clean(g.title), q = /^「([^」]+)」/.exec(t);
    t = q ? q[0] : t.replace(/\([^()]*(?:제\s*)?\d{4}-\d+호[^()]*\)/g, "").replace(/^\d{4}년(도)?\s*(\d{1,2}월)?\s*/, "");
    return "auto|" + clean(g.kind) + "|" + clean(t);
  }
  // 시그널 줄 → 묶음 [{id, g(가장 최근 줄), list(최근 것부터), name(고시 이름)}]. 묶음이 하나뿐이면 id 는 그 시그널 번호다. 차례는 처음 나온 자리.
  function bundle(list) {
    var by = {}, out = [];
    list.forEach(function (g) {
      var k = series(g), b = k && by[k];
      if (!b) { b = { list: [] }; out.push(b); if (k) { by[k] = b; b.key = k; } }
      b.list.push(g);
    });
    out.forEach(function (b) {
      b.list.sort(function (a, c) { return (a.published || "") < (c.published || "") ? 1 : (a.published || "") > (c.published || "") ? -1 : 0; });
      b.g = b.list[0];
      b.many = b.list.length > 1;
      b.id = b.many ? "set|" + b.key : b.g.id;
      b.name = b.many && b.g.auto ? (/^「[^」]+」/.exec(clean(b.g.title)) || [""])[0] : "";
    });
    return out;
  }
  // 회사 찾기 — 찾은 말과 이름이 똑같은 회사를 맨 앞에 둔다. 나머지는 서버가 준 차례 그대로
  function sameFirst(list, q) {
    var k = companyKey(q), same = function (c) { return [c.name, c.name_en].some(function (n) { return n && companyKey(n) === k; }); };
    return list.filter(same).concat(list.filter(function (c) { return !same(c); }));
  }
  // 회사와 위탁 제조소 처분의 기간 — 처분문에 적힌 시작과 끝. 여럿이면 지금 걸린 것이나 다음 것, 모두 지났으면 마지막 것. 없으면 null
  function period(g, today) {
    if (g.brief) return { from: g.brief.from, to: g.brief.to };
    if (!g.own || g.kind_code !== "action") return null;
    // 끝 날짜는 연도나 월을 줄여 적기도 한다: (2026. 11. 23. ~ 25.), (2026. 11. 23. ~ 12. 7.)
    var text = (g.lines || []).map(function (x) { return x.text; }).concat(g.title || "").join("\n"), list = [], m, d = "(\\d{4})[.-] ?(\\d{1,2})[.-] ?(\\d{1,2})\\.?";
    var re = new RegExp(d + " ?~ ?(?:(?:(\\d{4})[.-] ?)?(\\d{1,2})[.-] ?)?(\\d{1,2})(?![\\d-])\\.?", "g"), ymd = function (y, mo, dd) { return y + "-" + ("0" + mo).slice(-2) + "-" + ("0" + dd).slice(-2); };
    while ((m = re.exec(text))) { var p = { from: ymd(m[1], m[2], m[3]), to: ymd(m[4] || m[1], m[5] || m[2], m[6]) }; if (p.to >= p.from) list.push(p); }
    list.sort(function (a, b) { return a.to < b.to ? -1 : a.to > b.to ? 1 : 0; });
    return (today && list.filter(function (x) { return x.to >= today; })[0]) || list[list.length - 1] || null;
  }
  function ended(p) { return p.status === "expired" || p.status === "withdrawn"; }
  // 서버가 만든 제목과 자료 이름 가운데 화면 말과 다른 것만 바꾼다(238 이 만드는 세 제목). 식약처 원문 제목에는 손대지 않는다.
  function reword(sig) {
    var v = {}, t = String(sig.title || ""), swap = { cert: ["만료 예정일", "유효기간 만료일"], reexam: ["재심사 종료일", "재심사기간 만료일"] }[sig.kind_code];
    if (!sig.consign && !swap) return sig;
    Object.keys(sig).forEach(function (k) { v[k] = sig[k]; });
    v.title = sig.consign ? t.replace(/^위탁 제조소 /, "수탁사 ") : t.replace(/적합판정서 만료 예정$/, "적합판정서 유효기간 만료").replace(/^재심사 종료$/, "재심사기간 만료");
    if (swap && sig.stages) v.stages = sig.stages.map(function (x) {
      if (x.label !== swap[0]) return x;
      var y = {}; Object.keys(x).forEach(function (k) { y[k] = x[k]; }); y.label = swap[1]; return y;
    });
    return v;
  }
  // 종류 칸 — 기관과 문서 이름으로만 적는다(12-31). 원천은 이 자리에 '대조약', '의약품 재평가' 같은 주제를 넣어 보낸다. 주제는 제목에 있다.
  var DOC = { recall: ["식약처 회수", "MFDS recall"], action: ["식약처 행정처분", "MFDS action"], "case": ["식약처 회수(동일 성분)", "MFDS recall, same ingredient"],
    inspection: ["식약처 GMP 실사", "MFDS GMP inspection"], cert: ["식약처 GMP 적합판정서", "MFDS GMP certificate"], reexam: ["식약처 재심사", "MFDS re-examination"], renewal: ["식약처 품목허가 갱신", "MFDS licence renewal"] };
  var PAPER = { draft: ["식약처 행정예고", "MFDS draft notice"], rule: ["식약처 고시", "MFDS regulation notice"], notice: ["식약처 공고", "MFDS public notice"], guide: ["식약처 가이드라인", "MFDS guideline"] };
  var BOARD = { m_207: "rule", m_76: "notice", m_209: "draft", m_1060: "guide" };   // 식약처 누리집 게시판
  function docKind(x) {
    var url = String(x.url || ""), id = String(x.id || ""), src = clean(x.src), srcEn = clean(x.src_en), t = clean(x.title), m = /\/brd\/(m_\d+)\//.exec(url);
    if (/^fda_/.test(x.kind_code || "")) return [x.kind, x.kind_en];
    if (x.kind_code === "limit") return /^mhra:/.test(id) ? ["MHRA 안전성 안내", "MHRA safety update"] : /^ema-signal:/.test(id) ? ["EMA 안전성 권고", "EMA safety recommendation"] : ["EMA 니트로사민 허용량 표", "EMA nitrosamine intake table"];
    if (DOC[x.kind_code] && !x.ref || x.kind_code === "case") return DOC[x.kind_code];
    if (m && BOARD[m[1]]) return PAPER[BOARD[m[1]]];
    if (/federalregister\.gov/.test(url)) return ["미국 연방관보", "US Federal Register"];
    if (/^미국약전/.test(src)) return ["미국약전(USP) 공지", "USP notice"];
    if (src === "EMA") return /^초안/.test(x.kind || "") ? ["EMA 가이드라인 초안", "EMA draft guideline"] : ["EMA 가이드라인", "EMA guideline"];
    if (src === "식약처" || x.kind_code === "reevaluation" || x.kind_code === "gmp_notice") return PAPER[/행정예고/.test(t) ? "draft" : /고시/.test(t) || x.kind_code === "gmp_notice" ? "rule" : /가이드라인|안내서/.test(t) ? "guide" : "notice"];
    // 'FDA 경고서한, 21 CFR 211.84(a)' 처럼 출처가 기관과 문서 이름으로 시작하는 줄
    return [src.split(",")[0].replace(/ (제\d|Class ).*$/, ""), srcEn.split(",")[0].replace(/ (\d|Class ).*$/, "")];
  }
  var SOURCE = { "원료·품목 규제 공고": ["고시·가이드라인", "Notices and guidelines"] };
  // 회수·처분은 만료·취하 제품에도 남고, 기한과 규제는 정상 제품에만 건다.
  var KO = new Intl.Collator("ko", { numeric: true });   // localeCompare 를 줄마다 부르면 수백 품목에서 느리다
  function signalView(sig, products, note) {
    var hits = [], old = [], blank = [], v = {}, order = { listed: 0, blank: 1 };
    sig = reword(sig);
    products.forEach(function (p) {
      var h = judge(sig, p);
      if (!h) return;
      if (h.field === "blank") { if (p.status === "active") blank.push(p.seq); return; }
      h.product = p; (ended(p) ? old : hits).push(h);
    });
    var at = function (h) { return h.grade in order ? order[h.grade] : 2; };
    [hits, old].forEach(function (l) { l.sort(function (a, b) { return at(a) - at(b) || KO.compare(a.product.name, b.product.name); }); });
    Object.keys(sig).forEach(function (k) { v[k] = sig[k]; });
    var paper = docKind(sig); v.doc = paper[0]; v.doc_en = paper[1];
    v.note = note || {}; v.blank = blank; v.hits = hits; v.ended = old;
    v.checked = v.note.status === "done" || v.note.status === "not_applicable";
    // 제품이 아니라 회사에 내려진 처분 — 범위는 원문대로 옮기고, 어느 제품이 해당하는지 짐작하지 않는다.
    var codes = !sig.ref && Array.isArray(sig.reach) ? sig.reach : [];
    v.firmwide = codes.some(function (k) { return ["unlisted_item", "unplaced", "api"].indexOf(k) < 0; });
    v.unplaced = codes.indexOf("unplaced") >= 0;        // 248 제품에 잇지 못한 이 회사의 회수·처분
    v.unlisted = codes.indexOf("unlisted_item") >= 0;   // 허가 목록에서 찾지 못한 제품 — 이름은 원문 그대로
    v.off = v.unlisted ? (Array.isArray(sig.unlisted_items) ? sig.unlisted_items : []).map(clean).filter(function (n, i, l) { return n && l.indexOf(n) === i; }) : [];
    v.whole = ["firm", "gmp_cert", "dosage_form", "clinical", "narcotic", "api"].filter(function (k) { return codes.indexOf(k) >= 0; });
    // 등록 회사 제조소의 실사 — 칸 이름은 여기서만 읽는다. 지적 수를 모르면 0 으로 적지 않는다.
    v.visit = sig.ref || sig.kind_code !== "inspection" ? null : { date: /^\d{4}-\d{2}-\d{2}$/.test(sig.inspected_on || "") ? sig.inspected_on : "", site: clean(sig.site), count: typeof sig.observations === "number" ? sig.observations : null, slug: "" };
    if (v.visit) v.summary = v.summary_en = "";
    v.own = !!v.visit || v.firmwide || v.unlisted || v.unplaced || !sig.ref && !sig.stages && /^(recall|action)$/.test(sig.kind_code || "") || hits.concat(old).some(function (h) { return h.own; });
    v.cert = sig.kind_code === "cert"; v.dated = v.cert || /^(reexam|renewal)$/.test(sig.kind_code || "");   // 238·245 공고가 아니라 자료에 적힌 날짜
    v.sites = sig.kind_code === "gmp_notice" && Array.isArray(sig.sites) && sig.sites.length ? sig.sites : null;   // 244 제조소에 잇는 고시
    v.form = formName((sig.match || {}).form);
    v.plan = deadlines(sig, kstToday());
    // 표와 줄의 이름 — asks 는 묻지 않고 이름만 읽는다. track 은 갈래 이름, 나머지는 공지에 적힌 등급을 부르는 말이다.
    v.words = {};
    (sig.asks || []).forEach(function (a) {
      if (a.id === "track") { v.words.track = a.label; v.words.track_en = a.label_en; return; }
      ["listed", "mark", "column", "swap"].forEach(function (k) { [k, k + "_en"].forEach(function (n) { if (a[n]) v.words[n] = a[n]; }); });
    });
    return v;
  }

  // 최근 30일의 허가 자료 변경 — 허가일·취소일·변경일에서 센다. 한 제품은 한 줄(새 허가, 만료·취하, 변경 순).
  function changes(products, today) {
    var from = new Date(Date.parse(today) - 30 * 86400000).toISOString().slice(0, 10), on = function (d) { return d && d >= from && d <= today; };
    return products.map(function (p) {
      var k = ended(p) ? (on(p.ended) ? "ended" : "") : on(p.permit_date) ? "new" : on(p.change_date) ? "changed" : "";
      return k ? { kind: k, date: k === "ended" ? p.ended : k === "new" ? p.permit_date : p.change_date, product: p } : null;
    }).filter(Boolean).sort(function (a, b) { return a.date < b.date ? 1 : a.date > b.date ? -1 : a.product.name.localeCompare(b.product.name, "ko", { numeric: true }); });
  }

  // 확인한 갈래 — 0 이라고 적어도 되는 곳만 고른다. 한 갈래를 보는 자료가 하나라도 밀렸거나 확인 시각이 없거나 갈래를 밝히지 않았으면 0 을 말하지 않는다.
  function covered(sources) {
    var out = {}, of = function (x) { return x.kinds || (/재평가/.test(x.name || "") ? ["term"] : []); };
    sources.forEach(function (x) { of(x).forEach(function (k) { out[k] = true; }); });
    sources.forEach(function (x) { if (x.stale || x.ok_at === null) of(x).forEach(function (k) { delete out[k]; }); });
    return out;
  }

  // ── 해외 허가 제품(246·249) ───────────────────────────────
  // 허가번호 하나가 한 줄이고 NDC 는 그 아래다. 화면이 국내 제품과 같은 칸으로 읽게 모양만 맞춘다.
  var USFORM = { TABLET: "정제", CAPSULE: "캡슐제", INJECTION: "주사제", SOLUTION: "액제", SUSPENSION: "현탁제", CREAM: "크림제", OINTMENT: "연고제", GEL: "겔제", LOTION: "로션제", PATCH: "첩부제", SYRUP: "시럽제",
    INJECTABLE: "주사제", EMULSION: "유제", LIQUID: "액제", POWDER: "분말", GRANULE: "과립제", LOZENGE: "트로키제", SPRAY: "스프레이제", AEROSOL: "에어로솔제", PASTE: "페이스트제", INHALANT: "흡입제", KIT: "키트" };
  var OFFICIAL = /^https:\/\/(dailymed\.nlm\.nih\.gov|www\.accessdata\.fda\.gov|www\.fda\.gov|www\.ema\.europa\.eu)\//;
  function official(u) { return OFFICIAL.test(u || "") ? u : ""; }
  // FDA 허가 자료에는 끝의 닫는 괄호가 빠진 함량이 있다("2MG(0.05ML"). 모자란 만큼만 끝에 채운다.
  function strength(s) { var t = clean(s).replace(/\/1$/, ""), n = t.split("(").length - t.split(")").length; return n > 0 ? t + ")".repeat(n) : t; }
  function usForm(s) {
    var t = clean(s);
    if (!t) return null;
    var en = t.charAt(0) + t.slice(1).toLowerCase();
    return { ko: USFORM[t.split(",")[0].toUpperCase()] || en, en: en };
  }
  // 키트와 일부 바이오 제품은 성분 칸이 비어 온다. 그때는 자료의 성분명(generic)을 그대로 쓴다.
  function farActives(use, generic) {
    var by = {}, act = [];
    use.forEach(function (p) { (p.ingredients || []).forEach(function (n, i) {
      var k = ingrKey(n), s = strength((p.strengths || [])[i]);
      if (!k) return;
      if (!by[k]) act.push(by[k] = { name: clean(n), codes: [], unii: clean((p.ingredient_ids || [])[i]), strengths: [] });
      if (s && by[k].strengths.indexOf(s) < 0) by[k].strengths.push(s);
    }); });
    return act.length || !generic ? act : [{ name: generic, codes: [], unii: "", strengths: [] }];
  }
  function overseas(x, l) {
    var all = x.products || [], ndc = all.filter(function (p) { return p.source === "us_ndc"; }), use = ndc.length ? ndc : all, first = use[0] || {};
    return { abroad: true, country: l.country, own: l.own, firm: clean(l.holder || first.firm), as_of: l.as_of || "",
      seq: l.country + "|" + (x.permit_no || "-" + first.product_key), permit_no: x.permit_no || "", permit_kind: clean(x.kind), holder: clean(x.permit_holder) || clean(l.holder || first.firm),
      name: clean(x.name) || clean(x.generic) || x.permit_no || "", name_en: "", generic: clean(x.generic), actives: farActives(use, clean(x.generic)), actives_en: [], excipients: [], excipients_known: true,
      dose: usForm(first.form), otc: { rx: "전문의약품", otc: "일반의약품" }[first.rx_otc] || "", exported: false, status: l.status, status_raw: "", ended: "",
      unmarked: x.unmarked === true, atc: clean(x.atc), approved: ymd(x.approved_on), marketed: ymd(x.marketed_on), products: use, url: official(first.url) };
  }
  var FDAKIND = { fda_recall: ["FDA 회수", "FDA recall"], fda_483: ["FDA 483", "FDA 483"], fda_warning_letter: ["FDA 경고서한", "FDA warning letter"], fda_import_alert: ["FDA 수입경보", "FDA import alert"] };
  // 수입경보는 줄마다의 주소가 없어 경보 문서의 주소를 쓴다. 번호는 collect_fda_import_alert.py 의 ALERTS 와 같다.
  var ALERTS = { "66-40": 189, "66-41": 190 };
  // 회수는 NDC 나 허가번호가 같은 제품에만 잇는다. 483·경고서한은 회사, 수입경보는 시설 단위라 제품에 잇지 않는다.
  function foreignSignal(x, products) {
    var k = FDAKIND[x.kind], s = x.site || {}, nos = x.permits || [], ndcs = x.ndcs || [], recall = x.kind === "fda_recall", v;
    if (!k) return null;
    var name = clean(x.title), at = [k, k].map(function (l, i) { return name || (x.alert_no ? l[i] + " " + clean(x.alert_no) : clean(x.firm) || l[i]); });
    v = signalView({ id: x.id, kind_code: x.kind, kind: k[0], kind_en: k[1], title: at[0], title_en: at[1], src: "FDA", src_en: "FDA", published: ymd(x.date), url: x.url || (ALERTS[x.alert_no] ? "https://www.accessdata.fda.gov/cms_ia/importalert_" + ALERTS[x.alert_no] + ".html" : "") }, [], null);
    v.abroad = v.own = true; v.fda = !recall; v.level = x.level; v.by = x.by; v.firm = clean(x.firm); v.holder = clean(x.holder);
    v["class"] = clean(x["class"]); v.reason = clean(x.reason); v.recall_no = clean(x.recall_no); v.lots = clean(x.lots); v.items = x.products || [];
    v.inspected = ymd(x.inspected_on); v.found = x.public_findings > 0 ? x.public_findings : 0; v.refs = (x.cfr_refs || []).map(clean).filter(Boolean);
    v.site_at = { fei: clean(s.fei), city: clean(s.city), state: clean(s.state), country: clean(s.country) }; v.alert_no = clean(x.alert_no); v.listed_as_of = ymd(x.listed_as_of);
    v.hits = !recall ? [] : products.filter(function (p) {
      return p.country === "US" && (p.permit_no && nos.indexOf(p.permit_no) >= 0 || p.products.some(function (n) { return n.source === "us_ndc" && ndcs.indexOf(String(n.product_key || "").split("#")[0]) >= 0; }));
    }).map(function (p) { return { seq: p.seq, field: "product", text: p.name, names: [], product: p }; });
    return v;
  }
  // FDA 자료마다 확인한 때(250). 이 칸이 없으면 null — 화면은 시각 없이 적는다.
  // at 이 비면 아직 기록이 없는 것(none)이다. 원천은 late 로 주지만 밀린 것도 실패한 것도 아니다.
  function fdaChecks(c) {
    return c && typeof c === "object" ? Object.keys(FDAKIND).map(function (k) { var x = c[k] || {}; return { kind: k, at: clean(x.at), late: !!clean(x.at) && x.late !== false, none: !clean(x.at) }; }) : null;
  }
  // 받지 못한 자료 [{key, name, name_en, at}] — at: fail 조회 실패, wait 조회 중, done 뒤늦게 왔고 더할 것이 없음, new 뒤늦게 왔고 '보기'를 기다림.
  var PART = { foreign: ["미국·EU 품목과 FDA 자료", "US and EU products and FDA data"], sites: ["제조소와 GMP 적합판정서", "Sites and GMP certificates"], fda: ["FDA 회수·실사 자료", "FDA recall and inspection data"] };
  function part(k, at) { return { key: k, name: PART[k][0], name_en: PART[k][1], at: at }; }
  function bare(f) { return !(f.lists || []).some(function (l) { return (l.items || []).length; }) && !((f.made || {}).rx || []).length && !((f.made || {}).otc || []).length && !((f.signals || {}).items || []).length && !(f.signals || {}).fda_linked; }
  function seated(state, s) { return !!s && !state.total && !!((s.sites || []).length || s.maker || (s.certs || {}).listed); }
  // 제조소는 국내 허가 품목이 없는 회사에만 보인다. 품목이 있으면 받지 못했어도 빠진 것이 없다.
  function lacks(state, e) {
    var m = e && e.missed || {}, f = e && e.foreign, out = [];
    if (m.foreign) out.push(part("foreign", "fail")); else if (f && bare(f) && !f.signals) out.push(part("fda", "fail"));
    if (m.sites && !state.total) out.push(part("sites", "fail"));
    return out;
  }
  // 늦게 온 답 — 보던 화면의 자료는 바꾸지 않고, 왔다는 것만 적어 둔다. 더하는 일은 settle 이 한다.
  function arrive(state, e) {
    var bad = lacks(state, e), has = { foreign: !!(e && e.foreign) && !bare(e.foreign), sites: seated(state, e && e.sites) };
    state.missing = state.missing.map(function (x) {
      var b = bad.filter(function (y) { return y.key === x.key || y.key === "fda" && x.key === "foreign"; })[0];
      return b || part(x.key, has[x.key] ? "new" : "done");
    });
    state.arrived = { e: e };
  }
  function settle(state) { var a = state.arrived; if (!a) return state; state.arrived = null; return widen(state, a.e); }
  // 불러온 화면 자료에 더한다. 자료가 없으면 화면은 그대로이고, 받지 못한 것은 missing 에 적는다.
  function widen(state, e) {
    var s = e && e.sites, f = e && e.foreign, by = {}, list = [];
    state.missing = lacks(state, e);
    if (seated(state, s)) state.sites = s;
    if (!f || bare(f)) return state;
    (f.lists || []).forEach(function (l) { (l.items || []).forEach(function (x) {
      var p = overseas(x, l), old = by[p.seq];
      if (!p.name) return;
      if (old) {   // 계열사 라벨이 같은 허가를 함께 쓰는 것. 성분·함량과 원 포장 표시도 합친 라벨로 다시 정한다
        if (old.status === p.status) { old.products = old.products.concat(p.products); old.actives = farActives(old.products, old.generic || p.generic); old.unmarked = old.unmarked && p.unmarked; }
        return;
      }
      by[p.seq] = p; list.push(p);
    }); });
    var made = f.made || {}, sg = f.signals, got = (sg && sg.items) || [];
    state.foreign = { products: list, by: by, made: { rx: made.rx || [], otc: made.otc || [] }, recall_from: ymd((sg || {}).recall_from), checks: fdaChecks((sg || {}).checked), linked: !!(sg || {}).fda_linked, lost: {} };
    // 시그널만 받지 못했으면 없는 것처럼 두지 않고 확인하지 못한 자료로 적는다
    state.sources = state.sources.concat({ name: "FDA 회수·실사 자료", name_en: "FDA recall and inspection data", ok_at: sg ? null : "", stale: !sg, again: !sg, kinds: [] });
    if (sg) {
      state.covered.us_recall = state.covered.us_firm = true;
      // 확인이 밀렸거나 확인 기록이 없는 자료를 '0' 으로 적지 않는다
      (state.foreign.checks || []).forEach(function (x) { if (x.late || x.none) delete state.covered[x.kind === "fda_recall" ? "us_recall" : "us_firm"]; });
    }
    got.forEach(function (x) {
      var v = foreignSignal(x, list);
      if (!v) return;
      if (!/^https:\/\//.test(v.url)) { var k = v.fda ? "fda" : "own"; state.lost[k] = (state.lost[k] || 0) + 1; state.foreign.lost[x.kind] = true; delete state.covered[v.fda ? "us_firm" : "us_recall"]; return; }
      state.signals.push(v);
      v.hits.forEach(function (h) { (state.bySeq[h.seq] = state.bySeq[h.seq] || []).push({ sig: v, hit: h }); });
    });
    return state;
  }
  // 첫 화면(member-home.js)의 줄 — 시그널만으로 고른다. 90일 안의 기한과 앞으로 시작할 처분이 이른 순, 남으면 최근 30일의 회수·처분.
  //   alive: 품목이 정상 허가인지 서버가 아직 가리지 않은 공고(재평가 등)의 품목기준코드. 부르는 쪽이 확인한다.
  //   성분 이름으로 견줘야 하는 공고와 참고(다른 회사 회수, EMA·MHRA)는 품목 목록 없이 말할 수 없어 넣지 않는다.
  function upcoming(items, company, today) {
    var soon = [], fresh = [], days = function (d) { return Math.round((Date.parse(d) - Date.parse(today)) / 86400000); };
    bundle(items.filter(function (x) { return /^https:\/\//.test(x.url || "") && !x.ref && x.kind_code !== "limit"; }).map(function (x) {
      var v = signalView(x, []); v.brief = v.firmwide ? brief(x.title, company) : null; return v;
    })).forEach(function (b) {
      var g = b.g, own = g.own && !g.visit, p = own ? period(g, today) : null, due = own ? "" : g.stages ? deadlines(g, today).next_due : g.due || "", at = p ? p.from : due, n = at ? days(at) : -1;
      var r = { title: b.name || (g.brief ? g.brief.name : clean(headline(g))), title_en: g.title_en || g.kind_en || "", kind: g.doc, kind_en: g.doc_en, due: !own, date: at || "", days: n, why: "", why_en: "", alive: null };
      if (n >= 0 && n <= 90 && (own || g.dated || g.sites || (g.match || {}).seqs)) {
        if (!own && !g.dated && !g.sites) r.alive = g.match.seqs;
        soon.push(r);
      } else if (own && g.published && days(g.published) <= 0 && days(g.published) >= -30) {
        r.date = g.published; r.days = null; r.why = clean(g.summary); r.why_en = clean(g.summary_en); fresh.push(r);
      }
    });
    soon.sort(function (a, b) { return a.date < b.date ? -1 : a.date > b.date ? 1 : 0; });
    fresh.sort(function (a, b) { return a.date < b.date ? 1 : a.date > b.date ? -1 : 0; });
    return soon.concat(fresh);
  }

  function guard(p) {
    var t;
    return Promise.race([
      Promise.resolve().then(p),
      new Promise(function (_, no) { t = setTimeout(function () { no(new Error("timeout")); }, TIMEOUT_MS); })
    ]).then(function (v) { clearTimeout(t); return v; }, function (e) { clearTimeout(t); throw e; });
  }

  // 문서 화면이 있는 문서의 명단(공개 파일). 받지 못하면 링크만 빠진다.
  function docPages(items) {
    if (!items.some(function (x) { return x.kind_code === "inspection" && x.document_id; })) return Promise.resolve({});
    var S = root.GRM_MEMBER_SOURCE, en = root.document && root.document.documentElement && root.document.documentElement.lang === "en";
    return Promise.race([
      Promise.resolve().then(function () { return S.docPages ? S.docPages() : root.fetch("/assets/doc-pages.json").then(function (r) { return r.ok ? r.json() : null; }); }),
      new Promise(function (ok) { setTimeout(ok, 3000, null); })
    ]).then(function (d) {
      var out = {};
      if (!d || d.schema !== "grm-doc-pages/v1") return out;
      (d.document_ids || []).forEach(function (id) { out[id] = id; });
      Object.keys(d.slug_by_document_id || {}).forEach(function (id) { out[id] = d.slug_by_document_id[id]; });
      if (en) (d.ko_only_document_ids || []).forEach(function (id) { delete out[id]; });
      return out;
    }).catch(function () { return {}; });
  }

  var cache = {}, bell = null;   // bell = 알림 메일 상태
  // 첫 화면(member-home.js)이 자리를 잡던 줄 수를 지운다 — 등록하고 돌아왔을 때 화면이 밀리지 않게.
  // 첫 화면 구역의 자리(줄 수). 방금 등록했으면 세 줄 자리를 잡아 둔다.
  function cardSeen(n) { try { if (n) root.localStorage.setItem("grm-mc-home", n); else root.localStorage.removeItem("grm-mc-home"); } catch (e) { /* 저장을 막은 브라우저 */ } }
  var api = {
    onSession: function (cb) {
      var s = root.GRM_MEMBER_SOURCE;
      if (!s) { cb(null); return; }
      s.onSession(function (u) { cache = {}; bell = null; cb(u); });
    },
    searchCompanies: function (q) {
      if (companyKey(q).length < 2) return Promise.resolve([]);
      return guard(function () { return root.GRM_MEMBER_SOURCE.searchCompanies(q); }).then(function (l) { return sameFirst(l, q); });
    },
    // 해외 회사를 찾고 등록할 수 있는 방식인가
    foreign: function () { return !!(root.GRM_MEMBER_SOURCE && root.GRM_MEMBER_SOURCE.foreignPick); },
    searchForeign: function (q) { return companyKey(q).length < 2 ? Promise.resolve([]) : guard(function () { return root.GRM_MEMBER_SOURCE.searchForeign(q); }); },
    official: official, strength: strength,
    registration: function () { return guard(function () { return root.GRM_MEMBER_SOURCE.getRegistration(); }); },
    register: function (id) { cache = {}; cardSeen(); return guard(function () { return root.GRM_MEMBER_SOURCE.saveRegistration(id); }).then(function (v) { cardSeen("3"); return v; }); },
    unregister: function () { cache = {}; bell = null; cardSeen(); return guard(function () { return root.GRM_MEMBER_SOURCE.removeRegistration(); }); },
    // 이 브라우저에 둔 회사(local 방식) — 서버 저장(=1)에서만 있다. 회원이 누를 때만 옮기거나 지운다(member-company-move.js).
    pending: function () { var S = root.GRM_MEMBER_SOURCE; return S && S.pendingLocal ? S.pendingLocal() : null; },
    moveLocal: function () { cache = {}; cardSeen(); return guard(function () { return root.GRM_MEMBER_SOURCE.moveLocal(); }); },
    dropLocal: function () { return guard(function () { return root.GRM_MEMBER_SOURCE.dropLocal(); }); },
    // 제품과 시그널을 한 번에 — 화면마다 다른 숫자가 나오지 않게 모든 개수는 이 결과에서 센다.
    // early(정상 허가 품목 수)는 품목이 오는 대로 한 번 부른다.
    load: function (company, early) {
      var told = function (r) { if (early) early(r.products.filter(function (x) { return x.status === "active"; }).length); }, quiet = function () { /* 실패는 p 가 알린다 */ };
      if (cache.id === company.id) { cache.list.then(told).catch(quiet); return cache.p.then(settle); }
      var S = root.GRM_MEMBER_SOURCE, abroad = !!company.country;
      var extra = S.extras ? guard(function () { return S.extras(company); }).catch(function () { return { missed: { foreign: true, sites: true } }; }) : Promise.resolve(null);
      // 253: 의약외품·DMF 는 덧붙이는 자료다. 없거나 실패하면 빈 목록 — 제품·시그널·개수는 의약품만으로 지금과 같다. 해외 회사는 부르지 않는다.
      var more1 = function (f) { return !abroad && S[f] ? Promise.resolve().then(function () { return S[f](company); }).catch(function () { return null; }) : Promise.resolve(null); };
      var more = Promise.all([more1("listQuasi"), more1("listDmf")]);
      var list = guard(function () { return S.listProducts(company); }).then(function (r) {
        var seen = {};
        return { all: r, products: (r.rows || []).map(product).filter(function (x) {
          if (!x.seq || seen[x.seq]) return false;
          seen[x.seq] = 1; return true;
        }) };
      });
      list.then(told).catch(quiet);
      var p = guard(function () {
        // 시그널마다의 처리 표시(member_note)는 화면에서 뺐다(12-30). 표와 함수는 두고 부르지 않는다.
        return Promise.all([list, S.listSignals(company), null]);
      }).then(function (r) { return docPages((r[1] || {}).items || []).then(function (d) { return r.concat(d); }); }).then(function (r) {
        var products = r[0].products, got = r[0].all;
        var state = { company: company, products: products, total: got.total, as_of: got.as_of, sources: (r[1].sources || []).map(function (s) { var w = SOURCE[s.name], o = {}; Object.keys(s).forEach(function (k) { o[k] = s[k]; }); if (w) { o.name = w[0]; o.name_en = w[1]; } return o; }),
          raw: r[1].items || [], notes: r[2] || {}, docs: r[3], loaded: new Date().toISOString() };
        // ok_at 이 null 이면 날마다 받는 자료가 아니라 공고에서 옮긴 것이다. 멈춤으로도, 확인한 시각으로도 치지 않는다.
        var timed = state.sources.filter(function (s) { return s.ok_at !== null; });
        timed.forEach(function (s) { s.stale = typeof s.late === "boolean" ? s.late : !(Date.now() - Date.parse(s.ok_at || "") < STALE_MS); });
        state.stale = !timed.length || timed.some(function (s) { return s.stale; });
        // 화면의 확인 시각은 가장 최근 것이 아니라 가장 오래된 것이다. 밀린 자료는 따로 밝히므로 여기서 뺀다.
        state.checked = timed.filter(function (s) { return !s.stale && typeof s.late !== "boolean"; }).map(function (s) { return s.ok_at || ""; }).sort()[0] || "";
        state.changes = changes(products, kstToday());
        state.covered = covered(state.sources);
        // 원문 주소가 없거나 제품·회사 어디에도 잇지 못한 시그널은 보이지 않는다. 말없이 버리지 않고 건수를 남기고, 그 갈래를 확인하지 못한 것으로 둔다.
        var held = function (visit) { return state.sources.reduce(function (n, s) { return n + (s.held > 0 && ((s.kinds || []).indexOf("inspection") >= 0) === visit ? s.held : 0); }, 0); };
        state.held = held(false); state.held_visits = held(true);
        state.lost = {};
        state.raw = state.raw.filter(function (x) {
          var v = signalView(x, products), m = x.match || {}, on = v.hits.length || v.ended.length || v.firmwide || v.unlisted || v.unplaced || v.visit || v.cert || v.sites;
          if (on && /^https:\/\//.test(x.url || "")) return true;
          if (!on && (m.actives || m.excipients || m.families)) return false;   // 성분 이름으로 견줘 걸리지 않음 = 해당 없음
          var k = v.kind_code === "limit" ? "limit" : v.ref ? "cases" : v.own ? "own" : v.stages ? "term" : "regs";
          state.lost[k] = (state.lost[k] || 0) + 1; delete state.covered[k];
          return false;
        });
        recount(state);
        return more.then(function (m) {
          quasiDmf(state, m, products.reduce(function (o, x) { o[x.seq] = 1; return o; }, {}));
          if (abroad) return extra.then(function (e) { if (!e || !e.foreign) throw new Error("member: foreign"); return widen(state, e); });
          // 늦으면 화면을 먼저 보이고 '조회 중'으로 적는다. 뒤에 온 것은 보던 화면을 밀지 않게 알리기만 한다(state.told)
          if (!S.extras) return state;
          var done = false, clock;
          return Promise.race([extra.then(function (e) { clearTimeout(clock); if (!done) { done = true; widen(state, e); } else { arrive(state, e); if (state.told) state.told(); } return state; }),
            new Promise(function (ok) { clock = setTimeout(function () { done = true; state.missing = [part("foreign", "wait")].concat(state.total ? [] : [part("sites", "wait")]); ok(state); }, EXTRA_MS); })]);
        });
      });
      cache = { id: company.id, p: p, list: list };
      p.catch(function () { if (cache.p === p) cache = {}; });
      return p;
    },
    // 첫 화면의 최대 세 줄. 품목 목록은 부르지 않는다 — 재평가 같은 공고만 품목 상세를 몇 개 읽어 정상 허가가 있는지 보고, 확인하지 못하면 넣지 않는다.
    soon: function (company) {
      if (company.country) return Promise.resolve([]);   // 해외 회사(249)는 이 함수로 읽을 것이 없다
      return guard(function () {
        var S = root.GRM_MEMBER_SOURCE;
        return S.listSignals(company).then(function (r) {
          var rows = upcoming((r && r.items) || [], company, kstToday()), out = [], asked = 0;
          var live = function (seqs, i) {
            if (i >= seqs.length || i > 2 || asked > 5) return Promise.resolve(false);
            asked++;
            return S.getProduct(seqs[i]).then(function (p) { return !!p && product(p).status === "active" || live(seqs, i + 1); });
          };
          return (function next(i) {
            if (i >= rows.length || out.length === 3) return out;
            return (rows[i].alive ? live(rows[i].alive, 0) : Promise.resolve(true)).then(function (ok) { if (ok) out.push(rows[i]); return next(i + 1); });
          })(0);
        });
      });
    },
    product: function (seq) { return guard(function () { return root.GRM_MEMBER_SOURCE.getProduct(seq); }).then(function (r) { return r ? detail(r) : null; }); },
    alerts: function () {
      if (!bell) { var p = bell = guard(function () { return root.GRM_MEMBER_SOURCE.getAlerts(); }).then(function (r) {
        if (!r || typeof r.enabled !== "boolean") throw new Error("member: alerts");
        return r;
      }); p.catch(function () { if (bell === p) bell = null; }); }
      return bell;
    },
    // 서버가 돌려준 켬·끔이 고른 것과 같을 때만 저장된 것으로 친다.
    setAlerts: function (on, lang) {
      return guard(function () { return root.GRM_MEMBER_SOURCE.saveAlerts(on, lang); }).then(function (r) {
        bell = null;
        if (!r || r.enabled !== on) throw new Error("member: alerts");
        return api.alerts().catch(function () { return { enabled: on, reason: r.reason || null, lost: [] }; });
      }, function (e) { bell = null; throw e; });
    },
    clear: function () { cache = {}; bell = null; },
    again: function () { cache = {}; },   // 받지 못한 자료가 있을 때 처음부터 다시 받는다
    // 회사 선택을 이 브라우저에만 두는 방식인가(member-company-local.js). 그때 화면은 알림 메일 칸을 두지 않는다.
    byRule: byRule, headline: headline, bundle: bundle, period: period,
    local: function () { return !!(root.GRM_MEMBER_SOURCE && root.GRM_MEMBER_SOURCE.local); }
  };
  // 253 의약외품·DMF — 의약품 목록과 같은 줄 모양으로. 전체 수·정상 수는 서버가 센 것(다 받지 못해도 머리 개수가 틀리지 않는다)
  // 의약외품은 한 허가에 이름이 여럿일 수 있다('1.가, 2.나 3.다', '1)가2)나'). 차례대로 이어지는 번호에서만 나누고, 모르는 꼴은 통째로 둔다.
  // 저장된 이름(name)은 그대로다. '삭제'라고만 적힌 자리는 이름이 아니다.
  function names(s) {
    var mark = (/^\s*1\s*([.)])/.exec(s) || [])[1], out = [], at = 0, n, m;
    if (!mark) return [s];
    for (n = 1; (m = new RegExp("(^|[^\\d.])" + n + "\\s*\\" + mark + "(?!\\d+\\s*%)").exec(s.slice(at))); n++) {
      if (n > 1) out.push(s.slice(at, at + m.index + m[1].length));
      at += m.index + m[0].length;
    }
    out.push(s.slice(at));
    out = out.map(function (x) { return x.replace(/^\s+|[\s,\/·;]+$/g, ""); });
    if (out.length < 2 || out.some(function (x) { return !x || /[,\s]\d{1,2}\s*\.\s*[가-힣]/.test(x); })) return [s];
    out = out.filter(function (x) { return x !== "삭제"; });
    return out.length ? out : [s];
  }
  function quasiDmf(state, m, seen) {
    var q = (m && m[0]) || {}, d = (m && m[1]) || {}, qs = {};
    state.quasi_on = !!q.synced;   // 자료가 실제로 들어온 뒤에만 문구를 바꾼다
    state.quasi = (q.rows || []).map(function (r) { var x = product(r); x.kind = "quasi"; x.names = names(x.name); x.class_name = clean(r.class_name).replace(/^\[\d+\]\s*/, ""); return x; })
      .filter(function (x) { if (!x.seq || qs[x.seq] || seen[x.seq]) return false; qs[x.seq] = 1; return true; });
    state.quasi_total = q.total || 0;
    state.quasi_active = typeof q.active === "number" ? q.active : null;
    state.quasi_got = (q.rows || []).length;
    state.dmf_total = d.total || 0;
    state.dmf_got = (d.rows || []).length;
    state.dmf = (d.rows || []).map(function (r) {
      return { no: clean(r.dmf_no), ingr: clean(r.ingr_name), maker: clean(r.maker_name), country: clean(r.maker_country), reg: ymd(r.reg_date) || clean(r.reg_date_raw) };
    }).filter(function (x) { return x.no; });
    return state;
  }
  // 정상 품목의 30% 이상이면서 20개 이상에 걸린 공고. 이것만 걸린 품목은 '규제 정보가 있는 품목'에 들지 않는다.
  // 공고의 품목 수와 품목 화면은 그대로다. 회수·처분에는 쓰지 않는다.
  var WIDE = { share: 0.3, least: 20 };
  function wide(v, active) {
    if (v.own || /^(recall|action|case)$/.test(v.kind_code || "")) return false;
    var seen = {}, n = 0;
    v.hits.forEach(function (h) { if (active[h.seq] && !seen[h.seq]) { seen[h.seq] = true; n++; } });
    return n >= WIDE.least && n >= Object.keys(active).length * WIDE.share;
  }
  function recount(state) {
    var active = {};
    state.products.forEach(function (p) { if (p.status === "active") active[p.seq] = true; });
    state.signals = state.raw.map(function (s) { var v = signalView(s, state.products, state.notes[s.id]); v.brief = v.firmwide ? brief(s.title, state.company) : null; v.target = target(v, state.company); v.wide = wide(v, active); if (v.visit) v.visit.slug = (state.docs || {})[s.document_id] || ""; return v; });
    state.blank = state.products.filter(function (p) { return p.status === "active" && !p.excipients_known; }).length;
    state.bySeq = {};
    state.signals.forEach(function (s) {
      s.hits.concat(s.ended).forEach(function (h) { (state.bySeq[h.seq] = state.bySeq[h.seq] || []).push({ sig: s, hit: h }); });
    });
  }

  // 개수 표기: 의약외품 자료가 들어오기 전에는 지금처럼 하나(product). 들어온 뒤에는 의약품·의약외품을 따로, 0 은 빼고. 더한 수는 없다
  function countParts(drug, quasi, on) {
    if (!on) return [["product", drug || 0]];
    return [["drug", drug || 0], ["quasi", quasi || 0]].filter(function (x) { return x[1] > 0; });
  }
  // 제품 탭은 그릴 품목이 있을 때만 — 한국 의약품 허가, 해외 허가 품목, 라벨에 제조소로 적힌 미국 품목 중 하나라도. 의약외품만 가진 회사(253)는
  // 첫 화면에 같은 목록이 나오므로 탭을 그리지 않고, 그 주소(#products)로 들어오면 첫 화면을 보인다(화면의 tabless). 자료를 받기 전(null)에는 정하지 않는다.
  function productsTab(s) {
    var f = s && s.foreign;
    return !s || s.total > 0 || !!(f && ((f.products || []).length || ((f.made || {}).rx || []).length + ((f.made || {}).otc || []).length));
  }
  api.productsTab = productsTab;
  api.ended = ended;
  api.countParts = countParts;
  root.GRM_MEMBER_DATA = api;
  root.GRM_MEMBER_PURE = { companyKey: companyKey, ingrKey: ingrKey, product: product, detail: detail, judge: judge,
    names: names, byRule: byRule, headline: headline, series: series, sameFirst: sameFirst, upcoming: upcoming, docKind: docKind, bundle: bundle, period: period, signalView: signalView, changes: changes, covered: covered, dose: dose, formName: formName, brief: brief, target: target, overseas: overseas, foreignSignal: foreignSignal, widen: widen, doses: DOSE.map(function (d) { return d.ko; }), deadlines: deadlines, ended: ended, parseMaterial: parseMaterial, parseHistory: parseHistory, status: status, countParts: countParts, productsTab: productsTab };
})(typeof window === "undefined" ? globalThis : window);
