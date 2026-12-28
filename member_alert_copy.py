"""회원 알림 메일의 문구와 모양. 바꿀 말은 모두 COPY 에 있다(국문·영문). 발송·계산은 member_alert_service.py.

회사·제품·원료·공고 이름은 넣지 않는다. 받는 것은 갈래별 건수와 마이페이지 주소뿐이다(build 의 인자가 그것만 받는다).
"""
from __future__ import annotations

from html import escape

# 급한 순서. 메일의 줄 순서와 제목에 쓰는 갈래, 하루 한도가 찼을 때 먼저 보낼 순서가 모두 이것이다.
KINDS = ("late", "due7", "check", "due30", "due90", "new")

OFF = "#alerts"               # 마이페이지의 켬·끔 자리

COPY = {
    "ko": {
        "subject": "GRM 알림: {label}({value})",
        "head": "마이페이지에서 확인할 일",
        "cta": "마이페이지 열기", "path": "/me/",
        "foot": "마이페이지에 회사를 등록한 회원에게 보내는 메일입니다.",
        "off": "알림 메일 끄기",
        "late": ("기한이 지난 제출", "{n}건", "{n}건"),
        "due7": ("7일 안 기한", "{n}건", "{n}건"),
        "check": ("대상 여부·시험 종류 확인 필요", "제품 {n}개", "제품 {n}개"),
        "due30": ("30일 안 기한", "{n}건", "{n}건"),
        "due90": ("90일 안 기한", "{n}건", "{n}건"),
        "new": ("새 시그널", "{n}건", "{n}건"),
    },
    "en": {
        "subject": "GRM alert: {label} ({value})",
        "head": "Items to check on My page",
        "cta": "Open My page", "path": "/en/me/",
        "foot": "You receive this email because you added a company on your GRM My page.",
        "off": "Turn off alert emails",
        "late": ("Past due", "{n} submission", "{n} submissions"),
        "due7": ("Due within 7 days", "{n} deadline", "{n} deadlines"),
        "check": ("Scope or study type to confirm", "{n} product", "{n} products"),
        "due30": ("Due within 30 days", "{n} deadline", "{n} deadlines"),
        "due90": ("Due within 90 days", "{n} deadline", "{n} deadlines"),
        "new": ("New signals", "{n} signal", "{n} signals"),
    },
}

_FONT = ("font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',"
         "Arial,'Apple SD Gothic Neo','Malgun Gothic',sans-serif")


def build(counts: dict[str, int], *, lang: str, site_base_url: str) -> dict[str, str]:
    """갈래별 건수 → {subject, html, text}. 순수 함수."""
    lang = lang if lang in COPY else "ko"
    c = COPY[lang]
    rows = [(c[k][0], c[k][1 if counts[k] == 1 else 2].format(n=counts[k])) for k in KINDS if counts.get(k)]
    if not rows:
        raise ValueError("empty")
    subject = c["subject"].format(label=rows[0][0], value=rows[0][1])   # 가장 급한 갈래 하나만
    url = site_base_url.rstrip("/") + c["path"]
    e = escape
    line = "".join(
        '<tr><td style="padding:16px 0;border-bottom:1px solid #E6DFD8;font-size:16px;color:#141413">' + e(label) + '</td>'
        '<td align="right" style="padding:16px 0 16px 16px;border-bottom:1px solid #E6DFD8;font-size:16px;font-weight:600;'
        'color:#141413;white-space:nowrap">' + e(value) + '</td></tr>' for label, value in rows)
    html = (
        f'<!DOCTYPE html><html lang="{lang}"><head><meta charset="utf-8" />'
        '<meta name="viewport" content="width=device-width,initial-scale=1" />'
        f'<title>{e(subject)}</title></head><body style="margin:0;padding:0;background:#FAF9F5;{_FONT}">'
        '<div style="max-width:560px;margin:0 auto;padding:40px 24px;color:#3D3D3A;font-size:16px;line-height:1.6">'
        '<div style="font-size:13px;font-weight:600;color:#A14B30">Global Regulatory Monitor</div>'
        f'<h1 style="font-size:22px;line-height:1.35;color:#141413;margin:12px 0 24px">{e(c["head"])}</h1>'
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
        f'style="border-collapse:collapse;border-top:1px solid #DCD3C7;margin:0 0 32px">{line}</table>'
        f'<a href="{e(url)}" style="display:inline-block;background:#A14B30;color:#FFFFFF;text-decoration:none;'
        f'font-size:16px;font-weight:600;padding:13px 24px;border-radius:8px">{e(c["cta"])}</a>'
        '<div style="margin-top:48px;font-size:13px;line-height:1.7;color:#6C6A64">'
        f'{e(c["foot"])}<br /><a href="{e(url + OFF)}" style="color:#6C6A64;text-decoration:underline">{e(c["off"])}</a>'
        '</div></div></body></html>')
    text = "\n".join([c["head"], "", *(f"- {a}: {b}" for a, b in rows), "", f'{c["cta"]}: {url}', "",
                      c["foot"], f'{c["off"]}: {url}{OFF}'])
    return {"subject": subject, "html": html, "text": text}
