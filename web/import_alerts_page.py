"""[수입경보 2단계 2026-11-10] FDA 수입경보 전체 목록 화면(/findings/import-alerts/) 뷰.

데이터: web/data/import_alerts.json(1단계 스냅샷, import_alerts_refresh.py — 로더는 render.load_import_alerts).
순수 함수만 둔다 — 네트워크·DB·now() 0(render.py 순수성 가드).

화면은 **등재 사실만** 옮긴다(경보 번호·업체명·국가·도시·등재일·품목 코드 수·상태). 원천에 위반
사유 서술이 없으므로 해석·사유 문구를 만들지 않는다. 주소·품목 설명은 스냅샷에 없다(FDA 원문 링크).

★국가 라벨: 수집기 국가 표기 → ISO2(grm_findings.normalize_country, 한국은 수집기 is_korea 우선) →
  한국어 이름(COUNTRY_LABELS_KO — findings.js 의 같은 이름 표와 동일 계약, 테스트가 대조). 매핑에
  없는 나라는 보충 표와 국가 용어로 조회한다. 둘 다 모르는 나라는 FDA 표기 그대로 보여 준다.
  영어 화면은 한국어 키를 en.json으로 옮기고 수입경보 전용 보충 표의 국가는 FDA 표기를 쓴다.
"""
from __future__ import annotations

import re
from typing import Any, Callable

import collect_fda_import_alert as _ia
import grm_findings as _gf

ROUTE = "findings/import-alerts/"
KOREA = "KR"

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_ALERT_RE = re.compile(r"^\d{2}-\d{2}$")
_HANGUL_RE = re.compile(r"[ㄱ-ㆎ가-힣]")

# ISO2 → 한국어 국가명. web/assets/findings.js COUNTRY_LABELS_KO 와 같은 표(77코드).
COUNTRY_LABELS_KO: dict[str, str] = {
    "US": "미국", "KR": "대한민국", "PR": "푸에르토리코", "IN": "인도", "CN": "중국",
    "JP": "일본", "DE": "독일", "CA": "캐나다", "FR": "프랑스", "GB": "영국",
    "IS": "아이슬란드", "IT": "이탈리아", "MY": "말레이시아", "ES": "스페인", "BE": "벨기에",
    "HU": "헝가리", "TW": "대만", "CH": "스위스", "CY": "키프로스", "AU": "호주",
    "IE": "아일랜드", "SE": "스웨덴", "JO": "요르단", "GR": "그리스", "DK": "덴마크",
    "NL": "네덜란드", "MX": "멕시코", "CZ": "체코", "LT": "리투아니아", "PL": "폴란드",
    "CL": "칠레", "AT": "오스트리아", "RO": "루마니아", "ZA": "남아프리카공화국",
    "BD": "방글라데시", "ID": "인도네시아", "LB": "레바논", "PT": "포르투갈",
    "SK": "슬로바키아", "LK": "스리랑카", "TR": "튀르키예", "NO": "노르웨이", "FI": "핀란드",
    "VN": "베트남", "BY": "벨라루스", "SI": "슬로베니아", "IL": "이스라엘",
    "SG": "싱가포르", "BR": "브라질", "TH": "태국", "MT": "몰타", "AR": "아르헨티나",
    "HR": "크로아티아", "HK": "홍콩", "CO": "콜롬비아", "NZ": "뉴질랜드", "BG": "불가리아",
    "DO": "도미니카공화국", "LV": "라트비아", "OM": "오만", "CR": "코스타리카", "EG": "이집트",
    "MO": "마카오", "PH": "필리핀", "UY": "우루과이", "AW": "아루바", "EE": "에스토니아",
    "AE": "아랍에미리트", "TC": "터크스 케이커스 제도", "AL": "알바니아", "RU": "러시아", "HN": "온두라스",
    "AM": "아르메니아", "UA": "우크라이나", "GT": "과테말라", "PA": "파나마", "VU": "바누아투",
}

# [2026-11-10] 위 표 밖의 나라(수입경보에만 나온다) — 한국어 화면 전용 보충 표.
# 위 표는 grm_findings._COUNTRY_CODE_MAP·마이그레이션 055 와 파리티로 묶여 있어 여기서 넓히지 않는다.
# 키 = country_key 의 'x-' 키(FDA 표기 정규화). 영어 화면은 FDA 표기 그대로(en.json 키를 늘리지 않는다).
# 새 나라가 스냅샷에 들어오면 FDA 표기로 보이다가 이 표에 한 줄 더하면 바뀐다.
EXTRA_COUNTRY_LABELS_KO: dict[str, str] = {
    "x-nigeria": "나이지리아", "x-pakistan": "파키스탄", "x-ghana": "가나",
    "x-ivory-coast": "코트디부아르", "x-el-salvador": "엘살바도르",
    "x-bahamas": "바하마", "x-peru": "페루",
    "x-saudi-arabia": "사우디아라비아",
    "x-jamaica": "자메이카", "x-trinidad-tobago": "트리니다드토바고", "x-saint-lucia": "세인트루시아",
    "x-dominica": "도미니카연방", "x-guyana": "가이아나", "x-nepal": "네팔", "x-togo": "토고",
    "x-tunisia": "튀니지",
    "x-venezuela": "베네수엘라", "x-azerbaijan": "아제르바이잔", "x-belize": "벨리즈",
    "x-british-virgin-islands": "영국령 버진아일랜드", "x-cameroon": "카메룬",
    "x-ecuador": "에콰도르", "x-georgia": "조지아", "x-yemen": "예멘", "x-zimbabwe": "짐바브웨",
    "x-barbados": "바베이도스", "x-bermuda": "버뮤다",
    "x-congo-dem-rep-of-kinshasa": "콩고민주공화국", "x-curacao": "퀴라소", "x-fiji": "피지",
    "x-gambia-the": "감비아", "x-grenada": "그레나다", "x-haiti": "아이티", "x-kenya": "케냐",
    "x-nicaragua": "니카라과", "x-paraguay": "파라과이", "x-senegal": "세네갈",
    "x-serbia": "세르비아", "x-seychelles": "세이셸", "x-sierra-leone": "시에라리온",
    "x-syrian-arab-republic": "시리아",
}

# FDA 가 붙인 경보 제목(원문 그대로 — 번역하지 않는다).
ALERT_TITLES: dict[str, str] = {
    "66-40": "Detention Without Physical Examination of Drugs From Firms Which Have Not Met Drug GMPs",
    "66-41": "Detention Without Physical Examination of Unapproved New Drugs Promoted In The U.S.",
}


def country_key(country: str) -> str:
    """필터 값. ISO2 가 있으면 그것, 없으면 수집기 정규화 표기(소문자·하이픈)에 'x-' 접두."""
    if _ia.is_korea(country):
        return KOREA
    code = _gf.normalize_country(country)
    if code:
        return code
    norm = _ia.normalize_country(country).lower().replace(" ", "-")
    return f"x-{norm}" if norm else ""


def alert_url(alert_no: str) -> str:
    alert = _ia.ALERTS.get(alert_no)
    return _ia.URL_TMPL.format(page_id=alert["page_id"]) if alert else ""


def city_label(city: Any) -> str:
    """도시 칸 표시값 — 원본 주소의 빈 도시가 "null 425369" 로 적힌 행은 빈칸으로 둔다."""
    text = str(city or "").strip()
    return "" if text.split(" ", 1)[0].lower() == "null" else text


def site_view(r: dict[str, Any]) -> dict[str, Any]:
    """공장이 여럿인 업체 — 공장 수·가장 최근 등재일·공장별 줄(등재일이 서로 다를 때만)."""
    sites = [s for s in r.get("sites") or [] if isinstance(s, dict)]
    dated = [{"city": city_label(s.get("city")), "published": str(s.get("published") or "")} for s in sites]
    dates = {s["published"] for s in dated if _DATE_RE.match(s["published"])}
    published = str(r.get("firm_published") or "")
    if _DATE_RE.match(published):
        latest = max(dates | {published})
    else:
        latest = max(dates, default="")
    return {"firm_published": latest, "n_sites": len(sites) if len(sites) > 1 else 0,
            "site_lines": dated if len(dates) > 1 else []}


def site_dates(r: dict[str, Any]) -> list[list[str]]:
    """[[등재일, 도시]] 최근 먼저 — 같은 날 오른 공장은 한 줄. site_view 의 등재일·공장별 줄과 같은 값에서 나온다."""
    v = site_view(r)
    lines = v["site_lines"] or [{"city": city_label(r.get("city")), "published": v["firm_published"]}]
    by: dict[str, list[str]] = {}
    for s in lines:
        cities = by.setdefault(s["published"], [])
        if s["city"] and s["city"] not in cities:
            cities.append(s["city"])
    return [[d, " · ".join(by[d])] for d in sorted((d for d in by if d), reverse=True)]


def firm_alerts_asset(snapshot: dict[str, Any], alerts_by_key: dict[str, list[dict[str, Any]]],
                      aliases: dict[str, str],
                      pairs: "dict[str, dict[str, str]] | None" = None) -> dict[str, Any]:
    """조회 화면(/findings/firm/?key=)이 읽는 수입경보 — 정적 업체 페이지와 **같은 매칭 결과**라 두 화면이 어긋나지 않는다.

    sites   = 공장마다 등재일이 다른 등재 → 날짜별 줄(정적 페이지가 없는 업체도 쓴다).
    by_key  = 정적 페이지에 수입경보가 실린 업체 → 그 등재들. 별칭 키로 와도 같은 값을 받는다.
    ref 는 사건 표(firm_event.source_ref)와 같은 "경보번호|원장 키".
    pairs   = 같은 회사의 식약처 화면 ↔ FDA 화면(render.firm_record_pairs). 이 파일은 조회 화면이 늘 받으므로 함께 싣는다.
    """
    rows = {f"{r.get('alert_no')}|{r.get('firm_key')}": r for r in snapshot.get("listings") or []
            if isinstance(r, dict) and r.get("active") is True and r.get("firm_key")}
    sites = {ref: site_dates(r) for ref, r in rows.items()}
    by_key: dict[str, list[dict[str, Any]]] = {}
    for key, alerts in alerts_by_key.items():
        out = [{"ref": ref, "no": a["alert_no"], "name": a["firm_name"], "sites": sites[ref]}
               for a in alerts for ref in [f"{a['alert_no']}|{a['listing_key']}"] if sites.get(ref)]
        if out:
            by_key[key] = out
    for alias, key in aliases.items():
        if key in by_key:
            by_key.setdefault(alias, by_key[key])
    return {"schema": "grm-firm-alerts/v1", "measured_on": snapshot.get("measured_on") or "",
            "sites": {ref: s for ref, s in sorted(sites.items()) if len(s) > 1},
            "by_key": dict(sorted(by_key.items())),
            "pairs": dict(sorted((pairs or {}).items()))}


def list_view(snapshot: "dict[str, Any] | None", *, tr: Callable[..., str], lang: str,
              firm_slugs: "dict[str, str] | None" = None) -> "dict[str, Any] | None":
    """스냅샷 → 화면 뷰. 스냅샷이 없으면 None(페이지를 만들지 않는다).

    firm_slugs = {스냅샷 firm_key: 그 언어 트리에 실제로 선 업체 페이지 slug} — 있는 것만 링크.
    영어 트리(lang != "ko")에는 업체명·도시에 한글이 섞인 행을 싣지 않는다(1단계와 같은 규율).
    정렬: 등재 중 먼저 → 가장 최근 등재일순 → 업체명 → 경보 번호.
    """
    if not snapshot:
        return None
    slugs = firm_slugs or {}
    term_labels_ko = {**_gf.country_labels_ko(), **COUNTRY_LABELS_KO, "EU": "유럽연합"}
    rows: list[dict[str, Any]] = []
    for r in snapshot.get("listings") or []:
        if not isinstance(r, dict):
            continue
        alert_no = str(r.get("alert_no") or "")
        name = str(r.get("firm_name") or "").strip()
        country = str(r.get("country") or "").strip()
        if not (_ALERT_RE.match(alert_no) and name and country):
            continue
        city = city_label(r.get("city"))
        if lang != "ko" and _HANGUL_RE.search(name + city):
            continue
        ckey = country_key(country)
        label_ko = COUNTRY_LABELS_KO.get(ckey)
        extra_ko = EXTRA_COUNTRY_LABELS_KO.get(ckey)
        if label_ko is None and extra_ko is None:
            label_ko = term_labels_ko.get(_gf.match_country_term(country))
        country_label = (extra_ko or country) if lang == "ko" else country
        if label_ko:
            country_label = tr(label_ko)
        rows.append({
            "alert_no": alert_no,
            "firm_name": name,
            "city": city,
            "country_key": ckey,
            "country_label": country_label,
            **site_view(r),
            "n_products": len(r.get("product_codes") or []),
            "active": r.get("active") is True,
            "firm_slug": slugs.get(str(r.get("firm_key") or ""), ""),
        })
    rows.sort(key=lambda x: (not x["active"], _neg_date(x["firm_published"]),
                             x["firm_name"].casefold(), x["alert_no"]))

    counts: dict[str, int] = {}
    labels: dict[str, str] = {}
    for x in rows:
        counts[x["country_key"]] = counts.get(x["country_key"], 0) + 1
        labels.setdefault(x["country_key"], x["country_label"])
    countries = [{"key": k, "label": labels[k], "n": n}
                 for k, n in sorted(counts.items(), key=lambda kv: (-kv[1], labels[kv[0]]))]
    alerts = [{"alert_no": a, "url": alert_url(a), "title": ALERT_TITLES.get(a, ""),
               "n": sum(1 for x in rows if x["alert_no"] == a)}
              for a in sorted(_ia.ALERTS)]
    korea = [x for x in rows if x["country_key"] == KOREA]
    return {
        "measured_on": str(snapshot.get("measured_on") or ""),
        "rows": rows,
        "total": len(rows),
        "active": sum(1 for x in rows if x["active"]),
        "korea": len(korea),
        "korea_active": sum(1 for x in korea if x["active"]),
        "countries": countries,
        "alerts": alerts,
        "linked": sum(1 for x in rows if x["firm_slug"]),
    }


def _neg_date(d: str) -> str:
    """최신 날짜가 앞에 오도록 하는 정렬 키(빈 날짜는 맨 뒤)."""
    if not d:
        return "~"
    return "".join(chr(ord("9") - ord(ch) + ord("0")) if ch.isdigit() else ch for ch in d)
