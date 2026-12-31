"""회원 알림 메일의 문구와 모양. 바꿀 말은 모두 COPY 에 있다(국문·영문). 발송·계산은 member_alert_service.py.

메일은 등록 회사 자신에게 이어진 규제 소식만 담는다. 소식마다 종류·제목(원문 그대로)·기관·날짜·기한과
해당 제품(코드·이름이 정확히 맞은 등록 회사 제품 하나와 나머지 수)을 적고, 많으면 MAX_ITEMS 건까지 보이고 나머지는 건수로 적는다.
12-30 바꿈: 옛 원칙 '회사·제품·공고 이름은 메일에 넣지 않는다'는 처리방침 예고문에 이 내용이 실리는 것을 전제로 거뒀다.
그대로인 것: 링크는 마이페이지 하나와 알림 끄기 하나뿐이고 주소에 회사·제품·소식·회원 번호를 넣지 않는다.
발송 기록 표와 공개 실행 기록에는 제목·제품을 남기지 않는다. 영문 값이 없으면 원문(국문) 그대로 두고 지어서 옮기지 않는다.
영문 제목이 없는 소식은 영문 종류 이름을 제목으로, 국문 원제목을 그 아래 줄에 적는다(마이페이지 화면과 같은 규칙).
"""
from __future__ import annotations

from datetime import date
from html import escape

# 급한 순서. 메일의 소식 순서와 제목에 쓰는 갈래, 하루 한도가 찼을 때 먼저 보낼 순서가 모두 이것이다.
KINDS = ("due7", "due30", "due90", "new")   # 지난 기한은 보내지 않는다(12-30)
MAX_ITEMS = 5
SUBJECT_TITLE = 60            # 제목 줄에 넣는 첫 소식 제목의 글자 수(화면에서만 줄인다)

OFF = "#alerts"               # 마이페이지의 켬·끔 자리(로그인해서 끈다)
OFF_TOKEN = "#off="           # 메일 하단의 한 번에 끄기 — 열쇠는 주소의 # 뒤에만 둔다(서버·방문 기록에 가지 않는다)

COPY = {
    "ko": {
        "subject": "{label} {n}건: {title}",
        "cta": "마이페이지에서 보기", "path": "/me/",
        "foot": "GRM 마이페이지에 회사를 등록하며 알림 메일을 받기로 한 회원에게 보내는 메일입니다.",
        "off": "알림 메일 끄기",
        "more": "외 {n}건은 마이페이지에서 볼 수 있습니다.",
        "due": "기한 {date}",
        "product": "해당 제품: {name}", "product_more": "해당 제품: {name} 외 {n}개",
        # 등급·규격을 확인해야 해당 여부가 정해지는 원료 규제 — 단정하지 않는다
        "uses": "해당 원료를 쓰는 제품: {name}", "uses_more": "해당 원료를 쓰는 제품: {name} 외 {n}개",
        "left": ("오늘", "{n}일 남음", "{n}일 지남"),
        # 갈래: (제목 줄·머리에 쓰는 이름, 소식 줄의 꼬리표)
        "due7": ("기한 7일 전", "기한 7일 안"),
        "due30": ("기한 30일 전", "기한 30일 안"),
        "due90": ("기한 90일 전", "기한 90일 안"),
        "new": ("새 규제 소식", "새 소식"),
        "count": "{n}건",
    },
    "en": {
        "subject": "{n} {label}: {title}",
        "cta": "View on My page", "path": "/en/me/",
        "foot": "You receive this email because you chose to get alert emails when you registered a company on your GRM My page.",
        "off": "Turn off alert emails",
        "more": "{n} more on My page.",
        "due": "Due {date}",
        "product": "Product: {name}", "product_more": "Products: {name} and {n} more",
        "uses": "Uses this ingredient: {name}", "uses_more": "Products using this ingredient: {name} and {n} more",
        "left": ("today", "{n} days left", "{n} days ago"),
        "due7": ("deadline within 7 days", "Due within 7 days"),
        "due30": ("deadline within 30 days", "Due within 30 days"),
        "due90": ("deadline within 90 days", "Due within 90 days"),
        "new": ("new regulatory update", "New"),
        "count": "{n}",
    },
}
# 영문 제목 줄의 복수형
_EN_PLURAL = {"deadline within 7 days": "deadlines within 7 days",
              "deadline within 30 days": "deadlines within 30 days", "deadline within 90 days": "deadlines within 90 days",
              "new regulatory update": "new regulatory updates"}

_FONT = ("font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',"
         "Arial,'Apple SD Gothic Neo','Malgun Gothic',sans-serif")


def _pick(item: dict, key: str, lang: str) -> str:
    """영문 메일에서 영문 값이 없으면 원문(국문) 그대로. 지어서 옮기지 않는다."""
    v = item.get(f"{key}_en") if lang == "en" else None
    return str(v or item.get(key) or "").strip()


def _titles(item: dict, lang: str) -> tuple[str, str]:
    """(제목, 아래 줄의 국문 원제목). 영문 메일에서 영문 제목이 없고 영문 종류 이름이 있을 때만 아래 줄이 있다."""
    title, label = _pick(item, "title", lang), str(item.get("label_en") or "").strip()
    return (label, title) if lang == "en" and label and not str(item.get("title_en") or "").strip() else (title, "")


def _left(due: str, today: str, c: dict) -> str:
    n = (date.fromisoformat(due) - date.fromisoformat(today)).days
    return c["left"][0] if n == 0 else c["left"][1].format(n=n) if n > 0 else c["left"][2].format(n=-n)


def _short(s: str, n: int) -> str:
    return s if len(s) <= n else s[: n - 1].rstrip() + "…"


def build(counts: dict[str, int], *, lang: str, site_base_url: str, items: "list[dict] | None" = None,
          today: str = "", off_token: str = "") -> dict[str, str]:
    """갈래별 건수와 소식 줄 → {subject, html, text}. 순수 함수.

    items: 급한 순서로 놓인 소식 {kind, title, title_en, label, label_en, org, org_en, date, due, product, product_en, products, uses}.
    kind 는 KINDS 하나, label 은 소식의 종류(회수·행정처분·재평가 공고 …), org 는 기관, date 는 공개일, due 는 기한(없으면 '').
    product 는 해당 제품 이름 하나, products 는 해당 제품 수(없으면 0 — 회사 단위 처분·실사는 줄을 넣지 않는다). uses 면 등급을 확인해야 하는 원료 규제라 "해당 원료를 쓰는 제품"으로 적는다.
    """
    lang = lang if lang in COPY else "ko"
    c = COPY[lang]
    shown = [k for k in KINDS if counts.get(k)]
    if not shown:
        raise ValueError("empty")
    items = [x for x in (items or []) if x.get("kind") in KINDS and (x.get("title") or x.get("title_en"))]
    items.sort(key=lambda x: KINDS.index(x["kind"]))
    top = shown[0]
    n_top = counts[top]
    first = next((x for x in items if x["kind"] == top), items[0] if items else None)
    title = _short(_titles(first, lang)[0], SUBJECT_TITLE) if first else ""
    if lang == "en":
        label = c[top][0] if n_top == 1 else _EN_PLURAL[c[top][0]]
        subject = c["subject"].format(n=n_top, label=label, title=title) if title else f"{n_top} {label}"
    else:
        subject = c["subject"].format(label=c[top][0], n=n_top, title=title) if title else f"{c[top][0]} {n_top}건"
    url = site_base_url.rstrip("/") + c["path"]
    off = url + (OFF_TOKEN + off_token if off_token else OFF)
    total = sum(counts[k] for k in shown)
    few = items[:MAX_ITEMS]
    rest = max(total - len(few), 0)
    head = " · ".join((c[k][0] + " " + c["count"].format(n=counts[k])) if lang == "ko"
                      else f"{counts[k]} {c[k][0] if counts[k] == 1 else _EN_PLURAL[c[k][0]]}" for k in shown)
    e = escape

    def meta(x: dict) -> list[str]:
        return [v for v in ("" if _titles(x, lang)[1] else _pick(x, "label", lang), _pick(x, "org", lang), x.get("date") or "") if v]

    def due(x: dict) -> str:
        d = x.get("due") or ""
        if not d:
            return ""
        return c["due"].format(date=d) + (", " + _left(d, today, c) if today else "")

    def product(x: dict) -> str:
        name, n = _pick(x, "product", lang), int(x.get("products") or 0)
        if not name or n < 1:
            return ""
        one, more = ("uses", "uses_more") if x.get("uses") else ("product", "product_more")
        return c[one].format(name=name) if n == 1 else c[more].format(name=name, n=n - 1)

    blocks = "".join(
        '<tr><td style="padding:20px 0;border-bottom:1px solid #E6DFD8">'
        f'<div style="font-size:13px;line-height:1.5;color:#6C6A64"><span style="color:#A14B30;font-weight:600">{e(c[x["kind"]][1])}</span>'
        + "".join(f" · {e(v)}" for v in meta(x)) + '</div>'
        f'<div style="font-size:16px;line-height:1.5;color:#141413;font-weight:600;margin-top:6px">{e(_titles(x, lang)[0])}</div>'
        + (f'<div lang="ko" style="font-size:14px;line-height:1.5;color:#3D3D3A;margin-top:4px">{e(_titles(x, lang)[1])}</div>' if _titles(x, lang)[1] else "")
        + (f'<div style="font-size:14px;line-height:1.5;color:#3D3D3A;margin-top:6px">{e(product(x))}</div>' if product(x) else "")
        + (f'<div style="font-size:14px;line-height:1.5;color:#3D3D3A;margin-top:6px">{e(due(x))}</div>' if due(x) else "")
        + '</td></tr>' for x in few)
    more = c["more"].format(n=rest) if rest else ""
    html = (
        f'<!DOCTYPE html><html lang="{lang}"><head><meta charset="utf-8" />'
        '<meta name="viewport" content="width=device-width,initial-scale=1" />'
        f'<title>{e(subject)}</title></head><body style="margin:0;padding:0;background:#FAF9F5;word-break:keep-all;{_FONT}">'
        '<div style="max-width:560px;margin:0 auto;padding:40px 24px;color:#3D3D3A;font-size:16px;line-height:1.6">'
        '<div style="font-size:13px;font-weight:600;color:#A14B30">Global Regulatory Monitor</div>'
        f'<h1 style="font-size:22px;line-height:1.35;color:#141413;margin:12px 0 24px">{e(head)}</h1>'
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
        f'style="border-collapse:collapse;border-top:1px solid #DCD3C7;margin:0 0 {"16" if more else "32"}px">{blocks}</table>'
        + (f'<p style="margin:0 0 32px;font-size:15px;color:#3D3D3A">{e(more)}</p>' if more else "")
        + f'<a href="{e(url)}" style="display:inline-block;background:#A14B30;color:#FFFFFF;text-decoration:none;'
        f'font-size:16px;font-weight:600;padding:13px 24px;border-radius:8px">{e(c["cta"])}</a>'
        '<div style="margin-top:48px;font-size:13px;line-height:1.7;color:#6C6A64">'
        f'{e(c["foot"])}<br /><a href="{e(off)}" style="color:#6C6A64;text-decoration:underline">{e(c["off"])}</a>'
        '</div></div></body></html>')
    lines = []
    for x in few:
        lines += ["- " + " · ".join([c[x["kind"]][1], *meta(x)]), *("  " + t for t in _titles(x, lang) if t)]
        if product(x):
            lines.append("  " + product(x))
        if due(x):
            lines.append("  " + due(x))
    text = "\n".join([head, "", *lines, *([""] + [more] if more else []), "", f'{c["cta"]}: {url}', "",
                      c["foot"], f'{c["off"]}: {off}'])
    return {"subject": subject, "html": html, "text": text}
