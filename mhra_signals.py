#!/usr/bin/env python3
"""영국 MHRA Drug Safety Update 가운데 사람이 확인한 글만 회원 시그널 '참고 규제'(243)에 넣고, 새 글과 고친 글은 이슈로만 알린다.
매주 grm-mhra-signals.yml 이 부른다. ENABLE_MHRA_SIGNALS 가 꺼져 있으면 돌지 않는다.

읽는 것: GOV.UK 검색 API 의 글 목록 한 번(제목·주소·날짜). 본문은 읽지 않는다. 저절로 싣는 글은 없다.
싣는 것: RULES 에 적은 글뿐이다. 사람이 본문을 읽고 성분·제품의 범위·국문을 한 줄로 적는다. 표에서도 RULES 에 없는 줄은 빠진다.
  적는 말은 'MHRA 가 안내했다'까지다. 국내 허가사항에 들어 있는지, 바꿔야 하는지는 적지 않는다.
이용 조건: GOV.UK 의 글은 Open Government Licence v3.0. 출처와 이용 조건 문구를 줄마다 근거 칸에 적는다(243).
기본은 읽기만. --apply 일 때만 쓴다. 종료: 0 정상 · 1 끝까지 읽지 못했거나 넣지 못했다 · 2 설정이 없다.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
from pathlib import Path
from typing import Any

import requests

from ema_document import get_with_retry
from ema_nitrosamines import ReadFail, rpc
from ema_signals import clean, markdown

SITE = "https://www.gov.uk"
PATH = "/drug-safety-update/"
LIST = SITE + "/api/search.json?filter_format=drug_safety_update&count=100&order=-public_timestamp&fields=title,link,public_timestamp"
SINCE = "2026-12-30"   # 이 앞의 글은 12-30 에 사람이 모두 보았다. 고친 글은 목록의 날짜가 새로 바뀌어 다시 걸린다
QUIET = 120            # 새 글이 이만큼 없으면 목록을 제대로 읽지 못한 것으로 본다(지금까지 가장 긴 사이는 두 달 남짓)

# 줄 이름 → 사람이 본문과 허가 자료를 보고 적은 것.
#   names 허가 자료의 주성분 영문명과 견줄 이름. 뒤에 붙은 염·수화물은 239 의 규칙이 본다. 다른 성분과 섞인 복합제도 잇는다.
#   only  권고의 범위가 성분보다 좁을 때만. 'ATC 코드|제품명|성상|주성분 영문명'에 맞아야 하는 정규식(대소문자 구분 없음, 243 이 잰다)
#   lines 화면의 표: 글에 적힌 제품, 안내한 내용(국문·영문)
#   joins 같은 권고가 EMA 줄(242)에 있으면 그 번호. 새 줄을 만들지 않고 그 줄의 근거에 더한다
RULES: dict[str, dict[str, Any]] = {
    # 벤조디아제핀과 Z 약물은 계열로만 적혀 있어 잇지 않는다
    "gabapentinoids-2026-01": {
        "link": "improving-information-supplied-with-gabapentinoids-pregabalin-slash-gabapentin-benzodiazepines-and-z-drugs", "published": "2026-01-08",
        "title": "Improving Information Supplied with Gabapentinoids (Pregabalin/Gabapentin), Benzodiazepines and Z-Drugs",
        "names": ["gabapentin", "pregabalin"], "ko": "가바펜틴·프레가발린", "en": "Gabapentin, pregabalin",
        "lines": [["가바펜틴, 프레가발린(뇌전증에 쓰는 경우는 이 검토에서 빠졌다)", "Gabapentin and pregabalin (use for epilepsy was outside this review)",
                   "중독·의존·금단·내성 위험의 경고를 제품 정보와 겉포장에서 강화한다", "Strengthened warnings on addiction, dependence, withdrawal and tolerance in the product information and on the packaging"]]},
    # 본문이 '모든 GLP-1 수용체 작용제'라고 적어 인슐린 복합제도 잇는다
    "glp1-pancreatitis-2026-01": {
        "link": "glp-1-receptor-agonists-and-dual-glp-1-slash-gip-receptor-agonists-strengthened-warnings-on-acute-pancreatitis-including-necrotising-and-fatal-cases",
        "published": "2026-01-29",
        "title": "GLP-1 receptor agonists and dual GLP-1/GIP receptor agonists: strengthened warnings on acute pancreatitis, including necrotising and fatal cases",
        "names": ["dulaglutide", "exenatide", "liraglutide", "semaglutide", "tirzepatide"], "ko": "GLP-1 계열", "en": "GLP-1 and dual GLP-1/GIP receptor agonists",
        "lines": [["둘라글루타이드, 엑세나타이드, 리라글루티드, 세마글루티드, 터제파타이드", "Dulaglutide, exenatide, liraglutide, semaglutide and tirzepatide",
                   "급성 췌장염 경고를 강화한다. 괴사성 췌장염과 사망 보고를 더한다", "Strengthened warnings on acute pancreatitis, with reports of necrotising and fatal cases"]]},
    # 위와 다른 권고라 줄을 따로 둔다. 본문이 다른 GLP-1 제제는 검토하지 않았다고 적었다
    "semaglutide-naion-2026-02": {
        "link": "semaglutide-wegovy-ozempic-and-rybelsus-risk-of-non-arteritic-anterior-ischemic-optic-neuropathy-naion", "published": "2026-02-05",
        "title": "Semaglutide (Wegovy, Ozempic and Rybelsus): risk of Non-arteritic Anterior Ischemic Optic Neuropathy (NAION)",
        "names": ["semaglutide"], "ko": "세마글루티드", "en": "Semaglutide",
        "lines": [["세마글루티드", "Semaglutide", "비동맥염성 전방 허혈성 시신경병증(NAION) 위험을 제품 정보에 더한다. 이 병이 확인되면 투여를 멈춘다",
                   "Risk of non-arteritic anterior ischaemic optic neuropathy (NAION) added to the product information; stop treatment if confirmed"]]},
    # 코에 쓰는 것만. 본문이 '이 성분이 든 분무제와 점비제'라고 적어 복합제도 잇는다. 12-30 에 정상 44품목이 모두 코에 쓰는 제품이었다
    "nasal-decongestants-2026-04": {
        "link": "nasal-decongestant-sprays-and-drops-containing-xylometazoline-hydrochloride-slash-oxymetazoline-hydrochloride-increased-risk-of-rebound-congestion-rhinitis-medicamentosa-and-tachyphylaxis-with-overuse", "published": "2026-04-30",
        "title": "Nasal decongestant sprays and drops containing xylometazoline hydrochloride / oxymetazoline hydrochloride: increased risk of rebound congestion, rhinitis medicamentosa, and tachyphylaxis with overuse",
        "names": ["xylometazoline", "oxymetazoline"], "only": "^R01|나잘|비강|점비", "ko": "자일로메타졸린·옥시메타졸린(코에 쓰는 제품)", "en": "Xylometazoline, oxymetazoline (nasal products)",
        "lines": [["자일로메타졸린염산염이나 옥시메타졸린염산염이 든 코 분무제와 점비제", "Nasal sprays and drops containing xylometazoline hydrochloride or oxymetazoline hydrochloride",
                   "이어서 5일을 넘겨 쓰지 않는다. 오래 쓰면 반동성 코막힘과 약물성 비염이 생길 수 있다", "Do not use for more than 5 consecutive days; longer use can lead to rebound congestion and rhinitis medicamentosa"]]},
    # 본문의 범위: 피나스테리드 1 mg(탈모)·5 mg(전립선비대증), 두타스테리드 단일제와 탐스로신 복합제.
    # 뿌리는 제품, 다른 함량(0.2·1.3·1.5 mg), 미녹시딜·타다라필 복합제는 본문에 없어 뺀다(12-30 에 11품목)
    "finasteride-dutasteride-2026-05": {
        "link": "finasteride-and-dutasteride-updated-safety-warnings-for-psychiatric-side-effects-and-sexual-dysfunction", "published": "2026-05-11",
        "title": "Finasteride and Dutasteride – updated safety warnings for psychiatric side effects and sexual dysfunction",
        "names": ["finasteride", "dutasteride"], "ko": "피나스테리드·두타스테리드", "en": "Finasteride, dutasteride",
        "only": r"^(?!.*(스프레이|0\.2\s*mg|1\.[35]\s*밀리그램)).*\|(Finasteride|Dutasteride(/Tamsulosin[^/|]*)?|Tamsulosin[^/|]*/Dutasteride)$",
        "lines": [["피나스테리드 1 mg(남성형 탈모)", "Finasteride 1 mg (male pattern hair loss)",
                   "성기능 이상이 기분 장애로 이어질 수 있다는 경고를 더한다. 우울이나 자살 생각이 생기면 복용을 멈추고 의료진에게 알린다",
                   "New warning that sexual dysfunction may contribute to mood disorders; stop and contact a healthcare professional if depression or suicidal thoughts develop"],
                  ["피나스테리드 5 mg(전립선비대증)", "Finasteride 5 mg (benign prostatic hyperplasia)", "우울이나 자살 생각이 생기면 되도록 빨리 의료진과 상의한다",
                   "Consult a healthcare professional as soon as possible if depression or suicidal thoughts develop"],
                  ["두타스테리드(단일제, 탐스로신 복합제)", "Dutasteride (alone or with tamsulosin)", "같은 계열인 피나스테리드에서 기분 변화가 보고되었다는 경고를 예방 차원에서 더한다",
                   "Precautionary warning that mood alterations have been reported with finasteride, a medicine of the same class"]]},
    "domperidone-2026-07": {
        "link": "domperidone-new-contraindication-in-patients-with-phaeochromocytoma-due-to-the-risk-of-severe-hypertension", "published": "2026-07-21",
        "title": "Domperidone: new contraindication in patients with phaeochromocytoma due to the risk of severe hypertension",
        "names": ["domperidone"], "ko": "돔페리돈", "en": "Domperidone",
        "lines": [["돔페리돈", "Domperidone", "갈색세포종이 있거나 의심되는 환자에게 금기. 심한 고혈압이 생길 수 있다",
                   "Contraindicated in patients with confirmed or suspected phaeochromocytoma because of the risk of severe hypertension"]]},
    # EMA 권고를 영국이 받아들인 글. 새 권고는 데소게스트렐·에토노게스트렐뿐이고 나머지 프로게스토겐은 전에 낸 안내를 되풀이한 것이다
    "progestogens-2026-12": {
        "link": "progestogen-containing-medicines-be-aware-of-a-small-increased-risk-of-meningioma-with-certain-products", "published": "2026-12-07",
        "title": "Progestogen containing medicines: be aware of a small increased risk of meningioma with certain products",
        "names": ["desogestrel", "etonogestrel"], "joins": "20167@2026-07", "ko": "데소게스트렐·에토노게스트렐", "en": "Desogestrel, etonogestrel", "lines": []},
}


def rows() -> list[dict[str, Any]]:
    """RULES → 표(ema_signal)에 넣을 줄. held 'mhra' 는 EMA 쪽 함수(242)가 이 줄을 싣지 않게 하는 표시다."""
    return [{"id": "mhra:" + k, "published": r["published"], "names": r["names"], "ko": r["ko"],
             "facts": {"url": SITE + PATH + r["link"], "title": r["title"], "substance": r["en"], "lines": r["lines"], "only": r.get("only"), "joins": r.get("joins")}}
            for k, r in RULES.items()]


def articles(data: Any) -> list[dict[str, str]]:
    """목록 → [{url, title, on}]. 새것이 앞. 틀이 다르면 멈춘다."""
    got = data.get("results") if isinstance(data, dict) else None
    if not isinstance(got, list) or len(got) < 100:
        raise ReadFail("MHRA 글 목록의 틀이 달라졌다")
    out = []
    for x in got:
        link, title, on = (str(x.get(k) or "") for k in ("link", "title", "public_timestamp"))
        if not link.startswith(PATH) or not title:
            raise ReadFail(f"MHRA 글을 읽지 못한다: {link[:60]}")
        try:
            dt.date.fromisoformat(on[:10])
        except ValueError:
            raise ReadFail(f"MHRA 글의 날짜를 읽지 못한다: {on[:30]}") from None
        out.append({"url": SITE + link, "title": clean(title), "on": on[:10]})
    return sorted(out, key=lambda x: x["on"], reverse=True)


def to_check(found: list[dict[str, str]], today: dt.date) -> list[dict[str, str]]:
    """사람이 볼 것: SINCE 뒤에 나오거나 고친 글, 실은 글인데 목록에서 사라진 것."""
    ours = {SITE + PATH + r["link"]: k for k, r in RULES.items()}
    out = [{"id": f"mhra:{x['url'].rsplit('/', 1)[-1]}@{x['on']}", "url": x["url"],
            "why": f"MHRA 안전성 안내 {x['on']}: {x['title']}. " + (f"실은 글({ours[x['url']]})을 MHRA 가 고쳤다. 본문을 다시 견준다." if x["url"] in ours else
                                                          "본문을 읽고, 국내 품목이 있는 성분이면 mhra_signals.py 의 RULES 에 한 줄을 더한다.")}
           for x in found if x["on"] >= SINCE]
    here, floor = {x["url"] for x in found}, max(found[-1]["on"], (today - dt.timedelta(365)).isoformat())
    return out + [{"id": "mhra-gone:" + k, "url": u, "why": f"실은 MHRA 글이 목록에 없다: {RULES[k]['title']}. 내렸는지 확인한다."}
                  for u, k in ours.items() if u not in here and RULES[k]["published"] > floor]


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
    stop, issues = [], []
    out: dict[str, Any] = {"stopped": stop, "rows": len(RULES)}
    try:
        r = get_with_retry(LIST, accept="application/json", retry_429=False)
        if r.status_code != 200:
            raise ReadFail(f"GOV.UK HTTP {r.status_code}")
        found, today = articles(r.json()), dt.date.today()
        issues = to_check(found, today)
        if (today - dt.date.fromisoformat(found[0]["on"])).days > QUIET:
            stop.append(f"새 글이 {QUIET}일 넘게 없다(마지막 {found[0]['on']})")
    except (ReadFail, requests.RequestException, ValueError) as e:
        stop.append(str(e) if isinstance(e, ReadFail) else type(e).__name__)
    if a.apply:
        try:
            # 목록을 못 읽은 날에도 확인해 둔 줄은 넣는다. 확인 시각은 목록을 읽은 날에만 올라간다
            out["linked"] = rpc(url, key, "mhra_signal_replace", {"p_rows": rows(), "p_complete": not stop})
        except (ReadFail, requests.RequestException) as e:
            stop.append(str(e) if isinstance(e, ReadFail) else type(e).__name__)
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
