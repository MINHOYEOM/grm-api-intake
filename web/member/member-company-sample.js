/* 표본 자료 — 화면을 만들고 시험할 때만 쓴다. 공개 사이트 주소에서는 켜지지 않는다.
   회사와 제품은 모두 가상이다. 줄의 칸 이름은 저장 표 mfds_permit_item, 값 꼴은 식약처 의약품 제품 허가정보와 같다.
   · 예시제약: 제품 500개 넘는 회사. 예시바이오: 시그널이 없는 회사. 예시원료: 허가 제품이 없는 회사.
   · 가상약품·가상메디: 전체 수보다 적게 불러온 회사("342개 중 2개만 조회됨").
   주소 끝 ?mc=guest·new·slow·error·late·stale·nosave·none·five·off 로 로그인 전·등록 전·느린 응답·오류·부분 자료·밀린 수집·저장 실패·시그널 없음·공고 다섯 건·허가 목록에서 찾지 못한 제품을 본다.
   ?mc=world·many·fail·behind·miss·label·us·api·cmo 는 해외 허가 제품이 있는 회사, 제품 수백 개, 해외 자료 실패, 해외 자료 늦음, 해외 자료만 못 받음, 원 포장 표시 없는 라벨뿐, 미국 회사만 등록, 원료 제조사, 위탁제조사(246·247·250 의 모양). */
(function (root) {
  "use strict";
  var loc = root.location || { hostname: "", search: "" };
  if (/(^|\.)grm-solutions\.com$/.test(loc.hostname)) return;
  var mode = (/[?&]mc=([a-z]+)/.exec(loc.search) || [])[1] || "";
  var KEY = "grm-member-sample";

  var AGENTS = ("암로디핀 로사르탄 텔미사르탄 발사르탄 올메사르탄 칸데사르탄 아토르바스타틴 로수바스타틴 피타바스타틴 에제티미브 메트포르민 글리메피리드 " +
    "시타글립틴 리나글립틴 세티리진 레보세티리진 펙소페나딘 몬테루카스트 라베프라졸 에스오메프라졸 파모티딘 레바미피드 모사프리드 이토프리드 클로피도그렐 " +
    "실로스타졸 아픽사반 리바록사반 도네페질 메만틴 가바펜틴 프레가발린 레베티라세탐 에스시탈로프람 세르트랄린 쿠에티아핀 졸피뎀 이부프로펜 덱시부프로펜 " +
    "록소프로펜 세레콕시브 아세클로페낙 트라마돌 아세트아미노펜 에페리손 탐스로신 솔리페나신 피나스테리드 타다라필 실데나필").split(" ");
  var EN = ("Amlodipine Losartan Telmisartan Valsartan Olmesartan Candesartan Atorvastatin Rosuvastatin Pitavastatin Ezetimibe Metformin Glimepiride " +
    "Sitagliptin Linagliptin Cetirizine Levocetirizine Fexofenadine Montelukast Rabeprazole Esomeprazole Famotidine Rebamipide Mosapride Itopride Clopidogrel " +
    "Cilostazol Apixaban Rivaroxaban Donepezil Memantine Gabapentin Pregabalin Levetiracetam Escitalopram Sertraline Quetiapine Zolpidem Ibuprofen Dexibuprofen " +
    "Loxoprofen Celecoxib Aceclofenac Tramadol Acetaminophen Eperisone Tamsulosin Solifenacin Finasteride Tadalafil Sildenafil").split(" ");
  var rows = [], no = 0, codes = [];
  // 가상 제품의 성분 코드 — 같은 이름은 같은 코드.
  function code(n) { if (codes.indexOf(n) < 0) codes.push(n); return "M" + (999000 + codes.indexOf(n)); }
  function add(name, en, api, apiEn, ex, x) {
    no++;
    var r = {
      item_seq: String(999000000 + no), item_name: "예시" + name, item_eng_name: "Yesi " + en,
      entp_name: no % 6 === 0 ? "예시제약(주) 오창공장" : "예시제약(주)", entp_eng_name: "Yesi Pharm", entp_no: no % 6 === 0 ? "90002" : "90001",
      item_permit_date: String(2002 + no % 20) + "0418", cnsgn_manuf: no % 2 === 0 ? "예시바이오(주)" : "",
      etc_otc: no % 4 === 0 ? "일반의약품" : "전문의약품", chart: "흰색의 정제",
      material_raw: "총량 : " + ((x || {}).pack_unit ? "1밀리리터" : "1정") + " 중|성분명 : " + api + "|분량 : 10|단위 : 밀리그램|규격 : KP|성분정보 : ",
      storage_method: "기밀용기, 실온보관", valid_term: "제조일로부터 36 개월", pack_unit: "30정/병, 100정/병",
      permit_kind: "허가", cancel_date: "", cancel_name: "정상", change_date: "20250903",
      change_history_raw: "용법용량변경, 2025-09-03/사용상주의사항변경(부작용포함), 2021-04-12/제품명칭변경, 2016-02-01",

      main_ingr_raw: "[S" + (1000 + no) + "]" + api, ingr_raw: ex.map(function (n) { return "[" + code(n) + "]" + n; }).join("|"), main_ingr_eng: apiEn
    };
    Object.keys(x || {}).forEach(function (k) { r[k] = x[k]; });
    r.make_material_flag = "완제의약품";
    rows.push(r);
  }
  var SUSP = ["농글리세린", "백당", "시트르산수화물", "정제수"], TAB = ["유당수화물", "미결정셀룰로오스", "스테아르산마그네슘"];
  var liquid = { chart: "흰색의 균질한 현탁액", pack_unit: "500밀리리터/병" };
  add("케토프로펜겔", "Ketoprofen Gel", "케토프로펜", "Ketoprofen", ["카보머940", "에탄올", "트롤아민", "정제수"], { chart: "무색의 투명한 겔" });
  add("수크랄페이트현탁액", "Sucralfate Suspension", "수크랄페이트", "Sucralfate", ["카보머934P", "백당", "정제수"], liquid);
  add("나프록센현탁액", "Naproxen Suspension", "나프록센", "Naproxen", ["카보머"].concat(SUSP), liquid);
  add("디클로페낙겔", "Diclofenac Gel", "디클로페낙", "Diclofenac", ["카보머", "프로필렌글리콜", "정제수"], { chart: "흰색의 겔" });
  add("에스신겔", "Escin Gel", "에스신", "Escin", ["카르복시비닐폴리머", "에탄올", "정제수"], { chart: "무색의 겔" });
  add("피록시캄겔", "Piroxicam Gel", "피록시캄", "Piroxicam", ["카보머", "에탄올", "정제수"], { chart: "노란색의 겔" });
  add("트로메타몰점안겔", "Tromethamol Ophthalmic Gel", "트로메타몰", "Tromethamol", ["카보머974P", "주사용수"], { chart: "무색의 점안겔" });
  add("텔미암로정", "Telmiamlo Tab.", "텔미사르탄|[S9]암로디핀베실산염", "Telmisartan/Amlodipine Besylate", TAB);
  "이부프로펜 아세트아미노펜 덱시부프로펜 암브록솔 레보세티리진 세티리진 케토티펜 에르도스테인 아세틸시스테인 클로르페니라민 몬테루카스트 돔페리돈 시메티콘 락툴로오스".split(" ")
    .forEach(function (a, i) {
      add(a + "시럽", ["Ibuprofen", "Acetaminophen", "Dexibuprofen", "Ambroxol", "Levocetirizine", "Cetirizine", "Ketotifen", "Erdosteine", "Acetylcysteine", "Chlorpheniramine", "Montelukast", "Domperidone", "Simethicone", "Lactulose"][i] + " Syrup",
        a, ["Ibuprofen", "Acetaminophen", "Dexibuprofen", "Ambroxol", "Levocetirizine", "Cetirizine", "Ketotifen", "Erdosteine", "Acetylcysteine", "Chlorpheniramine", "Montelukast", "Domperidone", "Simethicone", "Lactulose"][i], SUSP, liquid);
    });
  var inj = ["케토롤락", "온단세트론", "라니티딘"].map(function (a, i) {
    add(a + "주사액", ["Ketorolac", "Ondansetron", "Ranitidine"][i] + " Injection", a, ["Ketorolac", "Ondansetron", "Ranitidine"][i], ["염화나트륨", "주사용수"], { chart: "무색의 투명한 액", pack_unit: "2밀리리터/앰플, 10앰플/상자" });
    return rows[rows.length - 1].item_seq;
  });
  function day(n) { return new Date(Date.now() + 9 * 3600000 + n * 86400000).toISOString().slice(0, 10); }
  for (var s = 0; rows.length < 565; s++) {
    for (var a = 0; a < AGENTS.length && rows.length < 565; a++) {
      var mg = [5, 10, 20, 40, 80, 100, 200, 15, 25, 50, 75, 150][s], x = {};
      if (rows.length >= 512) x = rows.length % 3 ? { cancel_name: "유효기간만료", cancel_date: "20240630" } : { cancel_name: "취하", cancel_date: "20230211" };
      add(AGENTS[a] + "정" + mg + "밀리그램", EN[a] + " Tab. " + mg + "mg", AGENTS[a], EN[a], rows.length === 60 ? [] : (a % 4 === 0 ? TAB.concat("히프로멜로오스") : TAB), x);
    }
  }
  // 최근 30일의 허가 변경 — 새 허가 1건, 만료 1건
  rows[73].item_permit_date = rows[73].change_date = day(-5).replace(/-/g, ""); rows[73].change_history_raw = "";
  rows[513].cancel_date = day(-8).replace(/-/g, "");
  var bio = rows.slice(30, 39).map(function (r, i) {
    var c = {}; Object.keys(r).forEach(function (k) { c[k] = r[k]; });
    c.item_seq = String(998000001 + i); c.item_name = r.item_name.replace("예시", "예시바이오"); c.item_eng_name = r.item_eng_name.replace("Yesi", "Yesi Bio");
    c.entp_name = "예시바이오(주)"; c.entp_no = "90011"; return c;
  });
  // 식약처 허가 자료의 여러 칸 꼴(코드 겹침, 여러 성분, 빈 칸, 날짜 꼴 둘)을 담은 줄. 회사, 제품, 번호, 날짜, 분량은 모두 가상이다.
  var SHAPES = [
    { item_seq: "997000001", item_name: "가상기침시럽(수출용)", item_eng_name: "Gasang Cough Syrup(for export)", entp_name: "가상약품(주)", entp_no: "90031", item_permit_date: "19690109", cnsgn_manuf: "", etc_otc: "일반의약품", chart: "주황색의 투명액체   ",
      material_raw: "총량 : 100밀리리터중|성분명 : 염산노스카핀|분량 : 120|단위 : 밀리그램|규격 : KP|성분정보 : ;총량 : 100밀리리터중|성분명 : 말레인산클로르페니라민|분량 : 25|단위 : 밀리그램|규격 : KP|성분정보 : ;총량 : 100밀리리터중|성분명 : 디엘 염산메칠에페드린|분량 : 250|단위 : 밀리그램|규격 : KP|성분정보 : ;총량 : 100밀리리터중|성분명 : 구아야콜설폰산칼륨|분량 : 600|단위 : 밀리그램|규격 : KP|성분정보 : ",
      storage_method: "기밀용기", valid_term: "제조일로부터 60 개월", pack_unit: "30,75,120,500밀리리터(의료보험용: 500밀리리터) ", permit_kind: "허가", cancel_date: "", cancel_name: "정상", change_date: "20141226",
      change_history_raw: "사용상주의사항변경(부작용포함), 2014-12-26/용법용량변경, 2014-12-26/사용상주의사항변경(부작용포함), 2014-02-23/용법용량변경, 2014-02-23/제품명칭변경, 2013-01-17",
      atc_code: "R05FA02",
      main_ingr_raw: "[M040060]염산노스카핀|[M040616]말레인산클로르페니라민|[M050059]구아야콜설폰산칼륨|[M207450]디엘 염산메칠에페드린",
      ingr_raw: "[M007131]정제수|[M040043]글리세린|[M040046]아미노초산|[M040160]P-옥시안식향산메칠|[M040426]염화나트륨|[M040735]P-옥시안식향산프로필|[M050521]바닐린|[M089972]체리엣센스|[M096245]에데트산나트륨|[M101350]구연산|[M207642]백당|[M236261]염산|[M240301]황색5호|[M240795]레몬에센스|[M284425]에탄올(95)",
      main_ingr_eng: "Chlorpheniramine Maleate/DL-Methylephedrine Hydrochloride/Noscapine Hydrochloride/Potassium Guaiacolsulfonate" },
    { item_seq: "997000002", item_name: "가상니트로푸라존연고", item_eng_name: "Gasang Nitrofurazone Oint.", entp_name: "가상약품(주)", entp_no: "90031", item_permit_date: "19730328", cnsgn_manuf: "가상위탁주식회사", etc_otc: "일반의약품", chart: "황색의 불투명한 연고제",
      material_raw: "총량 : 1그램 중|성분명 : 니트로푸라존|분량 : 2|단위 : 밀리그램|규격 : 영국약전80|성분정보 :", storage_method: "기밀용기,실온보관", valid_term: "제조일로부터 36 개월", pack_unit: "450그램/통", permit_kind: "신고", cancel_date: "", cancel_name: "정상", change_date: "20010108",
      change_history_raw: "효능효과변경, 2001-01-08/용법용량변경, 2001-01-08/사용상주의사항변경(부작용포함), 2001-01-08/저장방법 및 유효기간(사용기간)변경, 1984-07-11",
      atc_code: "D08AF01",
      main_ingr_raw: "[M040066]니트로푸라존", ingr_raw: "[M007131]정제수|[M080697]소르비탄모노라우레이트|[M090157]소르비탄모노스테아레이트|[M218411]폴리에칠렌글리콜 4000|[M240788]폴리에칠렌글리콜400", main_ingr_eng: "Nitrofurazone" },
    { item_seq: "997000003", item_name: "가상산화마그네슘정250밀리그람", item_eng_name: "Gasang Magnesium Oxide Tab.250mg", entp_name: "가상메디(주)", entp_no: "90041", item_permit_date: "19860619", cnsgn_manuf: "", etc_otc: "일반의약품", chart: "백색의 원형정제",
      material_raw: "총량 : 1정(290밀리그램) 중|성분명 : 산화마그네슘|분량 : 250|단위 : 밀리그램|규격 : USP|성분정보 :", storage_method: "밀폐용기, 실온(1~30℃)보관", valid_term: "제조일로부터 36 개월", pack_unit: "1000정/병", permit_kind: "신고", cancel_date: "", cancel_name: "정상", change_date: "20150324",
      change_history_raw: "용법용량변경, 2015-03-24/사용상주의사항변경(부작용포함), 2015-03-24/사용상주의사항변경(부작용포함), 2008-06-01", atc_code: "A02AA02",
      main_ingr_raw: "[M040262]산화마그네슘", ingr_raw: "[M040531]젤라틴|[M204045]포비돈K30|[M223374]카르복시메틸셀룰로오스칼슘|[M223556]스테아르산마그네슘", main_ingr_eng: "Magnesium Oxide" },
    { item_seq: "997000004", item_name: "가상메코발라민캅셀500마이크로그람(메코발라민)(수출명:가상비캡슐)(수출용)", item_eng_name: "Gasang Mecobalamin Cap.500mcg (Mecobalamin)(For Export)", entp_name: "가상메디(주)", entp_no: "90041", item_permit_date: "19870506", cnsgn_manuf: "(주)가상위탁, 가상제조(주)", etc_otc: "일반의약품", chart: "적색반점이 있는 백색　또는 엷은 적색의 분말이 든 상하 적색 캅셀제",
      material_raw: "총량 : 밀리그램262밀리그램|성분명 : 메코발라민|분량 : 500|단위 : 마이크로그램|규격 : JP|성분정보 : ;총량 : 밀리그램326밀리그램|성분명 : 메코발라민|분량 : 500|단위 : 마이크로그램|규격 : JP|성분정보 :", storage_method: "차광기밀용기, 실온보관", valid_term: "제조일로부터 36 개월", pack_unit: "30캡슐/병, 300캡슐/병, 50캡슐(10캡슐/PTPX5), 100캡슐(10캡슐/PTPX10) ", permit_kind: "신고", cancel_date: "", cancel_name: "정상", change_date: "20200326",
      change_history_raw: "제품명칭변경, 2020-03-26/성상변경, 2006-05-09/효능효과변경, 2005-02-13", atc_code: "B03BA05",
      main_ingr_raw: "[M050436]메코발라민|[M050436]메코발라민", ingr_raw: "[M071119]전분글리콜산나트륨|[M071119]전분글리콜산나트륨|[M089598]캡슐|[M089598]캡슐|[M223367]유당수화물|[M223556]스테아르산마그네슘|[M244534]스테아르산마그네슘|[M244712]콜로이드성이산화규소|[M244712]콜로이드성이산화규소|[M254581]유당수화물|[M254581]유당수화물", main_ingr_eng: "Mecobalamin" },
    // 아래 3줄은 허가/신고, 성분 코드 칸이 빈 꼴이다.
    { item_seq: "997000005", item_name: "가상아미카신주250mg(아미카신황산염)", entp_name: "가상메디(주)", entp_no: "90041", item_permit_date: "1991-10-01", cancel_name: "정상", change_date: "2022-09-22", cnsgn_manuf: "가상제조(주)", etc_otc: "전문의약품", chart: "무색 내지 미황색의 투명한 액이 충진된 무색투명한 앰플제",
      material_raw: "총량 : 1mL 중|성분명 : 아미카신황산염|분량 : 125.0|단위 : 밀리그램|규격 : 별규", main_ingr_raw: "아미카신황산염", ingr_raw: "황산|주사용수|시트르산나트륨수화물|아황산수소나트륨", change_history_raw: "사용상주의사항변경(부작용포함), 2022-09-22/사용상주의사항변경(부작용포함), 2021-03-12/성상변경, 2016-01-01/제품명칭변경, 2014-06-27" },
    { item_seq: "997000006", item_name: "가상세포탁심주2g(세포탁심나트륨)", entp_name: "가상메디(주)", entp_no: "90041", item_permit_date: "2006-10-26", cancel_name: "정상", change_date: "2023-09-20", cnsgn_manuf: "(주)가상위탁", etc_otc: "전문의약품", chart: "흰색~엷은 황백색의 결정성 분말이 든 바이알",
      material_raw: "총량 : 1바이알 중|성분명 : 세포탁심나트륨|분량 : 2|단위 : 그램|규격 : 별규", main_ingr_raw: "세포탁심나트륨", ingr_raw: "", change_history_raw: "사용상주의사항변경(부작용포함), 2023-09-20/성상변경, 2019-02-23/저장방법 및 유효기간(사용기간)변경, 2019-02-23/사용상주의사항변경(부작용포함), 2018-12-27" },
    // 공고 목록에 있지만 공고 뒤 취하된 제품 — 목록과 상태를 함께 봐야 하는 까닭.
    { item_seq: "997000007", item_name: "가상디클로페낙주2mL(디클로페낙β-디메틸아미노에탄올)", entp_name: "가상메디(주)", entp_no: "90041", item_permit_date: "2000-07-15", cancel_name: "취하", cancel_date: "2026-04-10", change_date: "2024-04-24", cnsgn_manuf: "가상위탁주식회사", etc_otc: "전문의약품", chart: "무색~연한 노란색의 투명한 액이 든 갈색의 앰플주사제",
      material_raw: "총량 : 1밀리리터 중|성분명 : 디클로페낙β-디메틸아미노에탄올|분량 : 45|단위 : 밀리그램|규격 : KP", main_ingr_raw: "디클로페낙β-디메틸아미노에탄올", ingr_raw: "프로필렌글리콜|주사용수|리도카인|D-만니톨|벤질알코올|아황산수소나트륨|수산화나트륨", change_history_raw: "사용상주의사항변경(부작용포함), 2024-04-24/사용상주의사항변경(부작용포함), 2023-05-03" }
  ];

  SHAPES.slice(0, 4).forEach(function (r) { r.make_material_flag = "완제의약품"; });
  function links(seq) {
    var o = {};
    // 첨부문서는 열리는 것을 확인한 제품에만 잇는다 — 표본에서는 한 제품.
    ["ee", "ud", "nb", "ii"].forEach(function (k) {
      if (k !== "ii" || seq === "997000004") o[k] = "https://nedrug.mfds.go.kr/pbp/cmn/pdfDownload/" + seq + "/" + k.toUpperCase();
    });
    return o;
  }

  function company(id, name, en, entps, list, total, former) {
    return { info: { id: id, name: name, name_en: en, former: former || [], entps: entps, total: total || list.length,
      active: total ? null : list.filter(function (r) { return r.cancel_name === "정상"; }).length,
      reps: list.slice(0, 3).map(function (r) { return { name: r.item_name, name_en: r.item_eng_name }; }) }, rows: list, total: total || list.length };
  }
  var DB = [
    company("s1", "예시제약(주)", "Yesi Pharm Co., Ltd.", [{ no: "90001", name: "예시제약(주)" }, { no: "90002", name: "예시제약(주) 오창공장" }], rows, 0, ["예시약품공업(주)"]),
    company("s2", "예시바이오(주)", "Yesi Bio Inc.", [{ no: "90011", name: "예시바이오(주)" }], bio),
    company("s3", "예시원료(주)", "Yesi Chemical", [{ no: "90021", name: "예시원료(주)" }], []),
    company("a1", "가상약품(주)", "Gasang Pharm", [{ no: "90031", name: "가상약품(주)" }], SHAPES.slice(0, 2), 342),
    company("a2", "가상메디(주)", "Gasang Medi", [{ no: "90041", name: "가상메디(주)" }], SHAPES.slice(2), 312),
    company("s4", "예시한방(주)", "", [{ no: "-", name: "예시한방(주)" }], [])
  ];
  DB[5].info.permits = false; DB[5].info.recalls = 1; DB[5].info.actions = 2; DB[5].info.certs = 3; DB[5].info.cert_kinds = ["원료의약품"];   // 허가 자료에 없고 회수·처분만 받은 업체
  function find(id) { return DB.filter(function (c) { return c.info.id === id; })[0]; }

  var GRADES = ["934", "934P", "940", "941", "1342"].map(function (g) { return { v: g, ko: g, en: g, hit: true, swap: { "934P": "974P, 5984", "940": "980" }[g] }; })
    .concat(["971P", "974P", "980", "981", "5984"].map(function (g) { return { v: g, ko: g, en: g, need: "제조원 확인 필요", need_en: "Confirm with the manufacturer" }; }));
  var STUDY = {"id": "track", "label": "시험 종류", "label_en": "Study type", "need": "시험 종류 확인 필요", "need_en": "Confirm the study type", "options": [{"v": "bioequivalence", "ko": "생물학적동등성시험", "en": "Bioequivalence study", "track": "bioequivalence"}, {"v": "in_vitro", "ko": "생체외시험", "en": "In vitro study", "track": "in_vitro"}, {"v": "done", "ko": "시험을 이미 마침", "en": "Testing already completed", "track": "done"}]};
  var TARGET = {"id": "target", "label": "재평가 대상 여부", "label_en": "Re-evaluation target", "need": "제품명과 업체명 일치, 확인 필요", "need_en": "Product and company names match: please confirm", "options": [{"v": "yes", "ko": "대상", "en": "Target", "hit": true}, {"v": "no", "ko": "대상 아님", "en": "Not a target", "hit": false}]};
  var SUBMISSION = {"id": "track", "label": "제출 자료", "label_en": "Submission", "need": "제출 자료 확인 필요", "need_en": "Confirm the submission", "options": [{"v": "data", "ko": "자료 제출", "en": "Submit data", "track": "data"}, {"v": "plan", "ko": "계획서 제출", "en": "Submit a plan", "track": "plan"}]};
  var CARB = { "카보머": "carbomer", "카르보머": "carbomer", "카르복시비닐폴리머": "carboxyvinyl polymer" };
  var SIGNALS = [
    { id: "sample-notice", kind_code: "reevaluation", kind: "의약품동등성 재평가", kind_en: "Equivalence re-evaluation", src: "가상의 공고", src_en: "Not a real notice", url: "https://example.com/notice-1", title: "주사제 동등성 재평가 자료 제출", title_en: "Injectables: equivalence re-evaluation submissions",
      summary: "", summary_en: "", published: day(-120), match: { seqs: inj }, asks: [STUDY],
      stages: [{"due": day(-45), "key": "application", "label": "신청서·생물학적동등성시험계획서", "label_en": "Application and bioequivalence study protocol", "track": "bioequivalence"}, {"due": day(-45), "key": "done_report", "label": "결과보고서(시험을 이미 마친 업체)", "label_en": "Study report where testing is already complete", "track": "done"}, {"due": day(-15), "key": "in_vitro", "label": "신청서·생체외시험 결과보고서", "label_en": "Application and in vitro study report", "track": "in_vitro"}, {"due": day(3), "key": "bioequivalence", "label": "생물학적동등성시험 결과보고서", "label_en": "Bioequivalence study report", "track": "bioequivalence"}] },
    { id: "sample-notice-2", kind_code: "reevaluation", kind: "의약품 재평가", kind_en: "Drug re-evaluation", src: "가상의 공고", src_en: "Not a real notice", url: "https://example.com/notice-2", title: "시럽제 재평가 자료 제출", title_en: "Syrups: re-evaluation submissions",
      summary: "", summary_en: "", published: day(-60), match: { check_seqs: [rows[14].item_seq] }, asks: [TARGET, SUBMISSION],
      stages: [{"due": day(16), "key": "data", "label": "신청서·임상시험성적 자료 또는 생체외시험 결과보고서", "label_en": "Application with clinical data or in vitro study report", "track": "data"}, {"due": day(16), "key": "plan", "label": "신청서·임상시험계획서", "label_en": "Application with clinical trial plan", "track": "plan"}, {"due": null, "key": "plan_result", "label": "임상시험 결과", "label_en": "Clinical trial results", "track": "plan", "due_text": "제출기한은 계획서 검토 결과 통보 때 정해짐", "due_text_en": "Deadline set when the plan review result is notified"}] },
    // 식약처 공고 꼴의 가상 공고 두 건 — 취하된 제품만 걸린 것과 정상 제품이 걸린 것.
    {"id": "sample-mfds-1", "kind_code": "reevaluation", "kind": "의약품동등성 재평가", "kind_en": "Equivalence re-evaluation", "src": "식약처 공고 제2026-가상1호", "src_en": "MFDS Notice 2026-sample-1", "title": "2026년도 의약품동등성 재평가 변경공고", "title_en": "2026 drug equivalence re-evaluation (amended notice)", "summary": "", "summary_en": null, "published": "2026-03-30", "url": "https://example.com/notice-3", "ref": false, "stages": [{"key": "application", "due": "2026-03-31", "label": "신청서·생물학적동등성시험계획서", "label_en": "Application and bioequivalence study protocol", "track": "bioequivalence"}, {"key": "done_report", "due": "2026-03-31", "label": "결과보고서(시험을 이미 마친 업체)", "label_en": "Study report where testing is already complete", "track": "done"}, {"key": "in_vitro", "due": "2026-06-30", "label": "신청서·생체외시험 결과보고서", "label_en": "Application and in vitro study report", "track": "in_vitro"}, {"key": "bioequivalence", "due": "2026-12-31", "label": "생물학적동등성시험 결과보고서", "label_en": "Bioequivalence study report", "track": "bioequivalence"}], "asks": [STUDY], "match": {"seqs": ["997000007"]}},
    {"id": "sample-mfds-2", "kind_code": "reevaluation", "kind": "의약품동등성 재평가", "kind_en": "Equivalence re-evaluation", "src": "식약처 공고 제2026-가상2호", "src_en": "MFDS Notice 2026-sample-2", "title": "2027년도 의약품동등성 재평가 실시 공고", "title_en": "2027 drug equivalence re-evaluation", "summary": "", "summary_en": null, "published": "2026-10-30", "url": "https://example.com/notice-4", "ref": false, "stages": [{"key": "application", "due": "2027-03-31", "label": "신청서·생물학적동등성시험계획서", "label_en": "Application and bioequivalence study protocol", "track": "bioequivalence"}, {"key": "done_report", "due": "2027-03-31", "label": "결과보고서(시험을 이미 마친 업체)", "label_en": "Study report where testing is already complete", "track": "done"}, {"key": "in_vitro", "due": "2027-06-30", "label": "신청서·생체외시험 결과보고서", "label_en": "Application and in vitro study report", "track": "in_vitro"}, {"key": "bioequivalence", "due": "2027-12-31", "label": "생물학적동등성시험 결과보고서", "label_en": "Bioequivalence study report", "track": "bioequivalence"}], "asks": [STUDY], "match": {"seqs": ["997000005", "997000006"]}},
    { id: "carbomer", kind: "원료 규제", kind_en: "Ingredient", src: "미국약전(USP)", src_en: "United States Pharmacopeia (USP)", tag: "USP 수재 삭제 공지", tag_en: "USP omission notice", url: "https://www.uspnf.com/notices/carbomer-omission-ext-imp-date-pub-annc-20240201", title_short: "카보머 5개 등급 USP 수재 삭제", title_short_en: "USP omission of five carbomer grades", title: "카보머 934·934P·940·941·1342 등급, USP 수재 삭제", title_en: "USP omission of carbomer grades 934, 934P, 940, 941 and 1342",
      summary: "", summary_en: "", published: "2024-02-01", due: "2026-08-01", due_label: "삭제일", due_label_en: "Omission date",
      match: { families: [{ stems: ["카보머", "카르보머", "카르복시비닐폴리머", "카복시비닐폴리머", "카보머호모폴리머", "카보머인터폴리머", "카보머공중합체", "카보머호머폴리머", "카르보머스", "Carbomer"], ask: "grade" }], en: CARB },
      asks: [{ id: "grade", label: "사용 등급", label_en: "Grade used", listed: "삭제 공지 등급", listed_en: "grade listed for omission", mark: "삭제 공지", mark_en: "Omission announced", column: "USP 수재", column_en: "USP–NF", swap: "Lubrizol 권고 대체 등급", swap_en: "Replacement listed by Lubrizol", options: GRADES }],
      tables: [{ title: "USP-NF 카보머 항목", title_en: "Carbomer monographs in USP–NF", head: [{ text: "항목", text_en: "Monograph" }, { text: "USP–NF" }], rows: [
        [{ text: "934 · 934P · 940 · 941 · 1342", sub: "벤젠으로 제조", sub_en: "Made with benzene" }, { text: "삭제 공지", text_en: "Omission announced", cut: true }],
        [{ text: "Homopolymer · Copolymer · Interpolymer" }, { text: "유지", text_en: "Retained", sub: "벤젠 2 ppm 이하", sub_en: "Benzene not more than 2 ppm" }]] },
        { after: true, head: [{ text: "제형", text_en: "Dosage form" }, { text: "비슷한 양으로 교체", text_en: "Similar amount" }, { text: "그 밖의 변경", text_en: "Other changes" }, { text: "시험 자료", text_en: "Data" }], rows: [
          [{ text: "겔제", text_en: "Topical gel" }, { text: "CBE-30" }, { text: "PAS" }, { text: "체외방출시험(IVRT)", text_en: "In vitro release test (IVRT)" }],
          [{ text: "경구 현탁제", text_en: "Oral suspension" }, { text: "CBE-30", sub: "같은 양일 때", sub_en: "Same amount only" }, { text: "PAS" }, { text: "가속 안정성 3개월 1배치, 장기 안정성 1배치", text_en: "Accelerated stability, 3 months, 1 batch; long-term stability, 1 batch" }]] }],
      steps_for: "FDA 지침, 미국에 파는 제품이 있을 때", steps_for_en: "FDA guidance, if you market products in the US",
      steps: [{ text: "벤젠 없이 제조한 등급으로 대체", text_en: "Replace with a grade made without benzene", sub: "화학 조성과 물리적 특성이 비슷한 등급", sub_en: "Similar chemical composition and physical properties" },
        { text: "벤젠 2 ppm 초과 배치는 출하하지 않기", text_en: "Do not release batches above 2 ppm benzene", sub: "유통 중인 배치는 FDA와 자발적 회수 협의", sub_en: "Discuss a voluntary recall with FDA for batches on the market" }],
      refs: [{ kr: true, org: "식약처 행정처분, 의약외품", org_en: "MFDS action, quasi-drug", text: "손소독 겔의 에탄올·카보머 원료시험 일부 미실시, 품목 제조업무정지 3개월", text_en: "Hand sanitizer gel: ethanol and carbomer raw material tests partly skipped, three-month suspension of the product", date: "2026-05-04", note: "식약처 공개 종료 2026-11-17", note_en: "MFDS posting ended 2026-11-17" },
        { kr: true, org: "확인하지 못한 항목", org_en: "Not confirmed", text: "식약처의 카보머 등급 전환 공지\n대한민국약전 카보머 항 개정 여부", text_en: "An MFDS notice on carbomer grades\nA change to the Korean Pharmacopoeia monograph" },
        { org: "USP", text: "삭제일을 2026-08-01로 연기", text_en: "Omission date moved to 2026-08-01", date: "2024-02-01", url: "https://www.uspnf.com/notices/carbomer-omission-ext-imp-date-pub-annc-20240201" },
        { org: "FDA", text: "벤젠으로 제조한 카보머의 대체 지침", text_en: "Guidance on replacing carbomers made with benzene", date: "2023-12", url: "https://www.fda.gov/media/175083/download" },
        { org: "USP", text: "카보머 삭제 예고", text_en: "Notice of intent to omit", date: "2022-11-18", url: "https://www.uspnf.com/notices-carbomer-omissions-20221118" },
        { org: "Lubrizol", text: "카보폴 등급별 대체 표", text_en: "Carbopol grade replacement table", url: "https://www.lubrizol.com/industries/healthcare/pharmaceuticals/regulatory" }] },
    { id: "glycerin", ref: true, kind: "경고서한", kind_en: "Warning letter", src: "FDA 경고서한, 21 CFR 211.84(a)", src_en: "FDA warning letter, 21 CFR 211.84(a)", url: "https://www.fda.gov/inspections-compliance-enforcement-and-criminal-investigations/warning-letters/sss-company-738500-international", title: "글리세린을 DEG·EG 확인시험 없이 사용", title_en: "Glycerin used without DEG and EG identity testing",
      summary: "공급업체 시험성적서만 보고 글리세린을 사용한 제조소에 21 CFR 211.84(a) 위반을 지적했습니다.", summary_en: "A manufacturer was cited under 21 CFR 211.84(a) for releasing glycerin on the supplier's certificate alone.",
      published: "2026-12-22", match: { excipients: ["글리세린", "농글리세린"], en: { "글리세린": "glycerin", "농글리세린": "concentrated glycerin" } } },
    { id: "action-firm", kind_code: "action", kind: "행정처분", kind_en: "Administrative action", src: "식약처 행정처분", src_en: "MFDS action", url: "https://example.com/action-1", title: "[행정처분] 전 제조업무정지 1개월(2027. 1. 11. ~ 2027. 2. 10.) — 예시제약(주)", title_en: "All manufacturing suspended for one month",
      summary: "제조기록서 일부 거짓 작성", summary_en: "Part of the batch records falsified", published: "2026-12-10", reach: ["firm"], match: {} },
    { id: "recall-own", kind_code: "recall", kind: "회수", kind_en: "Recall", src: "식약처 회수", src_en: "MFDS recall", url: "https://example.com/recall-1", title: "예시케토티펜시럽 회수", title_en: "Yesi Ketotifen Syrup recall",
      lines: [{ text: "제조번호 SB24011, SB24012", text_en: "Lots SB24011, SB24012" }], summary: "안정성 시험 일부 항목(함량) 부적합", summary_en: "Out-of-specification assay result in stability testing", published: "2026-12-18", match: { seqs: [rows[14].item_seq] } },
    { id: "ibuprofen", ref: true, kind: "회수", kind_en: "Recall", src: "FDA 회수 Class II", src_en: "FDA recall, Class II", url: "https://api.fda.gov/drug/enforcement.json?search=recall_number:%22D-0205-2027%22", title: "이부프로펜 800 mg 정 회수, 알루미늄 입자", title_en: "Ibuprofen 800 mg tablets recalled: aluminum particles",
      summary: "정제 표면에서 알루미늄 입자 확인", summary_en: "Aluminum particles found on the tablet surface", published: "2026-12-16", match: { actives: ["이부프로펜"], form: "정제", form_en: "tablet" } },
    { id: "carbomer-kr", ref: true, kind: "행정처분", kind_en: "Administrative action", src: "식약처 행정처분, 의약외품", src_en: "MFDS action, quasi-drug", url: "https://nedrug.mfds.go.kr/pbp/CCBAO01/getItem?dispsApplySeq=2026003114", title: "손소독 겔의 에탄올·카보머 원료시험 일부 미실시, 품목 제조업무정지 3개월", title_en: "Hand sanitizer gel: ethanol and carbomer raw material tests partly skipped, three-month suspension of the product", closed: "2026-11-17", closed_by: "식약처", closed_by_en: "MFDS",
      summary: "", summary_en: "", published: "2026-05-04", match: { families: [{ stems: ["카보머", "카르보머", "카르복시비닐폴리머"], ask: "grade" }], en: CARB } }
  ];

  // 공고 다섯 건이 한 회사에 걸린 모양 — 실제 공고 다섯 건과 같은 단계 꼴(갈래 셋, 갈래 둘과 날짜 없는 단계)이고 제품과 날짜는 가상이다.
  // 허가 목록에서 찾지 못한 제품의 회수, 다른 업체가 받은 처분에 이어진 확인 필요 제품
  function off() {
    return SIGNALS.concat({ id: "action-api", kind_code: "action", kind: "행정처분", kind_en: "Administrative action", src: "식약처 행정처분", src_en: "MFDS action", url: "https://example.com/action-5", title: "[행정처분] 해당 원료의약품 제조업무정지 1개월(2027. 1. 11. ~ 2027. 2. 10.): 예시나트륨(제20200101-210-J-1호) — 예시제약(주)", title_en: null,
      summary: "제조기록서 일부 항목 미기재", summary_en: null, published: "2026-12-18", reach: ["unlisted_item", "api"], unlisted_items: ["예시나트륨"], match: {} },
      { id: "action-unplaced", kind_code: "action", kind: "행정처분", kind_en: "Administrative action", src: "식약처 행정처분", src_en: "MFDS action", url: "https://example.com/action-6", title: "[행정처분] 해당 품목 제조업무정지 1개월(2027. 1. 11. ~ 2027. 2. 10.)\n * (대상품목) 붙임 참조 — 예시제약(주)", title_en: null,
      summary: "변경허가 없이 제조", summary_en: null, published: "2026-12-17", reach: ["unplaced"], match: {} },
      { id: "recall-off", kind_code: "recall", kind: "회수", kind_en: "Recall", src: "식약처 회수", src_en: "MFDS recall", url: "https://example.com/recall-2", title: "예시감초엑스과립 등 2품목 회수", title_en: "Recall of two herbal granule products",
      summary: "미생물 한도 시험 부적합", summary_en: "Out-of-specification microbial limits", published: "2026-12-21", reach: ["unlisted_item"], unlisted_items: ["예시감초엑스과립", "예시갈근탕엑스과립"], match: {} },
      { id: "action-check", kind_code: "action", kind: "행정처분", kind_en: "Administrative action", src: "식약처 행정처분", src_en: "MFDS action", url: "https://example.com/action-2", title: "[행정처분] 해당 품목 제조업무정지 1개월 — 예시수탁(주)", title_en: "Manufacture of the listed products suspended for one month",
        summary: "제조기록서 일부 항목 미기재", summary_en: "Batch record entries missing", published: "2026-12-20", match: { check_seqs: [rows[14].item_seq, rows[1].item_seq] } },
      { id: "inspection-own", kind_code: "inspection", kind: "실사", kind_en: "GMP inspection", src: "식약처 GMP 실사", src_en: "MFDS GMP inspection", url: "https://example.com/inspection-1", title: "예시제약(주) 오창공장 GMP 실사", title_en: "GMP inspection of the Ochang site",
        inspected_on: "2026-10-13", site: "예시제약(주) 오창공장", observations: 3, document_id: "예시-GMP-2", summary: "", published: "2026-12-19", match: {} });
  }
  // 227 이 주는 모양 그대로 — 자료 셋, 출처는 '식약처', 영문 제목과 사유는 없다.
  function real(firm, at) {
    var src = [{ name: "식약처 허가 자료", name_en: "MFDS product permits", kinds: [], ok_at: at }, { name: "식약처 재평가 공고", name_en: "MFDS re-evaluation notices", kinds: ["term"], ok_at: null },
      { name: "식약처 회수·행정처분", name_en: "MFDS recalls and administrative actions", kinds: ["own"], ok_at: at, held: mode === "held" ? 2 : 0 },
      { name: "식약처 GMP 실사", name_en: "MFDS GMP inspections", kinds: ["inspection"], ok_at: at, held: 0 }];
    var row = function (o) { o.src = "식약처"; o.src_en = "MFDS"; o.title_en = o.summary_en = null; o.ref = false; o.match = {}; return o; };
    var items = mode === "held" || mode === "zero" ? [] : mode === "visit" ? [row({ id: "mfds-raw:visit", kind_code: "inspection", kind: "실사", kind_en: "GMP inspection", title: firm + " GMP 실사", url: "https://example.com/inspection-2", published: "2026-12-15",
      inspected_on: "2026-09-14", site: firm, observations: 2, document_id: "예시/GMP-1", summary: "" })]
      : [row({ id: "mfds-raw:1", kind_code: "recall", kind: "회수", kind_en: "Recall", title: "[회수·판매중지] 예시감초엑스과립 — " + firm, url: "https://example.com/recall-3", published: "2026-12-21", reach: ["unlisted_item"], unlisted_items: ["예시감초엑스과립"], summary: "미생물 한도 시험 부적합" }),
        row({ id: "mfds-raw:2", kind_code: "action", kind: "행정처분", kind_en: "Administrative action", title: "[행정처분] 전 제조업무정지 1개월(2027. 1. 11. ~ 2027. 2. 10.) — " + firm, url: "https://example.com/action-3", published: "2026-12-10", reach: ["firm"], summary: "제조기록서 일부 거짓 작성" }),
        row({ id: "mfds-raw:3", kind_code: "action", kind: "행정처분", kind_en: "Administrative action", title: "[행정처분] 해당 품목 제조업무정지 15일 — " + firm, url: "https://example.com/action-4", published: "2026-08-03", reach: ["unlisted_item"], unlisted_items: ["예시갈근탕엑스과립"], summary: "원료 시험 일부 미실시" })];
    return { sources: src, items: items };
  }
  function five() {
    var pick = function (n) { return rows.slice(n, n + 3).map(function (r) { return r.item_seq; }); }, base = SIGNALS.slice(0, 2);
    return SIGNALS.concat([[40, 93, 0], [50, 35, 1], [60, -100, 0]].map(function (x, i) {
      var b = base[x[2]], c = {}, last = b.stages.reduce(function (d, y) { return y.due > d ? y.due : d; }, ""), by = x[1] * 86400000 - (Date.parse(last) - Date.parse(day(0)));
      Object.keys(b).forEach(function (k) { c[k] = b[k]; });
      c.id = "sample-notice-" + (i + 3); c.title = "가상 공고 " + (i + 3) + ", " + b.title; c.title_en = "Fictional notice " + (i + 3) + ": " + b.title_en; c.match = x[2] ? { check_seqs: pick(x[0]) } : { seqs: pick(x[0]) };
      c.stages = b.stages.map(function (y) { var z = {}; Object.keys(y).forEach(function (k) { z[k] = y[k]; }); if (y.due) z.due = new Date(Date.parse(y.due) + by).toISOString().slice(0, 10); return z; });
      if (i === 1) c.unlinked = 1;
      return c;
    }));
  }

  // ?mc=renew — 245 품목허가 갱신 신청 기한(날짜마다 한 줄). [오늘로부터 날수, 품목 수] — 가장 큰 회사의 모양(날짜·품목 수만, 가상 품목에 붙인다)
  var RENEW = RENEW_SHAPE();
  function RENEW_SHAPE() {
    var l = [], add = function (from, to, dates, items) {
      for (var i = 0; i < dates; i++) l.push([from + Math.round((to - from) * (i + 0.5) / dates), Math.floor(items / dates) + (i < items % dates ? 1 : 0)]);
    };
    add(-360, -3, 18, 50); add(4, 88, 12, 55); add(95, 398, 27, 59);
    return l;
  }
  function renew() {
    var n = 0;
    return RENEW.map(function (x) {
      var due = day(x[0]), seqs = rows.slice(n, n + x[1]).map(function (r) { return r.item_seq; }); n += x[1];
      return { id: "mfds-renew:" + due, kind_code: "renewal", kind: "품목허가 갱신", kind_en: "Licence renewal", src: "식약처", src_en: "MFDS",
        title: "품목허가 갱신 신청 기한", title_en: "Licence renewal application deadline", summary: "", summary_en: null, published: null,
        url: "https://www.data.go.kr/data/15111775/openapi.do", ref: false, match: { seqs: seqs }, firm_keys: ["예시제약"],
        stages: [{ key: "renewal", due: due, label: "갱신 신청 기한", label_en: "Renewal application deadline" }] };
    });
  }

  // 해외 허가 제품(246·249)과 제조소(247) — 모두 가상이다. 주소는 공식 사이트의 첫 화면이다.
  var WORLD = { world: 1, many: 1, fail: 1, us: 1, api: 1, cmo: 1 }[mode], DM = "https://dailymed.nlm.nih.gov/dailymed/", AF = "https://www.accessdata.fda.gov/scripts/cder/daf/", EM = "https://www.ema.europa.eu/en/medicines";
  function ndc(key, name, form, ingr, amount, packs) { return { source: "us_ndc", product_key: key, name: name, form: form, route: [/INJ/.test(form) ? "INTRAVENOUS" : "ORAL"], ingredients: [].concat(ingr), strengths: [].concat(amount), ingredient_ids: [].concat(ingr).map(function () { return "SAMPLE0001"; }), rx_otc: "rx", status: "listed", original_packager: true, packages: packs || ["100 " + form + " in 1 BOTTLE (" + key + "-01)"], url: DM }; }
  function app(no, name, products, more) { var o = { permit_no: no, name: name, permit_holder: "YESI PHARM CO LTD", unmarked: false, generic: products[0].ingredients.join(" and "), kind: no ? no.replace(/\d+/, "") : "OTC MONOGRAPH DRUG", atc: null, approved_on: "2019-08-14", marketed_on: "2019-11-01", products: products }; Object.keys(more || {}).forEach(function (k) { o[k] = more[k]; }); return o; }
  function usList() {
    var l = [app("ANDA999001", "Yesi Sampline Tablets", [ndc("99999-101", "Yesi Sampline Tablets", "TABLET, FILM COATED", "SAMPLINE HYDROCHLORIDE", "10 mg/1"), ndc("99999-102", "Yesi Sampline Tablets", "TABLET, FILM COATED", "SAMPLINE HYDROCHLORIDE", "20 mg/1", ["30 TABLET in 1 BOTTLE (99999-102-30)", "90 TABLET in 1 BOTTLE (99999-102-90)", "500 TABLET in 1 BOTTLE (99999-102-50)", "1000 TABLET in 1 BOTTLE (99999-102-10)"])]),
      app("NDA999003", "Yesi Exemprol Injection", [ndc("99999-301", "Yesi Exemprol Injection", "INJECTION, SOLUTION", "EXEMPROL", "10 mg/mL")]),
      app("ANDA999004", "Yesi Modelix, Trialol and Hypotheticamide Extended-Release Tablets", [ndc("99999-401", "Yesi Modelix", "TABLET, EXTENDED RELEASE", ["MODELIX SODIUM", "TRIALOL FUMARATE", "HYPOTHETICAMIDE"], ["25 mg/1", "5 mg/1", "12.5 mg/1"])]),
      app(null, "Yesi Cooling Patch", [ndc("99999-501", "Yesi Cooling Patch", "PATCH", "EXAMPLOL", "30 mg/1")]),
      app("ANDA999009", "Sampline Hydrochloride", [ndc("99999-901", "Sampline Hydrochloride", "TABLET", "SAMPLINE HYDROCHLORIDE", "10 mg/1")], { unmarked: true })];
    if (mode === "many") for (var i = 0; i < 430; i++) l.push(app("ANDA99" + (1000 + i), EN[i % EN.length] + " Sample " + (i + 1), [ndc("99998-" + (100 + i), "Sample", "TABLET", EN[i % EN.length].toUpperCase() + " SAMPLE", (i % 9 + 1) * 5 + " mg/1")]));
    return l;
  }
  function made(name, firm, roles, date, quote) { return { permit_no: null, name: name, roles: roles, quote: quote || null, label_date: date, labels: [{ product_code: "99997-1", name: name, label_firm: firm, maker_name: "Yesi", roles: roles, quote: quote || null, label_date: date, url: DM }] }; }
  function ago(h) { return new Date(Date.now() - h * 3600000).toISOString(); }
  function world(c) {
    var maker = mode === "api" || mode === "cmo", us = mode === "us", site = { fei: "0000000000", city: "Example-si", state: null, country: "KR" };
    var made1 = [made("Mocktamine Injection", "Placeholder Pharma, Inc.", ["manufacture", "analysis", "pack"], "2026-11-05"), made("Fauxolol Tablets", "Samplewell Generics LLC", ["api_manufacture"], "2026-08-21"), made("Testopril Tablets", "Mockridge Labs, Inc.", [], "2025-10-02", "Manufactured by: Yesi Pharm Co., Ltd., Example-si, Korea")];
    var sig = function (o) { return Object.assign({ level: "company", by: "firm_name", title: null, firm: "Yesi Pharm Co., Ltd.", group: "own", holder: "YESI PHARM CO LTD", permits: [], ndcs: [], products: [], "class": null, reason: null, recall_no: null, lots: null, inspected_on: null, public_findings: null, cfr_refs: [], raw_signal_id: null, doc_id: null, site: null, alert_no: null, listed_as_of: null, url: "https://www.fda.gov/" }, o); };
    return { lists: maker ? [] : [{ country: "US", holder: us ? c.name : "YESI PHARM CO LTD", own: true, status: "active", as_of: day(-1), items: usList() },
        { country: "US", holder: "Yesi America, Inc.", own: false, status: "discontinued", as_of: day(-1), items: [app("ANDA999007", "Yesi Oldamine Capsules", [{ source: "us_drugsfda", product_key: "ANDA999007-001", name: "Yesi Oldamine", form: "CAPSULE", route: ["ORAL"], ingredients: ["OLDAMINE"], strengths: ["50MG"], ingredient_ids: [""], rx_otc: null, status: "Discontinued", original_packager: null, packages: [], url: AF }], { marketed_on: null })] }]
        .concat(us ? [] : [{ country: "EU", holder: "Yesi Europe B.V.", own: false, status: "active", as_of: day(-1), items: [["EMEA/H/C/999001", "Yesimab", "yesimab", "2022-02-10"], ["EMEA/H/C/999002", "Yesilin", "yesilin", "2021-05-18"]].map(function (x) { return { permit_no: x[0], name: x[1], permit_holder: "Yesi Europe B.V.", unmarked: false, generic: x[2], kind: "centralised", atc: "L01XX99", approved_on: x[3], marketed_on: null, products: [{ source: "eu_ema", product_key: x[0], name: x[1], form: null, route: [], ingredients: [x[2]], strengths: [""], ingredient_ids: [""], rx_otc: null, status: "Authorised", original_packager: null, packages: [], url: EM }] }; }) }]),
      made: us ? { rx: [], otc: [] } : { rx: made1, otc: maker ? [] : [made("Examplol Cooling Patch", "Placeholder Consumer Health, Inc.", ["manufacture"], "2026-03-12")] },
      signals: { total: maker ? 0 : 4, recall_from: "2026-05-20", checked: { fda_483: { at: ago(9), late: false }, fda_warning_letter: { at: ago(9), late: false }, fda_recall: { at: us ? day(-5) + "T22:00:00+00:00" : ago(9), late: us }, fda_import_alert: { at: day(0), late: false } }, items: maker ? [] : [
        sig({ id: "openfda:sample", kind: "fda_recall", level: "product", by: "ndc", date: day(-15), title: "Yesi Sampline Tablets 10 mg", permits: ["ANDA999001"], ndcs: ["99999-101"], products: [{ name: "Yesi Sampline Tablets", strengths: ["10 mg/1"] }], "class": "Class II", reason: "Failed dissolution specifications (example)", recall_no: "D-0000-2026", lots: "Lot # YS2401, Exp. 04/2027; YS2402, Exp. 05/2027" }),
        sig({ id: "fda483:sample", kind: "fda_483", date: day(-40), inspected_on: day(-92), public_findings: 2, cfr_refs: ["21 CFR 211.192", "21 CFR 211.113(b)"], site: site }),
        sig({ id: "fdawl:sample", kind: "fda_warning_letter", date: day(-400), title: "Warning Letter, Yesi Pharm Co., Ltd.", public_findings: 1, cfr_refs: ["21 CFR 211.192"], site: site }),
        sig({ id: "ia:sample", kind: "fda_import_alert", level: "site", by: "site", date: day(-200), alert_no: "66-40", listed_as_of: day(-2), site: site, url: null })] } };
  }
  var FIRMS = [{ id: "US:YESI PHARM", country: "US", name: "YESI PHARM CO LTD", entp_keys: ["s1"], n_permits: 3, n_other: 1, reps: [] }, { id: "EU:YESI EUROPE", country: "EU", name: "Yesi Europe B.V.", entp_keys: ["s1"], n_permits: 2, n_other: 0, reps: [] },
    { id: "US:YESI LIFE", country: "US", name: "Yesi Life Sciences International Holdings and Manufacturing Company, Inc.", entp_keys: [], n_permits: 5, n_other: 0, reps: [{ name: "Yesi Sampline Tablets" }, { name: "Yesi Exemprol Injection" }] }]
    .map(function (f) { f.name_en = f.name; f.former = []; f.permits = false; f.total = f.active = 0; f.certs = 0; f.cert_kinds = []; f.consigned = null; f.n_unmarked = f.n_discontinued = f.n_tentative = 0; f.entps = [{ no: "-", name: f.name }]; return f; });
  if (WORLD) { DB[5].info.maker = true; if (mode === "cmo") { DB[5].info.consigned = 26; DB[5].info.certs = 1; DB[5].info.cert_kinds = ["완제의약품"]; } }

  function store() { try { return JSON.parse(root.sessionStorage.getItem(KEY) || "{}"); } catch (e) { return mem; } }
  var mem = {};
  function put(v) { mem = v; try { root.sessionStorage.setItem(KEY, JSON.stringify(v)); } catch (e) { /* 이 창에서만 기억 */ } }
  function reply(v, fail) {
    return new Promise(function (ok, no) {
      setTimeout(function () { if (fail) no(new Error("sample")); else ok(v); }, mode === "slow" ? 11000 : 60);
    });
  }
  var down = mode === "error", tries = 0;
  root.GRM_MEMBER_SOURCE = {
    onSession: function (cb) { root.GRM_MEMBER_SAMPLE.signOut = function () { cb(null); }; cb(mode === "guest" ? null : { id: "sample", email: "qa@example.com" }); },
    searchCompanies: function (q) {
      var P = root.GRM_MEMBER_PURE, k = P.companyKey(q);
      return reply(DB.filter(function (c) {
        return [c.info.name, c.info.name_en].concat(c.info.former, c.info.entps.map(function (e) { return e.name; }))
          .some(function (n) { return P.companyKey(n).indexOf(k) >= 0; }) || c.info.entps.some(function (e) { return e.no === q.trim(); });
      }).map(function (c) { return c.info; }));
    },
    getRegistration: function () {
      var far = mode === "us" ? FIRMS[2] : FIRMS.filter(function (f) { return f.id === store().company; })[0];
      if (far) return reply({ company: far, registered_at: "2026-12-28" });
      var c = find(store().company || (mode === "none" || mode === "zero" || mode === "visit" ? "s2" : mode === "nolic" || mode === "held" || mode === "api" || mode === "cmo" ? "s4" : mode && mode !== "new" ? "s1" : ""));
      return reply(c ? { company: c.info, registered_at: store().at || "2026-12-28" } : null);
    },
    saveRegistration: function (id) { var s = store(); s.company = id; s.at = "2026-12-28"; put(s); return this.getRegistration(); },
    removeRegistration: function () { put({}); return reply(null); },
    listProducts: function (c) {
      if (c.country) return reply({ total: 0, as_of: "", rows: [] });
      var d = find(c.id), list = mode === "late" ? d.rows.slice(0, 200) : d.rows;
      return reply({ total: d.total, as_of: new Date(Date.now() - 3 * 3600e3).toISOString(), rows: list }, down && tries++ < 1);
    },
    // 247 member_firm_sites 의 모양 — 허가 제품이 0개인 회사의 제조소와 적합판정서
    getSites: function (c) {
      var day = function (n) { return new Date(Date.now() + 9 * 3600e3 + n * 864e5).toISOString().slice(0, 10); };
      var cert = function (scope, n) { return { product_kind: "원료의약품", scope: scope, valid_until: day(n) }; };
      var on = c.permits === false;
      return reply({ entp_key: c.id, certs: { name: "식약처 GMP 적합판정서", name_en: "MFDS GMP certificates", url: "https://www.data.go.kr/data/15097207/openapi.do", as_of: day(-7), ok_at: new Date(Date.now() - 7 * 864e5).toISOString(), late: false, listed: on ? 4 : 0, valid: on ? 3 : 0, last_ended: on ? day(-120) : null },
        sites: on ? [{ name: c.name, addr: "예시도 예시시 예시로 1", certs: [cert("비무균-일반제제-합성", 80), cert("무균-일반제제-합성", 410)] }, { name: c.name, addr: "예시도 예시시 예시로 22", certs: [cert(null, 900)] }] : [], maker: null });
    },
    searchForeign: function (q) { var P = root.GRM_MEMBER_PURE, k = P.companyKey(q); return reply(FIRMS.filter(function (f) { return P.companyKey(f.name).indexOf(k) >= 0 || f.entp_keys.length && k.indexOf("예시") === 0; }), mode === "fail"); },
    extras: function (c) {
      if (mode === "behind") return new Promise(function (ok) { setTimeout(ok, 9000, { sites: null, foreign: world(c) }); });
      if (mode === "miss") return reply({ sites: null, foreign: null, missed: { foreign: true, sites: true } });
      if (mode === "label") return reply({ sites: null, foreign: { lists: [{ country: "US", holder: "YESI PHARM CO LTD", own: true, status: "active", as_of: day(-1), items: usList().filter(function (x) { return x.unmarked; }) }], made: { rx: [], otc: [] }, signals: { total: 0, items: [] } } });
      if (!WORLD || mode === "fail") return reply(null, mode === "fail");
      return (c.permits === false && !c.country ? this.getSites(c) : reply(null)).then(function (s) {
        if (s && mode === "cmo") {
          s.sites = s.sites.slice(0, 1); s.sites[0].certs = [{ product_kind: "완제의약품", scope: null, valid_until: day(220) }];
          s.maker = { entp_name: c.name, entp_eng_name: "", former_names: [], basis: "", evidence_url: "", checked_on: day(-3), total: 26, firms: 3, items: rows.slice(0, 26).map(function (r, i) { return { item_seq: r.item_seq, item_name: r.item_name, entp_name: ["예시제약(주)", "가상약품(주)", "가상메디(주)"][i % 3], several: i % 5 === 1 }; }) };
        }
        return { sites: s, foreign: world(c) };
      });
    },
    foreignPick: !!WORLD,
    getProduct: function (seq) {
      var r = DB.reduce(function (f, c) { return f || c.rows.filter(function (r) { return r.item_seq === seq; })[0]; }, null);
      if (r) r.doc_links = links(seq);
      return reply(r || null);
    },
    // 서버처럼 그 회사 제품에 걸린 공고와 그 회사가 받은 처분만 준다.
    listSignals: function (c) {
      if (c.country) return reply({ sources: [], items: [] });
      var own = {}; find(c.id).rows.forEach(function (r) { own[r.item_seq] = 1; });
      var mineOf = function (s) { var l = s.match.seqs || s.match.check_seqs; return s.reach ? c.id === "s1" : !l || l.some(function (n) { return own[n]; }); };
      var at = function (h) { return new Date(Date.now() - h * 3600e3).toISOString(); };
      if (c.id === "s4" || mode === "zero" || mode === "visit") return reply(real(c.name, at(3)));
      return reply({ sources: [{ name: "식약처 행정처분·회수", name_en: "MFDS actions and recalls", ok_at: at(3), kinds: ["own", "cases"] }, { name: "식약처 허가 자료", name_en: "MFDS licence data", ok_at: at(3), kinds: [] }, { name: "FDA 경고서한·회수", name_en: "FDA warning letters and recalls", ok_at: at(mode === "stale" ? 50 : 3), kinds: ["cases"] }, { name: "USP 공지", name_en: "USP notices", ok_at: at(4), kinds: ["regs"] }, { name: "식약처 재평가 공고", name_en: "MFDS re-evaluation notices", ok_at: null }], items: (mode === "five" ? five() : mode === "off" ? off() : mode === "renew" ? SIGNALS.concat(renew()) : SIGNALS).filter(mineOf) });
    },
    docPages: function () { return Promise.resolve({ schema: "grm-doc-pages/v1", document_ids: ["예시-GMP-2"], slug_by_document_id: { "예시/GMP-1": "sample-gmp-1" } }); },
    getAlerts: function () {
      var day = function (n) { return new Date(Date.now() + 9 * 3600e3 - n * 864e5).toISOString().slice(0, 10); }, s = store();
      var on = s.mail === undefined ? mode === "bounce" || mode === "unsub" : s.mail, bad = on && { bounce: "bounce", unsub: "unsubscribed" }[mode];
      return reply({ enabled: on, lang: "ko", last_ok: bad ? day(12) : null, lost_since: bad ? day(6) : null, lost_count: bad ? 2 : 0, reason: bad || null,
        lost: bad ? [{ day: day(4), items: [{ signal: "sample-notice", kind: "due7", title: "주사제 동등성 재평가 자료 제출", title_en: "Injectables: equivalence re-evaluation submissions" }] },
          { day: day(6), items: [{ signal: "sample-gone", kind: "new", title: null, title_en: null }] }] : [] }, mode === "nomail");
    },
    saveAlerts: function (on) {
      if (on && mode === "blocked") return reply().then(function () { var e = new Error("sample"); e.blocked = true; throw e; });
      if (mode === "nosave") return reply(null, true);
      var s = store(); s.mail = on; put(s); return reply({ enabled: on, reason: null });
    },
    getNotes: function () { return reply(store().notes || {}); },
    saveNote: function (sid, n) { if (mode === "nosave") return reply(null, true); var s = store(); s.notes = s.notes || {}; s.notes[sid] = n; put(s); return reply(true); }
  };
  root.GRM_MEMBER_SAMPLE = { db: DB, signals: SIGNALS };
})(typeof window === "undefined" ? globalThis : window);
