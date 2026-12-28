/* 표본 자료 — 화면을 만들고 시험할 때만 쓴다. 공개 사이트 주소에서는 켜지지 않는다.
   · 새봄제약·새봄바이오: 가상의 회사와 제품. 줄의 칸 이름은 저장 표 mfds_permit_item, 값 꼴은 식약처 의약품 제품 허가정보 그대로.
   · 안국약품·삼천당제약: 같은 API 를 2026-12-28 에 읽은 기록의 실제 줄 4개. 전체 수도 그 기록의 값이라
     "342개 중 2개만 불러옴"이 실제로 나온다.
   주소 끝 ?mc=guest·new·slow·error·late·stale 로 로그인 전·등록 전·느린 응답·오류·부분 자료·밀린 수집을 본다. */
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
      item_seq: String(999000000 + no), item_name: "새봄" + name, item_eng_name: "Saebom " + en,
      entp_name: no % 6 === 0 ? "새봄제약(주) 오창공장" : "새봄제약(주)", entp_eng_name: "Saebom Pharm", entp_no: no % 6 === 0 ? "90002" : "90001",
      item_permit_date: String(2002 + no % 20) + "0418", cnsgn_manuf: no % 2 === 0 ? "새봄바이오(주)" : "",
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
  for (var s = 0; rows.length < 336; s++) {
    for (var a = 0; a < AGENTS.length && rows.length < 336; a++) {
      var mg = [5, 10, 20, 40, 80, 100, 200][s], x = {};
      if (rows.length >= 312) x = rows.length % 3 ? { cancel_name: "유효기간만료", cancel_date: "20240630" } : { cancel_name: "취하", cancel_date: "20230211" };
      add(AGENTS[a] + "정" + mg + "밀리그램", EN[a] + " Tab. " + mg + "mg", AGENTS[a], EN[a], rows.length === 60 ? [] : (a % 4 === 0 ? TAB.concat("히프로멜로오스") : TAB), x);
    }
  }
  var bio = rows.slice(30, 39).map(function (r, i) {
    var c = {}; Object.keys(r).forEach(function (k) { c[k] = r[k]; });
    c.item_seq = String(998000001 + i); c.item_name = r.item_name.replace("새봄", "새봄바이오"); c.item_eng_name = r.item_eng_name.replace("Saebom", "Saebom Bio");
    c.entp_name = "새봄바이오(주)"; c.entp_no = "90011"; return c;
  });
  // 실제 기록 4줄 — 2026-12-28 식약처 허가정보.
  var REAL = [
    { item_seq: "197000073", item_name: "투수크친시럽(수출용)", item_eng_name: "Tusscochin Syrup(for export)", entp_name: "안국약품(주)", entp_no: "1362", item_permit_date: "19700128", cnsgn_manuf: "", etc_otc: "일반의약품", chart: "주황색의 투명액체   ",
      material_raw: "총량 : 100밀리리터중|성분명 : 염산노스카핀|분량 : 150|단위 : 밀리그램|규격 : KP|성분정보 : ;총량 : 100밀리리터중|성분명 : 말레인산클로르페니라민|분량 : 20|단위 : 밀리그램|규격 : KP|성분정보 : ;총량 : 100밀리리터중|성분명 : 디엘 염산메칠에페드린|분량 : 262.5|단위 : 밀리그램|규격 : KP|성분정보 : ;총량 : 100밀리리터중|성분명 : 구아야콜설폰산칼륨|분량 : 675|단위 : 밀리그램|규격 : KP|성분정보 : ",
      storage_method: "기밀용기", valid_term: "제조일로부터 60 개월", pack_unit: "30,75,120,500밀리리터(의료보험용: 500밀리리터) ", permit_kind: "허가", cancel_date: "", cancel_name: "정상", change_date: "20151217",
      change_history_raw: "사용상주의사항변경(부작용포함), 2015-12-17/용법용량변경, 2015-12-17/사용상주의사항변경(부작용포함), 2015-02-14/용법용량변경, 2015-02-14/제품명칭변경, 2014-01-08",
      atc_code: "R05FA02",
      main_ingr_raw: "[M040060]염산노스카핀|[M040616]말레인산클로르페니라민|[M050059]구아야콜설폰산칼륨|[M207450]디엘 염산메칠에페드린",
      ingr_raw: "[M007131]정제수|[M040043]글리세린|[M040046]아미노초산|[M040160]P-옥시안식향산메칠|[M040426]염화나트륨|[M040735]P-옥시안식향산프로필|[M050521]바닐린|[M089972]체리엣센스|[M096245]에데트산나트륨|[M101350]구연산|[M207642]백당|[M236261]염산|[M240301]황색5호|[M240795]레몬에센스|[M284425]에탄올(95)",
      main_ingr_eng: "Chlorpheniramine Maleate/DL-Methylephedrine Hydrochloride/Noscapine Hydrochloride/Potassium Guaiacolsulfonate" },
    { item_seq: "197400199", item_name: "안국니트로푸라존연고", item_eng_name: "Ahngook Nitrofurazone Oint.", entp_name: "안국약품(주)", entp_no: "1362", item_permit_date: "19740319", cnsgn_manuf: "시믹씨엠오코리아주식회사", etc_otc: "일반의약품", chart: "황색의 불투명한 연고제",
      material_raw: "총량 : 1그램 중|성분명 : 니트로푸라존|분량 : 2|단위 : 밀리그램|규격 : 영국약전80|성분정보 :", storage_method: "기밀용기,실온보관", valid_term: "제조일로부터 36 개월", pack_unit: "450그램/통", permit_kind: "신고", cancel_date: "", cancel_name: "정상", change_date: "20020127",
      change_history_raw: "효능효과변경, 2002-01-27/용법용량변경, 2002-01-27/사용상주의사항변경(부작용포함), 2002-01-27/저장방법 및 유효기간(사용기간)변경, 1985-07-02",
      atc_code: "D08AF01",
      main_ingr_raw: "[M040066]니트로푸라존", ingr_raw: "[M007131]정제수|[M080697]소르비탄모노라우레이트|[M090157]소르비탄모노스테아레이트|[M218411]폴리에칠렌글리콜 4000|[M240788]폴리에칠렌글리콜400", main_ingr_eng: "Nitrofurazone" },
    { item_seq: "198700641", item_name: "삼천당산화마그네슘정250밀리그람", item_eng_name: "Samchundang Magnesium Oxide Tab.250mg", entp_name: "삼천당제약(주)", entp_no: "1335", item_permit_date: "19870610", cnsgn_manuf: "", etc_otc: "일반의약품", chart: "백색의 원형정제",
      material_raw: "총량 : 1정(290밀리그램) 중|성분명 : 산화마그네슘|분량 : 250|단위 : 밀리그램|규격 : USP|성분정보 :", storage_method: "밀폐용기, 실온(1~30℃)보관", valid_term: "제조일로부터 36 개월", pack_unit: "1000정/병", permit_kind: "신고", cancel_date: "", cancel_name: "정상", change_date: "20160315",
      change_history_raw: "용법용량변경, 2016-03-15/사용상주의사항변경(부작용포함), 2016-03-15/사용상주의사항변경(부작용포함), 2009-06-20", atc_code: "A02AA02",
      main_ingr_raw: "[M040262]산화마그네슘", ingr_raw: "[M040531]젤라틴|[M204045]포비돈K30|[M223374]카르복시메틸셀룰로오스칼슘|[M223556]스테아르산마그네슘", main_ingr_eng: "Magnesium Oxide" },
    { item_seq: "198800752", item_name: "뉴로메틴캅셀500마이크로그람(메코발라민)(수출명:필발라민캡슐)(수출용)", item_eng_name: "Neuromethyn Cap.500mcg (Mecobalamin)(For Export)", entp_name: "삼천당제약(주)", entp_no: "1335", item_permit_date: "19880525", cnsgn_manuf: "(주)동구바이오제약, 한국코러스(주)", etc_otc: "일반의약품", chart: "적색반점이 있는 백색　또는 엷은 적색의 분말이 든 상하 적색 캅셀제",
      material_raw: "총량 : 밀리그램262밀리그램|성분명 : 메코발라민|분량 : 500|단위 : 마이크로그램|규격 : JP|성분정보 : ;총량 : 밀리그램326밀리그램|성분명 : 메코발라민|분량 : 500|단위 : 마이크로그램|규격 : JP|성분정보 :", storage_method: "차광기밀용기, 실온보관", valid_term: "제조일로부터 36 개월", pack_unit: "30캡슐/병, 300캡슐/병, 50캡슐(10캡슐/PTPX5), 100캡슐(10캡슐/PTPX10) ", permit_kind: "신고", cancel_date: "", cancel_name: "정상", change_date: "20210317",
      change_history_raw: "제품명칭변경, 2021-03-17/성상변경, 2007-05-28/효능효과변경, 2006-02-04", atc_code: "B03BA05",
      main_ingr_raw: "[M050436]메코발라민|[M050436]메코발라민", ingr_raw: "[M071119]전분글리콜산나트륨|[M071119]전분글리콜산나트륨|[M089598]캡슐|[M089598]캡슐|[M223367]유당수화물|[M223556]스테아르산마그네슘|[M244534]스테아르산마그네슘|[M244712]콜로이드성이산화규소|[M244712]콜로이드성이산화규소|[M254581]유당수화물|[M254581]유당수화물", main_ingr_eng: "Mecobalamin" }
  ];

  REAL.forEach(function (r) { r.make_material_flag = "완제의약품"; });
  function links(seq) {
    var o = {};
    // 첨부문서는 식약처 칸 값과 실제 파일이 어긋난다 — 2026-12-28 에 열리는 것을 본 제품만 잇는다.
    ["ee", "ud", "nb", "ii"].forEach(function (k) {
      if (k !== "ii" || seq === "198800752") o[k] = "https://nedrug.mfds.go.kr/pbp/cmn/pdfDownload/" + seq + "/" + k.toUpperCase();
    });
    return o;
  }

  function company(id, name, en, entps, list, total, former) {
    return { info: { id: id, name: name, name_en: en, former: former || [], entps: entps, total: total || list.length,
      active: total ? null : list.filter(function (r) { return r.cancel_name === "정상"; }).length,
      reps: list.slice(0, 3).map(function (r) { return { name: r.item_name, name_en: r.item_eng_name }; }) }, rows: list, total: total || list.length };
  }
  var DB = [
    company("s1", "새봄제약(주)", "Saebom Pharm Co., Ltd.", [{ no: "90001", name: "새봄제약(주)" }, { no: "90002", name: "새봄제약(주) 오창공장" }], rows, 0, ["새봄약품공업(주)"]),
    company("s2", "새봄바이오(주)", "Saebom Bio Inc.", [{ no: "90011", name: "새봄바이오(주)" }], bio),
    company("s3", "새봄원료(주)", "Saebom Chemical", [{ no: "90021", name: "새봄원료(주)" }], []),
    company("a1", "안국약품(주)", "Ahngook Pharm", [{ no: "1362", name: "안국약품(주)" }], REAL.slice(0, 2), 342),
    company("a2", "삼천당제약(주)", "Sam-chun-dang Pharm", [{ no: "1335", name: "삼천당제약(주)" }], REAL.slice(2), 312)
  ];
  function find(id) { return DB.filter(function (c) { return c.info.id === id; })[0]; }

  var GRADES = ["934", "934P", "940", "941", "1342"].map(function (g) { return { v: g, ko: g, en: g, hit: true }; })
    .concat(["971P", "974P", "980", "981", "5984"].map(function (g) { return { v: g, ko: g, en: g, hit: false }; }));
  var SIGNALS = [
    { id: "carbomer", kind: "원료 규제", kind_en: "Ingredient", src: "미국약전(USP)", src_en: "USP", title: "카보머 등급의 USP 수재 삭제", title_en: "USP omission of benzene-made carbomer grades",
      summary: "벤젠으로 제조하는 934·934P·940·941·1342 등급의 USP 수재 삭제가 공지됐습니다.", summary_en: "USP announced the omission of grades 934, 934P, 940, 941 and 1342, which are made with benzene.",
      published: "2024-02-01", due: "2026-08-01", due_label: "USP가 공지한 삭제일", due_label_en: "Omission date announced by USP",
      match: { excipients: ["카보머", "카르복시비닐폴리머", { name: "카보머940", known: { grade: "940" } }, { name: "카보머934P", known: { grade: "934P" } }, { name: "카보머974P", known: { grade: "974P" } }] },
      asks: [{ id: "grade", label: "사용 등급", label_en: "Grade used", options: GRADES },
        { id: "spec", label: "원료 규격", label_en: "Compendial standard", options: [{ v: "USP", ko: "USP", en: "USP", hit: true }, { v: "KP", ko: "대한민국약전", en: "KP", hit: false }, { v: "EP", ko: "EP", en: "EP", hit: false }, { v: "own", ko: "별도 규격", en: "In-house", hit: false }] }],
      steps_for: "FDA 지침, 미국 허가 제품 기준", steps_for_en: "FDA guidance, US-approved products",
      steps: [{ text: "벤젠 없이 제조한 등급으로 대체", text_en: "Replace with a grade made without benzene" }, { text: "벤젠 2 ppm 초과 배치는 출하하지 않기", text_en: "Do not release batches above 2 ppm benzene" }],
      refs: [{ org: "USP", text: "삭제일을 2026-08-01로 연기", text_en: "Omission date moved to 2026-08-01", date: "2024-02-01" },
        { org: "FDA", text: "벤젠으로 제조한 카보머의 대체 지침, FDA-2023-D-5408", text_en: "Guidance on replacing carbomers made with benzene, FDA-2023-D-5408", date: "2023-12" }] },
    { id: "glycerin", kind: "원료 시험", kind_en: "Ingredient testing", src: "FDA 경고서한", src_en: "FDA warning letter", title: "글리세린 로트별 DEG·EG 시험 미실시 지적", title_en: "Glycerin lots used without DEG/EG identity testing",
      summary: "공급업체 시험성적서만 보고 글리세린을 사용한 제조소에 21 CFR 211.84 위반을 지적했습니다.", summary_en: "A manufacturer was cited under 21 CFR 211.84 for releasing glycerin on the supplier's certificate alone.",
      published: "2026-12-22", match: { excipients: ["글리세린", "농글리세린"] },
      asks: [{ id: "us", label: "미국 판매", label_en: "Sold in the US", options: [{ v: "y", ko: "판매함", en: "Yes", hit: true }, { v: "n", ko: "판매하지 않음", en: "No", hit: false }] }] },
    { id: "recall-own", kind: "회수", kind_en: "Recall", src: "식약처 회수", src_en: "MFDS recall", title: "새봄케토티펜시럽 회수", title_en: "Saebom Ketotifen Syrup recall",
      summary: "안정성 시험 일부 항목(함량) 부적합", summary_en: "Out-of-specification assay result in stability testing", published: "2026-12-18", match: { seqs: [rows[14].item_seq] } },
    { id: "ibuprofen", kind: "회수", kind_en: "Recall", src: "FDA 회수 Class II", src_en: "FDA recall, Class II", title: "이부프로펜 800 mg 정 회수", title_en: "Ibuprofen 800 mg tablets recalled",
      summary: "정제 표면에서 알루미늄 입자 확인", summary_en: "Aluminum particles found on the tablet surface", published: "2026-12-16", match: { actives: ["이부프로펜"] } },
    { id: "carbomer-kr", kind: "행정처분", kind_en: "Administrative action", src: "식약처 행정처분", src_en: "MFDS action", title: "카보머 원료의 벤젠 순도시험 미실시, 제조업무정지 3개월", title_en: "Three-month suspension for skipping the benzene purity test on carbomer",
      summary: "", summary_en: "", published: "2026-05-04", match: { excipients: ["카보머", "카르복시비닐폴리머", "카보머940", "카보머934P", "카보머974P"] } }
  ];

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
    onSession: function (cb) { root.GRM_MEMBER_SAMPLE.signOut = function () { cb(null); }; cb(mode === "guest" ? null : { id: "sample" }); },
    searchCompanies: function (q) {
      var P = root.GRM_MEMBER_PURE, k = P.companyKey(q);
      return reply(DB.filter(function (c) {
        return [c.info.name, c.info.name_en].concat(c.info.former, c.info.entps.map(function (e) { return e.name; }))
          .some(function (n) { return P.companyKey(n).indexOf(k) >= 0; }) || c.info.entps.some(function (e) { return e.no === q.trim(); });
      }).map(function (c) { return c.info; }));
    },
    getRegistration: function () {
      var c = find(store().company || (mode && mode !== "new" ? "s1" : ""));
      return reply(c ? { company: c.info, registered_at: store().at || "2026-12-28" } : null);
    },
    saveRegistration: function (id) { var s = store(); s.company = id; s.at = "2026-12-28"; put(s); return this.getRegistration(); },
    removeRegistration: function () { put({}); return reply(null); },
    listProducts: function (c) {
      var d = find(c.id), list = mode === "late" ? d.rows.slice(0, 200) : d.rows;
      return reply({ total: d.total, as_of: new Date(Date.now() - 3 * 3600e3).toISOString(), rows: list }, down && tries++ < 1);
    },
    getProduct: function (seq) {
      var r = DB.reduce(function (f, c) { return f || c.rows.filter(function (r) { return r.item_seq === seq; })[0]; }, null);
      if (r) r.doc_links = links(seq);
      return reply(r || null);
    },
    listSignals: function () {
      var at = function (h) { return new Date(Date.now() - h * 3600e3).toISOString(); };
      return reply({ sources: [{ name: "식약처 허가·회수·행정처분", name_en: "MFDS permits, recalls and actions", ok_at: at(mode === "stale" ? 50 : 3) }, { name: "FDA 경고서한·회수", name_en: "FDA warning letters and recalls", ok_at: at(3) }], items: SIGNALS });
    },
    getAnswers: function () { return reply(store().answers || {}); },
    saveAnswers: function (sid, seqs, q, v) {
      var s = store(); s.answers = s.answers || {};
      seqs.forEach(function (x) { var k = sid + "|" + x; (s.answers[k] = s.answers[k] || {})[q] = v; });
      put(s); return reply(true);
    },
    getNotes: function () { return reply(store().notes || {}); },
    saveNote: function (sid, n) { var s = store(); s.notes = s.notes || {}; s.notes[sid] = n; put(s); return reply(true); },
    getReports: function () { return reply(store().reports || {}); },
    saveReport: function (sid, seq, why) { var s = store(); s.reports = s.reports || {}; s.reports[sid + "|" + seq] = why; put(s); return reply(true); }
  };
  root.GRM_MEMBER_SAMPLE = { db: DB, signals: SIGNALS };
})(typeof window === "undefined" ? globalThis : window);
