#!/usr/bin/env python3
"""EMA PRAC 신호 권고(제품 정보 변경)를 읽어 회원 시그널 '참고 규제'(242)에 넣고, 재검토(referral) 새 결론은 이슈로만 알린다.
매주 grm-ema-signals.yml 이 부른다. ENABLE_EMA_SIGNALS 가 꺼져 있으면 돌지 않는다.

읽는 것: 권고 목록 화면 한 번, 아직 읽지 않은 회의의 권고 PDF, 재검토 목록 JSON 한 번. 요청 사이는 26초. 429 를 비롯한 오류가 오면 그날은 멈춘다.
근거는 PDF 의 1절(제품 정보를 바꾸도록 한 권고)뿐이다. 2절(자료 추가 제출)·3절(그 밖의 권고)과 신호 목록 엑셀은 쓰지 않는다 —
  엑셀은 리튬(EPITT 20275)을 '제품 정보 변경'으로 적었지만 PDF 는 아직 변경을 제안하지 않는다고 적었다.
싣는 것
  RULES 에 적은 권고    사람이 성분·제형·국문을 확인한 것. 1절이 회사 제품만 가리키면 그래도 싣지 않는다.
  그 밖의 권고          1절의 범위가 제목의 성분 이름뿐이고, 그 이름이 허가 자료와 정확히 맞을 때만(242 가 잰다).
                        이상반응 이름은 영문 그대로 싣고, 국문을 채울 것은 이슈에 적는다. 국문을 저절로 만들지 않는다.
  회사 제품만 가리킨 것 싣지 않는다.
  나머지                제형·계열 이름이 섞였거나 읽지 못한 것. 싣지 않고 이슈로 보낸다. 확인하면 RULES 에 한 줄을 더한다.
기본은 읽기만. --apply 일 때만 쓴다. 종료: 0 정상 · 1 끝까지 읽지 못했거나 넣지 못했다 · 2 설정이 없다.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Any

import requests

from ema_document import extract_pdf_text, get_with_retry
from ema_nitrosamines import ReadFail, rpc

SITE = "https://www.ema.europa.eu"
LIST = SITE + "/en/human-regulatory-overview/post-authorisation/pharmacovigilance-post-authorisation/signal-management/prac-recommendations-safety-signals"
REFERRALS = SITE + "/en/documents/report/referrals-output-json-report_en.json"
GAP = 26                       # 요청 사이 초. 짧은 사이에 여덟 번쯤 읽자 429 가 돌아왔다(12-30)
SINCE = dt.date(2026, 1, 1)    # 이 날부터 열린 회의만 읽는다
REFERRAL_SINCE = "2026-12-01"  # 이 앞의 재검토 결론은 12-30 에 사람이 모두 보았다
QUIET = 100                    # 새 회의가 이만큼 없으면 목록을 제대로 읽지 못한 것으로 본다(8월에는 회의가 없다)

# 'EPITT 번호@채택한 달' → 사람이 1절과 허가 자료를 보고 적은 것.
#   names 허가 자료의 주성분 영문명과 견줄 이름. 뒤에 붙은 염·수화물은 239 의 규칙이 본다. 여기 적은 별칭은 그 권고에만 쓴다.
#   like  제품명에 있어야 하는 말   ko·signal_ko 화면의 국문(허가사항에서 쓰는 말)
RULES: dict[str, dict[str, Any]] = {
    "20204@2026-01": {"names": ["cefazolin"], "ko": "세파졸린", "signal_ko": "코니스 증후군(Kounis syndrome)"},
    # 리포좀 제제만. 허가 자료의 성분 이름은 보통 독소루비신과 같아서 제품명으로 가른다
    "20193@2026-01": {"names": ["doxorubicin"], "like": "리포좀", "ko": "페길화 리포좀 독소루비신",
                      "signal_ko": "신장에 국한된 혈전성 미세혈관병증(renal-limited thrombotic microangiopathy)"},
    "20196@2026-03": {"names": ["galantamine"], "ko": "갈란타민", "signal_ko": "악몽(nightmares)"},
    # 'Pancreatin TA'(국문 '췌장성 소화효소 TA') 는 다른 효소 이름이라 잇지 않는다
    "20205@2026-05": {"names": ["pancreatin", "pancreatin enteric coated granules", "pancreatin enteric coated pellets", "pancreatin enteric coated tablets",
                                "pancreatin enteric coated micronized tablets"],
                      "ko": "판크레아틴", "signal_ko": "바이러스 전파로 인한 감염(infection due to viral transmission)"},
    "20256@2026-06": {"names": ["gemcitabine"], "ko": "젬시타빈", "signal_ko": "호산구증가와 전신 증상을 동반하는 약물반응(DRESS)"},
    # 1절 각주: 'Valproic acid, sodium valproate, valproate semisodium, valpromide'. 발프로산마그네슘은 없다.
    # divalproex sodium = valproate semisodium: 미국 국립보건원 PubChem 의 같은 물질 이름 목록 https://pubchem.ncbi.nlm.nih.gov/compound/Divalproex-Sodium
    "20191@2026-06": {"names": ["valproic acid", "sodium valproate", "valproate semisodium", "divalproex", "valpromide"], "ko": "발프로산과 그 염",
                      "signal_ko": "아버지가 투여받은 경우 아이의 신경발달장애(neurodevelopmental disorders with paternal exposure)"},
    "20229@2026-06": {"names": ["iobitridol", "iodixanol", "iohexol", "iomeprol", "iopamidol", "iopromide", "ioversol", "ioxitalamic acid"], "ko": "요오드 조영제",
                      "signal_ko": "고정약물발진(fixed drug eruption)"},
    "20167@2026-07": {"names": ["desogestrel", "etonogestrel"], "ko": "데소게스트렐·에토노게스트렐", "signal_ko": "수막종(meningioma)"},
    # 12-30 에 정상 허가 제품이 없다. 허가되면 저절로 이어진다
    "20223@2026-09": {"names": ["oxacillin"], "ko": "옥사실린", "signal_ko": "호산구증가와 전신 증상을 동반하는 약물반응(DRESS)"},
    "20280@2026-10": {"names": ["cefpodoxime", "cefpodoxime proxetil"], "ko": "세프포독심",
                      "signal_ko": "프로톤펌프억제제(proton pump inhibitor)와의 약물상호작용으로 효과가 줄 수 있음"},
}
# 재검토 결론이 나왔을 때 이슈의 까닭 칸에 함께 적을 것
REFERRAL_NOTE = {
    "EMA/REF/0000369747": "주사용 철. 국내 허가 영문명이 EMA 와 달라 이름 규칙으로는 잡히지 않는다: iron sucrose ↔ Ferric Hydroxide Sucrose Complex, "
                          "ferric derisomaltose ↔ Iron Isomaltoside, ferric carboxymaltose. 2026-12-30 에 정상 주사제 9품목·8개사. 먹는 철분제는 빼야 한다.",
}
# 유럽 제품 정보(SmPC)의 항목 번호 → 제목에 있어야 하는 말, 표준 제목, 국문. 번호가 정해진 틀이라 여기서만 옮긴다
SECTIONS = {
    "4.1": ("indication", "Therapeutic indications", "효능·효과"), "4.2": ("posology", "Posology and method of administration", "용법·용량"),
    "4.3": ("contraindication", "Contraindications", "금기"), "4.4": ("precaution", "Special warnings and precautions for use", "특별한 경고와 주의"),
    "4.5": ("interaction", "Interaction with other medicinal products and other forms of interaction", "상호작용"),
    "4.6": ("pregnancy", "Fertility, pregnancy and lactation", "생식·임신·수유"), "4.7": ("drive", "Effects on ability to drive and use machines", "운전과 기계 조작"),
    "4.8": ("undesirable", "Undesirable effects", "이상반응"), "4.9": ("overdose", "Overdose", "과량투여"),
    "5.1": ("pharmacodynamic", "Pharmacodynamic properties", "약력학"), "5.2": ("pharmacokinetic", "Pharmacokinetic properties", "약동학"),
    "5.3": ("preclinical", "Preclinical safety data", "비임상 안전성"),
}
MONTHS = "January|February|March|April|May|June|July|August|September|October|November|December"
HOLDER = r"(?:Marketing Authorisation Holders?(?:/s)?(?: \(MAH(?:s|/s)?\))?|MAHs?(?:/s)?)"
PLAIN = r"\b(?:all|any|the|of|and|or|medicinal|medicines?|products?|containing)\b"


def clean(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def day(s: str) -> dt.date:
    try:
        return dt.datetime.strptime(s, "%d %B %Y").date()
    except ValueError:
        raise ReadFail(f"날짜를 읽지 못한다: {s[:40]}") from None


def meetings(html: str) -> list[tuple[dt.date, str]]:
    """목록 화면 → (회의 마지막 날, 권고 PDF 주소). 새것이 앞. 이름을 못 읽는 PDF 가 있으면 멈춘다."""
    out = {}
    for path in set(re.findall(r'href="(?:https://www\.ema\.europa\.eu)?(/en/documents/prac-recommendation/prac-recommendations-signals-adopted-[^"#?]+?_en(?:-\d+)?\.pdf)', html)):
        m = re.search(r"-(\d{1,2})-([a-z]+)-(20\d\d)(?:-|_)", path)
        if not m or m[2].capitalize() not in MONTHS.split("|"):
            raise ReadFail(f"회의 날짜를 읽지 못한다: {path[-90:]}")
        out[SITE + path] = day(f"{int(m[1])} {m[2].capitalize()} {m[3]}")
    if not out:
        raise ReadFail("목록에 권고 PDF 가 없다")
    return sorted(((d, u) for u, d in out.items()), reverse=True)


def scope(body: str, names: list[str]) -> tuple[str, str]:
    """1절 한 건의 '누가 바꿔야 하는가' → (all 성분 이름뿐 · named 회사나 제품 이름 · other 그 밖의 말이 섞임 · none 못 읽음, 그 글)."""
    got = [clean(x) for x in re.findall(HOLDER + r" (?:of|for) ((?:(?!MAH|Marketing Authorisation|PRAC).)*?),? should submit", clean(body))]
    kinds = set()
    for g in got:
        rest = g
        for n in sorted(names, key=len, reverse=True):
            rest = re.sub(rf"(?<![\w]){re.escape(n)}(?![\w])", " ", rest, flags=re.I)
        found = all(re.search(rf"(?<![\w]){re.escape(n)}(?![\w])", g, re.I) for n in names)
        rest = re.sub(PLAIN, " ", rest, flags=re.I)
        kinds.add("named" if re.search(r"[A-Z]", rest) else "all" if found and not re.search(r"\w", rest) else "other")
    return (kinds.pop() if len(kinds) == 1 else "other" if kinds else "none"), "; ".join(got)


def parse(text: str, url: str) -> list[dict[str, Any]]:
    """권고 PDF 글 → 1절의 권고. 머리글·건수·날짜가 어긋나면 그 PDF 전체를 읽지 못한 것으로 한다."""
    a = re.search(r"(?m)^1\. Recommendations for update of the product information\d?$", text)
    z = a and re.compile(r"(?m)^(?:2\. Recommendations for submission of supplementary|3\. Other recommendations)").search(text, a.end())
    met = re.search(r"(?m)^Adopted at the (.+? 20\d\d) PRAC meeting$", text)
    pub = re.search(rf"(?m)^(\d{{1,2}} (?:{MONTHS}) 20\d\d)1?$", text[:a.start()] if a else "")       # 첫 장의 공개일. 끝의 1 은 각주 번호
    ref = re.search(r"(?m)^EMA/PRAC/\d+/20\d\d$", text)
    if not (a and z and met and pub and ref):
        raise ReadFail("권고 PDF 의 틀이 달라졌다")
    part = text[a.end():z.start()]
    items = re.split(r"(?m)^1\.\d+\. ", part)[1:]
    if len(items) != len(re.findall(r"(?m)^EPITT No\b", part)):
        raise ReadFail("1절의 권고 수가 맞지 않는다")
    out = []
    for it in items:
        m = re.match(r"(?s)(.+?) – (.+?)\nAuthorisation procedure\n.*?^EPITT No\n(\d{4,6})\n.*?^Date of adoption\n(\d{1,2} \w+ 20\d\d)\n(.*)", it, re.M)
        if not m:
            raise ReadFail(f"권고 한 건을 읽지 못한다: {clean(it)[:60]}")
        substance = re.sub(r"(?<=[a-z])\d\b", "", clean(m[1]))                 # 각주 번호
        names = list(dict.fromkeys(clean(x).lower() for x in re.split(r"[;,]", substance)))
        adopted, body = day(m[4]), m[5]
        kind, who = scope(body, names)
        head = [(n, t.lower()) for n, t in re.findall(r"(?m)^([45]\.\d)\.? ?[-–]? ?([A-Z].*)$", body)]
        secs = [n for n in SECTIONS if any(n == h and SECTIONS[n][0] in t for h, t in head)]
        out.append({"id": f"{m[3]}@{adopted:%Y-%m}", "adopted": adopted.isoformat(), "published": day(pub[1]).isoformat(),
                    "facts": {"epitt": m[3], "substance": substance, "signal": clean(m[2]), "names": names, "scope": kind, "who": who, "sections": secs,
                              "leaflet": bool(re.search(r"(?m)^Package leaflet", body)), "meeting": clean(met[1]), "ref": ref[0], "url": url}})
    return out


def decide(row: dict[str, Any]) -> dict[str, Any]:
    """읽은 사실 + RULES → 표에 넣을 줄. held 가 비면 싣는다. auto 줄은 242 가 허가 자료와 견줘 held 를 더 채운다."""
    f, rule = row["facts"], RULES.get(row["id"], {})
    held = ""
    if f["scope"] == "named":
        held = "named"
    elif f["scope"] == "none" or not f["sections"] and not f["leaflet"]:
        held = "권고 문구를 읽지 못했다"
    elif not rule and f["scope"] == "other":
        held = "제형이나 계열 이름이 섞여 있다: " + f["who"][:200]
    label = ", ".join(f"{n} {SECTIONS[n][2]}" for n in f["sections"]) + (", 환자용 설명서" if f["leaflet"] and f["sections"] else "환자용 설명서" if f["leaflet"] else "")
    label_en = ", ".join([f"{n} {SECTIONS[n][1]}" for n in f["sections"]] + ["Package leaflet"] * f["leaflet"])
    return {"id": row["id"], "adopted": row["adopted"], "published": row["published"], "facts": f, "names": rule.get("names") or f["names"], "item_like": rule.get("like"),
            "ko": rule.get("ko"), "signal_ko": rule.get("signal_ko"), "changes": label, "changes_en": label_en, "auto": not rule, "held": held}


def conclusions(data: Any) -> list[dict[str, str]]:
    """재검토 목록 → REFERRAL_SINCE 뒤에 나온 결론. 결론의 내용(철회·제한·유지)은 목록에 없어 사람이 원문을 읽는다."""
    rows = data.get("data") if isinstance(data, dict) else None
    keys = (("prac_recommendation_date", "PRAC 권고"), ("chmp_cvmp_opinion_date", "CHMP 의견"), ("cmdh_position_date", "CMDh 결론"), ("european_commission_decision_date", "EC 결정"))
    if not isinstance(rows, list) or len(rows) < 400 or any(k not in rows[0] for k, _ in keys) or "reference_number" not in rows[0]:
        raise ReadFail("재검토 목록의 틀이 달라졌다")
    out = []
    for r in rows:
        if r.get("category") != "Human":
            continue
        for k, what in keys:
            v = str(r.get(k) or "").strip()
            if not v:
                continue
            try:
                on = dt.datetime.strptime(v, "%d/%m/%Y").date().isoformat()
            except ValueError:
                raise ReadFail(f"재검토 날짜를 읽지 못한다: {v[:30]}") from None
            if on >= REFERRAL_SINCE:
                out.append({"id": f"referral:{r['reference_number']}:{k.split('_')[0]}", "url": str(r.get("referral_url") or ""),
                            "why": f"재검토 {what} {on}: {clean(str(r.get('referral_name')))} (성분 {clean(str(r.get('international_non_proprietary_name_inn_common_name')))}). "
                                   "결론의 내용과 국내 품목을 확인한다." + (" " + REFERRAL_NOTE[r["reference_number"]] if r["reference_number"] in REFERRAL_NOTE else "")})
    return out


class Site:
    """EMA 한 곳만 천천히 읽는다. 오류가 한 번이라도 오면 그날은 더 묻지 않는다."""
    def __init__(self) -> None:
        self.asked = 0

    def get(self, url: str, accept: str = "text/html") -> Any:
        if self.asked:
            time.sleep(GAP)
        self.asked += 1
        try:
            r = get_with_retry(url, accept=accept, retry_429=False)
        except requests.RequestException as e:
            raise ReadFail(f"EMA 연결 실패({type(e).__name__})") from None
        if r.status_code != 200:
            raise ReadFail(f"EMA HTTP {r.status_code}")
        return r


def markdown(issues: list[dict[str, str]], told: str) -> str:
    new = [x for x in issues if f"<!-- {x['id']} -->" not in told]
    # EMA 글에서 온 말이 마크다운이나 멘션으로 읽히지 않게 한다
    safe = [(x, re.sub(r"([\\`*_\[\]<>@#|])", r"\\\1", x["why"]).replace("\\@", "@\u200b").replace("\\#", "#\u200b")) for x in new]
    return "".join(f"- [ ] {why} [원문]({x['url']}) <!-- {x['id']} -->\n" for x, why in safe)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--apply", action="store_true", help="표에 넣는다(기본은 읽기만)")
    ap.add_argument("--told", help="이미 이슈에 적은 글")
    ap.add_argument("--markdown", help="새로 알릴 것을 적을 파일")
    a = ap.parse_args(argv)
    url, key = os.environ.get("SUPABASE_URL", "").strip(), os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "").strip()
    if a.apply and not (url and key):
        print("SUPABASE_URL / SUPABASE_SERVICE_ROLE_KEY 가 없다", file=sys.stderr)
        return 2
    site, stop, issues, facts, read = Site(), [], [], [], []
    try:
        state = rpc(url, key, "ema_signal_state", {}) if a.apply else {}
        facts = [x for x in state.get("rows") or [] if not x["id"].startswith("mhra:")]     # 영국 줄(243)은 mhra_signals.py 의 것이다
        read = list(state.get("read") or [])
        found = meetings(site.get(LIST).text)
        if (dt.date.today() - found[0][0]).days > QUIET:
            stop.append(f"새 회의가 {QUIET}일 넘게 없다(마지막 {found[0][0]})")
        for on, pdf in sorted(found):
            if on < SINCE or pdf in read:
                continue
            body = site.get(pdf, "application/pdf,*/*;q=0.8").content
            try:
                text, status, _pages = extract_pdf_text(body)
                if not text.strip():
                    raise ReadFail(f"PDF 글이 없다({status})")
                rows = parse(text, pdf)
            except ReadFail as e:                      # 이 PDF 만 남겨 두고 다음 주에 다시 읽는다
                stop.append(f"{pdf.rsplit('/', 1)[-1]}: {e}")
                issues.append({"id": "pdf:" + pdf.rsplit("/", 1)[-1], "url": pdf, "why": f"권고 PDF 를 읽지 못했다. {e}"})
                continue
            ids = {r["id"] for r in rows}
            facts = [x for x in facts if x["id"] not in ids] + rows
            read.append(pdf)
        issues += conclusions(site.get(REFERRALS, "application/json").json())
    except (ReadFail, requests.RequestException, ValueError) as e:
        stop.append(str(e) if isinstance(e, ReadFail) else type(e).__name__)
    rows = sorted((decide(x) for x in facts), key=lambda r: (r["published"], r["id"]))
    out: dict[str, Any] = {"stopped": stop, "requests": site.asked, "read": len(read), "rows": len(rows), "named": sum(r["held"] == "named" for r in rows)}
    held = {r["id"]: r["held"] for r in rows if r["held"] not in ("", "named")}
    try:
        if a.apply and rows:
            # 멈춘 날에도 읽은 만큼은 넣는다. 확인 시각은 끝까지 읽은 날에만 올라간다
            out["saved"] = rpc(url, key, "ema_signal_replace", {"p_rows": rows, "p_read": read, "p_complete": not stop})
            held |= out["saved"].get("held") or {}
    except (ReadFail, requests.RequestException) as e:
        stop.append(str(e) if isinstance(e, ReadFail) else type(e).__name__)
    for r in rows:
        f = r["facts"]
        name = f"{f['substance']} – {f['signal']} ({f['meeting']}, EPITT {f['epitt']})"
        if r["id"] in held:
            issues.append({"id": "signal:" + r["id"], "url": f["url"], "why": f"신호 권고를 싣지 않았다: {name}. {held[r['id']]}. 확인하면 ema_signals.py 의 RULES 에 '{r['id']}' 줄을 더한다."})
        elif r["auto"] and not r["held"]:
            issues.append({"id": "ko:" + r["id"], "url": f["url"], "why": f"신호 권고를 영문 그대로 실었다: {name}. 국문 성분·이상반응 이름을 ema_signals.py 의 RULES '{r['id']}' 줄에 채운다."})
    out["issues"] = [x["id"] for x in issues]
    if a.markdown:
        told = Path(a.told).read_text(encoding="utf-8") if a.told else ""
        Path(a.markdown).write_text(markdown(issues, told), encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=1))
    if stop:
        print("끝까지 읽지 못했다: " + " · ".join(stop), file=sys.stderr)
    return 1 if stop else 0


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
