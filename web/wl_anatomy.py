"""경고서한 지적 1건(국문)을 '지적 내용 · 회사 회신 · FDA 판단 · FDA 요구'로 나눈다.

## 왜 (2026-10-31)

경고서한 한 조각은 6,000자 안팎의 한 덩어리다. 그 안에는 정해진 순서가 있다 —
조사관이 본 것 → "답변서에서 귀사는 …"(회사가 약속한 것) → "… 미흡하다"(FDA 가 그
약속을 받아들이지 않은 이유) → "본 서한에 대한 답변으로 다음을 제출하라"(FDA 요구).
실무 초심자가 배울 것은 "무엇이 지적됐나"보다 **"어떤 답이 통하지 않았나"**인데, 한
덩어리로는 그 대비가 보이지 않는다. 링크드인에서 같은 서한을 이 순서로 해부한 연재가
반응을 얻는 것도 그 때문이다.

## 규율

  · **FDA 의 문장만 쓴다.** 나누기만 하고 고쳐 쓰거나 요약하지 않는다 — 각 부분은 원래
    국문 문장을 순서 그대로 이어 붙인 것이고, 모두 합치면 원래 본문이 된다(테스트가 고정).
    우리 판단을 덧붙이지 않는 문서 페이지 규율(findings_doc.html 머리 주석)과 같다.
  · **확신이 없으면 나누지 않는다.** 회신 문장과 '미흡' 문장이 둘 다 없으면 None — 화면은
    지금처럼 한 문단을 낸다. 미번역 표지·절단 표시(…)도 그대로 둔다.
  · 결정론·LLM 없음. 번역 문체가 조금씩 달라 표지어는 넉넉히 잡되, 회신 문장은 문장
    **첫머리**에서만 찾는다(본문 중간의 "회신"은 다른 뜻일 수 있다).
"""

from __future__ import annotations

import re
from typing import Any

# 문장 경계 — 국문 본문은 "…다." 로 끝나는 문장과 "시설 유지관리의 결함." 같은 짧은
# 소제목이 섞여 있다. 마침표·물음표 뒤 공백에서 자른다(약어 "U.S.C."·생략 표시
# ". . ." 뒤는 _sentences_ko 가 다시 잇는다).
# 마침표 뒤에 닫는 따옴표가 붙은 문장(…하겠다." 귀사의 회신은 …)도 문장 끝이다.
_SENT_SPLIT = re.compile(r"(?<=[.?!])\s+|(?<=다\.[\"”])\s+")

# "답변서에서 귀사는 …", "귀사의 답변은 …라고 기술한다", "귀사는 2024년 11월 27일자
# 답변서에서 …" — 날짜·수식어가 끼므로 문장 **앞 80자 안**에서 찾는다(첫머리 고정이면
# 실측 표본의 회신 문장 32건 중 4건만 잡혔다).
_RESPONSE_HEAD = re.compile(
    r"^.{0,80}?(?:답변서|회신서|서면\s*답변|답변|회신|응답)"
    r"(?:에서는|에서도|에서|에는|에\s*따르면|을\s*통해|은|는)(?:\s|,)"
)
# 회신을 받아들이지 않은 문장 — 회신/답변을 주어로 '미흡·부적절·불충분'으로 맺는다.
_INADEQUATE = re.compile(
    r"(?:답변|회신|응답)[^.]{0,400}?(?:미흡|부적절|불충분|적절하지\s*않|충분하지\s*않)"
)
# 요구사항 블록 머리 — 서한마다 거의 같은 정형문이다.
_REQUEST_HEAD = re.compile(
    r"(?:본|이)\s*(?:경고\s*)?서한에\s*대한\s*(?:답변|회신|응답)(?:으로|에서|에)"
)
# 소제목: 서술 종결 없이 마침표로 끝나는 짧은 명사구("시설 유지관리의 결함.").
# ★'함·음·임'을 서술 종결로 치면 "결함."이 소제목에서 빠진다 — 번역 문체는 "~다." 보고체라
#   명사형 종결은 소제목 쪽에만 나온다.
_HEADING = re.compile(r"^[^.]{2,50}\.$")
_PREDICATE_END = re.compile(r"(?:다|라|요|오)\s*[.?!]$")
# "다음을 관찰하였다."·"예를 들면 다음과 같다." 뒤의 짧은 명사구는 목록 항목이다.
_LIST_INTRO = re.compile(r"다음(?:을|과|의|에)")
# 첫머리 위반 요지가 두 문장일 때(둘째 문장에 조항이 붙는다) 둘 다 요지로 묶는다.
_CITATION = re.compile(r"\(\s*(?:21\s*CFR|21\s*U\.S\.C|섹션|section|FD&C)", re.I)
# "또한 귀사의 답변은 …를 평가하지 않았다" — 회신 머리말 꼴이지만 판단의 연속이다.
_JUDGMENT_MORE = re.compile(
    r"(?:답변|회신|응답)(?:은|에는|에서는)\s.*(?:않았다|않는다|않다|않았으며|없다|못하였다|못했다)\s*[.]$"
)


# ── 영어 원문 규칙(영어판 문서 페이지) ─────────────────────────────────────────────
# 원문은 표지어가 번역보다 더 정형이다("In your response, …" / "Your response is
# inadequate because …" / "In response to this letter, provide:"). 다만 소제목이 마침표
# 없이 다음 문장에 붙어 있다("…Smoke Study Deficiencies Our inspection noted …") — 문장
# 첫머리의 제목형 낱말 묶음을 떼어 소제목으로 본다.
# 인용부호로 끝난 문장(…product reliability.” Your response is inadequate.)을 가르지 않으면 회사의
# 회신이 뒤 문장에 붙어 통째로 FDA 판단이 된다(2026-12-22). 인용이 문장 중간에서 끝나는 경우와
# 헷갈리지 않게, 뒤가 주어로 시작하는 새 문장일 때만 자른다.
_EN_SENT_SPLIT = re.compile(
    r"(?<=[.?!])\s+(?=[A-Z(\"“])"
    r"|(?<=[.?!][\"”])\s+(?=(?:You|Your|However|We|This|These|The|In|Additionally|Furthermore|Although|It|FDA|Our)\b)")
_EN_ABBREV_END = re.compile(r"(?:\b(?:e\.g|i\.e|U\.S|No|Nos|Inc|Ltd|Co|Corp|Dr|Mr|Ms|vs|etc|approx|Fig|St)\.|\b[A-Z]\.)$")
# 국문 번역문에 남은 영문 약어. 국문 문장은 "다." 로 끝나므로 약어 뒤는 늘 같은 문장이다.
_KO_ABBREV_END = re.compile(r"(?:\b(?:e\.g|i\.e|No|Nos|Inc|Ltd|Co|Corp|vs|St)\.|\b[A-Z]\.[A-Z]\.(?:[A-Z]\.)?)$")
_ONLY_DOTS = re.compile(r"^[.…]+$")
_ELLIPSIS_END = re.compile(r"(?:^|\s)\.\s\.$|\s\.\s\.\s\.$")
_EN_RESPONSE_HEAD = re.compile(
    r"^.{0,80}?\b(?:[Ii]n|[Ww]ithin)\s+(?:your|its|the firm's|your firm's)\b[^.]{0,60}?\b(?:response|reply)\b"
    r"|^(?:Your|The firm's|Its)\s+(?:\w+\s+){0,4}?(?:response|reply)\s+(?:states?|stated|indicates?|indicated|says|said|commits?|committed|notes?|noted|describes?|described|includes?|included|explains?|explained|provides?|provided|proposes?|proposed)\b"
)
_EN_INADEQUATE = re.compile(
    r"\b(?:response|responses|reply)\b[^.]{0,300}?\b(?:inadequate|insufficient|not adequate|not sufficient)\b"
    r"|\binadequate because\b"
)
_EN_REQUEST_HEAD = re.compile(r"\bIn response to this letter\b")
_EN_JUDGMENT_MORE = re.compile(
    r"^(?:Additionally|Also|Furthermore|Moreover|In addition)?,?\s*(?:your|the)\s+response\s+(?:also\s+)?(?:does|did|do|fails?|failed)\s+not\b",
    re.I,
)
# ── FDA 가 회신에 담으라고 한 것 · 회사가 말한 것 (2026-12-22) ─────────────────────────
# "In your response to this letter, provide …" 는 앞으로 낼 회신에 대한 **FDA 의 요구**인데
# 머리말이 회사 회신("In your response, you state …")과 같아 회신 칸에 들어갔다.
_EN_ASK = re.compile(
    r"\b(?:in )?(?:your )?response to this (?:warning )?letter\b"
    r"|^In your response,?\s+(?:please\s+|also\s+)*(?:provide|include|submit|describe|address|explain)\b"
    r"|^Your response (?:should|must)\b", re.I)
_KO_ASK = re.compile(
    r"^(?:본|이)\s*서한에\s*대한\s*(?:귀사의\s*|귀하의\s*)?(?:답변|회신|응답).*(?:하라|야\s*한다)\s*[.:]$"
    r"|(?:답변|회신|응답)(?:에서|에는|에|은|을).*(?:제출|제공|기술|설명|포함|발송|보내)(?:하라|라|해야\s*한다|되어야\s*한다)\s*[.:]$")
# 요구 목록을 여는 문장인가(아니면 "Please address this …" 처럼 그 문장 하나로 끝난다).
_EN_ASK_OPENS = re.compile(r"^(?!Your response).*(?:\b(?:provide|include|submit)\b|:)", re.I)
_KO_ASK_OPENS = re.compile(r"다음")
# 요구 목록이 끝나고 다음 관찰이 시작되는 문장.
_EN_NEW_OBS = re.compile(r"^(?:Your firm|You) (?:also )?(?:failed|did not|do not|does not|lacked)\b|^(?:During|Our) (?:the |our )?(?:inspection|investigator)"
                         r"|^(?:Unapproved New|Misbrand|Adulterated|CGMP Consultant|Responsibilities as|Drug Production|Repeat |Quality Systems?\b)")
_KO_NEW_OBS = re.compile(r"^(?:또한\s*)?귀사는\s.*(?:않았다|못했다|못하였다)")

# 판단 뒤에 이어지는 회사의 주장("You indicate that … your controls remain effective.").
# 한 문장 안에서 FDA 의 반박까지 하는 문장("You commit to …, but …")은 판단에 둔다.
_EN_CLAIM = re.compile(
    r"^(?:(?:Additionally|Also|Furthermore|Moreover|In addition),?\s+)?(?:You|you|Your firm|your firm)\s+(?:also\s+|further\s+)?"
    r"(?:state|commit|indicate|propose|acknowledge|assert|claim|explain|plan|maintain|contend|conclude|mention)(?:s|d|ed|ted)?\b")
_EN_CLAIM_NOT = re.compile(
    r"\b(?:but|however|yet|although|fail\w*|not account|not address|does not|do not|did not provide|inappropriate"
    r"|(?:our|the|FDA(?:’s)?) inspection|investigators?|meeting)\b", re.I)
_KO_SAID = r"(?:기술|주장|약속|언급|명시|인정|제안|설명|진술|보고)(?:했|하였|한)다\s*[.]$|(?:밝혔|밝힌|밝히고 있)다\s*[.]$"
_KO_CLAIM = re.compile(r"^(?:또한\s*)?귀사는\s.*(?:" + _KO_SAID + r")|^또한\s.*고\s*(?:" + _KO_SAID + r")"
                       r"|겠다고(?:도|는)?\s*(?:" + _KO_SAID + r")")
_KO_CLAIM_NOT = re.compile(
    r"(?:지만|으나|했으나|하나|않으면서|없이|않은\s*채|무시했|점검\s*중에|조사관에게|실사\s*(?:당시|중)|이전\s*실사|회의에서|FDA와의)")
# 회사가 스스로 미흡을 인정한 회신 문장 — '회신 … 미흡'이 한 문장에 있어도 FDA 판단이 아니다.
_EN_ADMITS = re.compile(
    r"^In your response,?\s+(?:you|your firm)\s+(?:also\s+)?acknowledged? that (?!.*\byour response\b)"
    r"|^(?!.*\bresponses?\b[^.]{0,120}?\b(?:is|are|was|were)\s+(?:\w+\s+)?(?:inadequate|insufficient|not adequate|not sufficient)\b)"
    r"(?:In your response,?\s+(?:you|your firm)\b(?!.*\binadequate because\b)|Your response\b.{0,120}?\backnowledge[sd]? that\b)")
_KO_ADMITS = re.compile(r"(?:회신|답변서|답변)(?:\s*서한)?에서(?:는)?\s.*(?:" + _KO_SAID + r"|돌렸다\s*[.]$)"
                        r"|^귀사는\s*회신에서\s(?!.*회신은).*(?:불충분|미흡|부적절)\S*음을\s*인정하고\s")
# "You did not provide … in your response" — 회신이라는 말이 있어도 FDA 의 지적이다.
_EN_REBUTS = re.compile(r"^(?:(?:However|Additionally|Also|Further|Furthermore|In addition),?\s+)?(?:you|your firm)\s+(?:also\s+)?(?:did not|do not|have not|failed|fail)\b", re.I)
_KO_REBUTS = re.compile(r"^(?:그러나\s*|또한\s*)?귀사는\s*회신에서\s(?!.*(?:밝혔|약속|인정|제안했|주장)).*(?:않았다|못했다|못하였다)\s*[.]$")
# 판단이 아직 회신을 두고 하는 말인가 — 여기서 벗어나 새 관찰로 흘렀으면 주장을 회신으로 보지 않는다.
_EN_ABOUT_RESPONSE = re.compile(
    r"\bresponse\b|^(?:(?:However|Additionally|Also|Further|Furthermore|In addition),?\s+)?(?:you|your firm|it)\s+(?:also\s+)?(?:did not|do not|does not|have not|failed|fail|lack)\b", re.I)
_KO_ABOUT_RESPONSE = re.compile(r"회신|답변|응답|않았다|않는다|못했다|못하였다|때문이다")

_EN_LIST_INTRO = re.compile(r"(?:the following|for example|for instance|such as)\s*[:.]?$|:$", re.I)
_EN_HEAD_WORD = r"(?:[A-Z][\w()/&,'’-]*|\([A-Z][\w/&-]*\)|of|and|or|for|in|to|the|on|with|a|an|by|at)"
_EN_SENT_START = r"(?:Our|Your|We|The|FDA|During|Investigators|In|On|For|Additionally|Specifically|Furthermore|However|Although|While|This|These|A|An)"
_EN_HEADING_PEEL = re.compile(rf"^([A-Z][\w()/&,'’-]*(?:\s+{_EN_HEAD_WORD}){{1,9}}?)\s+(?={_EN_SENT_START}\s)")


def _en_peel_heading(sentence: str) -> "tuple[str, str] | None":
    m = _EN_HEADING_PEEL.match(sentence)
    if not m:
        return None
    head = m.group(1)
    words = head.split()
    # 제목형: 끝 낱말이 대문자로 시작하고, 2낱말 이상. "In your response" 같은 문장 첫머리는
    # 소문자 낱말이 끼어 여기 안 걸린다.
    if len(words) < 2 or not words[-1][:1].isupper() or words[0] in ("In", "On", "For", "The", "A", "An"):
        return None
    return head, sentence[m.end():]


def _sentences_en(text: str) -> "list[tuple[str, bool]]":
    raw: list[str] = []
    for piece in _EN_SENT_SPLIT.split(text.strip()):
        if raw and _EN_ABBREV_END.search(raw[-1]):
            raw[-1] = raw[-1] + " " + piece        # "e.g. The …"·"U.S. FDA" 에서 자르지 않는다
        else:
            raw.append(piece)
    out: list[tuple[str, bool]] = []
    for s in raw:
        peeled = _en_peel_heading(s) if out else None   # 첫 문장(위반 요지)에서는 떼지 않는다
        if peeled:
            out += [(peeled[0], True), (peeled[1], False)]
        elif s:
            out.append((s, False))
    return out


def _sentences_ko(text: str) -> "list[tuple[str, bool]]":
    raw: list[str] = []
    for piece in _SENT_SPLIT.split(text.strip()):
        # "21 U.S.C. 321(g)"·라벨 인용의 생략 표시 ". . ." 에서 자르지 않는다. 자르면 점만 있는 목록 줄이 생긴다.
        if raw and piece and (_ONLY_DOTS.match(piece) or _ELLIPSIS_END.search(raw[-1]) or _KO_ABBREV_END.search(raw[-1])):
            raw[-1] = raw[-1] + " " + piece
        else:
            raw.append(piece)
    return [(s, _is_heading(s)) for s in raw if s]


def _is_heading(sentence: str) -> bool:
    s = sentence.strip()
    return bool(_HEADING.match(s)) and not _PREDICATE_END.search(s) and "(21 CFR" not in s


_RULES = {
    "ko": dict(sents=_sentences_ko, response=_RESPONSE_HEAD, inadequate=_INADEQUATE,
               request=_REQUEST_HEAD, more=_JUDGMENT_MORE, list_intro=_LIST_INTRO,
               ask=_KO_ASK, ask_opens=_KO_ASK_OPENS, new_obs=_KO_NEW_OBS, claim=_KO_CLAIM,
               claim_not=_KO_CLAIM_NOT, admits=_KO_ADMITS, rebuts=_KO_REBUTS, about=_KO_ABOUT_RESPONSE),
    "en": dict(sents=_sentences_en, response=_EN_RESPONSE_HEAD, inadequate=_EN_INADEQUATE,
               request=_EN_REQUEST_HEAD, more=_EN_JUDGMENT_MORE, list_intro=_EN_LIST_INTRO,
               ask=_EN_ASK, ask_opens=_EN_ASK_OPENS, new_obs=_EN_NEW_OBS, claim=_EN_CLAIM,
               claim_not=_EN_CLAIM_NOT, admits=_EN_ADMITS, rebuts=_EN_REBUTS, about=_EN_ABOUT_RESPONSE),
}


def split_wl_finding(text: str, lang: str = "ko") -> "dict[str, Any] | None":
    """경고서한 지적 한 건(국문 번역 또는 영어 원문)을 나눈다. 나눌 근거가 부족하면 None.

    반환: {"lead": 첫 문장(위반 요지·조항),
           "issues": [{"heading", "observed", "response", "judgment", "request"}...],
               — "request" 는 지적 중간에 나온 요구다(뒤에 다른 지적이 이어질 때).
           "requests": [요구 문장...], "request_head": 요구 머리 문장}
    각 값은 원문 문장을 공백 하나로 이은 문자열(빈 부분은 "").
    """
    R = _RULES[lang]
    text = (text or "").strip()
    if not text:
        return None
    sents = R["sents"](text)
    if len(sents) < 3:
        return None

    req_at = next((i for i, (s, _h) in enumerate(sents) if R["request"].search(s)), None)
    # 요구 목록이 지적 끝까지 이어지면(뒤에 소제목·새 회신·새 관찰이 없으면) 꼬리의 요구 묶음이다.
    def _is_ask(s: str) -> bool:
        return bool(R["ask"].search(s)) and not R["request"].search(s)

    def _is_inadequate(s: str) -> bool:
        return bool(R["inadequate"].search(s)) and not R["admits"].search(s)

    def _ends_ask(s: str, short: bool) -> bool:
        return (short or bool(R["new_obs"].search(s))
                or (not R["ask"].search(s) and bool(R["response"].search(s) or _is_inadequate(s))))

    limit = len(sents) if req_at is None else req_at
    for i in range(1, limit):
        s = sents[i][0]
        if (_is_ask(s) and R["ask_opens"].search(s) and req_at is None
                and not any(_ends_ask(*later) for later in sents[i + 1:])):
            req_at = i
            break
    body = sents if req_at is None else sents[:req_at]
    tail = [] if req_at is None else [s for s, _h in sents[req_at:]]

    if (not any(R["response"].search(s) for s, _h in body)
            or not any(_is_inadequate(s) for s, _h in body)):
        return None

    n_lead = 1
    if not _CITATION.search(body[0][0]):
        n_lead = next((i + 1 for i in range(1, min(3, len(body)))
                       if _CITATION.search(body[i][0]) and not body[i][1]), 1)
    lead, rest = " ".join(s for s, _h in body[:n_lead]), body[n_lead:]
    issues: list[dict[str, list[str]]] = []
    cur: "dict[str, list[str]] | None" = None
    stage = "observed"
    prev = lead
    in_list = False
    ask_open = False     # 요구 목록이 열려 있다
    claimed = False      # 판단 뒤에 이어진 회사 주장을 받는 중

    def _new(heading: str = "") -> dict[str, list[str]]:
        item = {"heading": [heading] if heading else [], "observed": [], "response": [], "judgment": [], "request": []}
        issues.append(item)
        return item

    for n, (s, short) in enumerate(rest):
        # "다음을 관찰하였다." 뒤의 짧은 명사구는 소제목이 아니라 목록 항목이다.
        in_list = short and (in_list or bool(R["list_intro"].search(prev)))
        prev = s
        if short and not in_list:
            if cur is not None and not any(cur[k] for k in ("observed", "response", "judgment", "request")):
                cur["heading"].append(s)      # 소제목이 연달아 오면 한 머리로 묶는다
            else:
                cur, stage = _new(s), "observed"
            continue
        if cur is None:
            cur, stage = _new(), "observed"
        # 요구를 먼저 본다 — "In your response to this letter, provide …"는 회신 머리말 꼴이기도 하다.
        if _is_ask(s):
            stage, ask_open = "request", bool(R["ask_opens"].search(s))
            cur[stage].append(s)
            continue
        if stage == "request":
            if ask_open and not _ends_ask(s, False):
                cur[stage].append(s)
                continue
            cur, stage = _new(), "observed"
        inadequate = _is_inadequate(s)
        claim = (bool(R["claim"].search(s)) and not R["claim_not"].search(s)
                 and not R["response"].search(s))     # 회신 머리말은 아래 회신 규칙이 받는다
        if claimed and not claim and not R["response"].search(s):
            stage = "judgment"                # 회사 주장이 끝났다 — 그 주장에 대한 FDA 의 말로 돌아온다
        claimed = claimed and claim
        # '미흡' 판정을 먼저 본다 — "그러나 귀사의 답변은 미흡하다"는 회신 머리말 꼴이기도 하다.
        if inadequate and stage in ("response", "observed"):
            stage = "judgment"
        elif stage != "judgment" and R["more"].search(s) and not R["admits"].search(s):
            stage = "judgment"                # "귀사의 회신은 …을 다루지 않았다" — 미흡이라는 말이 없어도 판단이다
        elif stage == "judgment" and (R["more"].search(s) or R["rebuts"].search(s)):
            pass
        elif (stage == "judgment" and claim and cur["judgment"]
              and (R["about"].search(cur["judgment"][-1])
                   or (n + 1 < len(rest) and _is_inadequate(rest[n + 1][0])))):
            cur, stage, claimed = _new(), "response", True
        elif R["response"].search(s) and not inadequate:
            if stage == "judgment":
                # 소제목 없이 다음 회신 주기가 시작됐다 — 앞 주기의 판단과 다음 관찰을 가를
                # 근거가 없으므로 새 항목은 회신부터 시작한다(관찰을 지어내지 않는다).
                cur = _new()
            stage = "response"
        cur[stage].append(s)

    # 회신·판단이 없는 항목(서론성 단락·꼬리 소제목)도 버리지 않는다 — 합치면 원문이어야 한다.
    out_issues = [{k: " ".join(v) for k, v in it.items()} for it in issues]
    if not any(it["response"] and it["judgment"] for it in out_issues):
        return None

    return {
        "lead": lead,
        "issues": out_issues,
        "request_head": tail[0] if tail else "",
        "requests": tail[1:],
    }


def rejoin(parts: dict[str, Any]) -> str:
    """split_wl_finding 결과를 원래 순서로 다시 잇는다(무손실 검증용)."""
    out = [parts["lead"]]
    for it in parts["issues"]:
        out += [it[k] for k in ("heading", "observed", "response", "judgment", "request") if it[k]]
    if parts["request_head"]:
        out.append(parts["request_head"])
    out += parts["requests"]
    return " ".join(out)
