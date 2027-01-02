#!/usr/bin/env python3
"""[483 구체 내용 · 2026-11-10] 상세 국문 번역 검증 — 결정론 규칙(LLM 없음).

번역은 세션의 하위 에이전트(구독 경로)가 하고, 이 검사가 outbox 에 올리기 전과 CI 에서 같은 규칙으로 거른다.
규칙(하나라도 어기면 그 항목은 실격):
  ① 국문에 한글이 있고 한자(CJK 통합 한자)가 없다.
  ② 영문의 숫자 묶음(수치·연도·날짜·CFR 조항 번호·로트 번호)이 국문에 모두 있다.
  ③ 가림 표시 `[redacted]` 개수가 같다.
  ④ 길이 비율(국문 글자 수 / 영문 글자 수)이 0.2~1.3 — 누락·덧붙임 방어.
  ⑤ 영문의 대문자 약어·코드(예: SOP-QC-012, HEPA, CAPA)가 국문에 그대로 있다.

[11-15 읽기 좋음 · strict] 대표 신고("이러면 사람들이 어떻게 읽겠어") — 국문에 OCR 찌꺼기가 그대로 남았다.
  원인은 옛 지침 "판독 잡음은 원문 그대로 둔다"와 ③의 개수 일치였다. 영문 원문(detail_text)은 저장값
  그대로 두고 **국문만** 읽히게 옮긴다(지침: docs/specs/483_detail_translation_brief.md).
  strict=True 일 때 아래를 더 본다(옛 배치 파일은 옛 규칙만 — tests 의 LEGACY 목록):
  ⑥ form_block     — 483 양식 칸(DISTRICT ADDRESS·Industry Information·NAME AND TITLE…·Fax:)이 국문에 남음
  ⑦ estab_header   — 쪽 머리글의 업소 유형 줄("Japan API Manufacturer"·"producer of …")이 국문에 남음
  ⑧ redact_variant — 가림 표시가 [redacted] 가 아닌 꼴((b)(4)·b) (4)·() (4))로 남음
  ⑨ untranslated   — 영어 문장 조각(낱말 5개 이상 연속, 기능어 2개 이상)이 번역되지 않고 남음
  ⑩ ocr_token      — 낱말 속에 숫자·기호가 낀 OCR 찌꺼기(c0A·ste1ile)가 남음
  ③은 "국문 ≥ 영문"으로 완화한다(깨진 가림 표시를 [redacted] 로 바로잡으면 늘 수 있다).
  ②·⑤는 영문의 양식 칸·머리글 줄 근처에만 있던 숫자·코드와 글자 사이에 낀 숫자(c0A 의 0)를 면제한다.
"""
from __future__ import annotations

import json
import re
import sys
from collections import Counter
from difflib import SequenceMatcher
from functools import lru_cache
from pathlib import Path
from typing import Any

_HANGUL_RE = re.compile(r"[가-힣]")
_HANJA_RE = re.compile(r"[一-鿿㐀-䶿]")
_NUM_RE = re.compile(r"\d+(?:[.,/:\-]\d+)*")
_CODE_RE = re.compile(r"\b(?=[A-Z0-9\-]*[A-Z]{2})[A-Z][A-Z0-9]*(?:-[A-Z0-9]+)*\b")
_REDACTED = "[redacted]"
RATIO_MIN, RATIO_MAX = 0.2, 1.3
# 대문자라도 번역되는 것이 자연스러운 낱말(문장 첫머리·강조·양식 문구)
_CODE_ALLOW = {"I", "A", "B", "C", "D", "E", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X",
               "OBSERVATION", "SPECIFICALLY", "FOR", "THE", "AND", "OR", "OF", "NOT", "NO", "ON", "IN",
               "TO", "AT", "BY", "IS", "ARE", "WAS", "WERE", "YOUR", "FIRM", "NOTE", "NA", "N", "AM", "PM"}


# ── strict(읽기 좋음) 규칙 ──────────────────────────────────────────────
FORM_BLOCK_RE = re.compile(
    r"Industry\s*Info|www\.?\s*fda\.?\s*gov|DISTRICT\s+(?:OFFICE\s+)?ADD?RESS|NAME\s+AN[DO]\s+TITLE"
    r"|TO\s+WHOM\s+REPORT|FEI\s+NUMBER|DATE\(?S\)?\s+OF\s+INSPEC|\bFax\s*:|\bPhone\s*:"
    r"|ESTABLISHMENT\s+INSPECTED|STREET\s+ADDRESS|EMPLOYEE\(?S\)?\s+SIGNATURE|SEE\s+REVERSE"
    r"|INSPECTIONAL\s+OBSERVATIONS|\bPAGE\s+\d+\s+OF\s+\d+|PREVIOUS\s+EDITION|HEALTH\s+AND\s+HUMAN\s+SERVICES"
    # OCR 로 철자가 깨진 양식 칸(실측: "Sff REVERSE Of THIS PAGE"·"STATEANDZIPCODE"·"ESTABLISMENTINPECTED"·"FORM FOA 483")
    r"|REVERSE\s*O\S?\s*THIS\s*PAGE|STATE\s*AND\s*ZIP|ZIP\s*CODE|ESTABL\w*\s*IN\w{0,3}PECTED|\bFORM\s+F\S{1,2}\s+483"
    # 실측: "CHY, STATE. ZJPCOOE, COUNTRY"·"c1rv, STAT!:. ZIPCC0E"·"DATEiSJ OF INSPtiCTtON"·"STREET ACCRESS"·"TYPE ESTAB.ISMMENT"
    r"|\b\S{1,4}[,.]?\s*STAT\S{0,3}[,.]?\s*Z\S{1,2}P\s*\S{2,4}E\b|ZIP\s*\S{3,4}E[,.]?\s*COUNTRY|\bCOUNTRY\s+\S{0,2}\s*T\S?PE\b"
    r"|DATE\S{0,4}\s*OF\s*INSP\S*|STRE?E?T\s+A\S{1,3}RESS|TYPE\s+EST\S*"
    # 실사관 서명 칸(실측: "Muna Alghari beh, Investi gator"·"PREVIOUS EDmON OBSOLEJE"·"FORM FDA ~83 (09/08)")
    r"|,\s*(?:Senior\s+|Lead\s+)?I\s?n\s?v\s?e\s?s\s?t\s?i\s?g\s?a\s?t\s?o\s?r\b|\bDATE\s+ISSUED\b"
    # 실측: "FEINUMBER 300382.1988"·"OATE(S) Of INSPECTl::>N"·"…483response@fda.hhs.gov"·"TO WiOM REPORT ISSUED"
    r"|\bFEI\s*NUMBER|\b[OD]ATE\(?S\)?\s+O[Ff]\s+INSP|483\s*respon\S*|REPORT\s+IS\S*ED\b"
    r"|\b[CQO]\S?[TI]?Y[,.]?\s*STAT\S{0,3}[,.]?\s*Z\S{1,2}P|\bF\s?I\s?R\s?M\s?N\s?A\s?M\s?E\b|STREET\s+AD\S{2,5}"
    r"|PREVIOUS\s+ED\S{2,5}\s+OBSOL|\bFORM\s+FDA\s+\S{2,4}\s*\(\d\d/\d\d\)|Digitally\s+signed",
    re.IGNORECASE)
# [#2074 · 12-08] OCR 로 철자가 심하게 깨진 양식 칸 표지 — 다시 읽기로 늘어난 영문에서 실측(12-07 재번역 실격 32행):
#   "EMPLO~VEE(S) SICNATWIE"·"OATG:ISSUEO"·"FEIN\IM8ER"·"DATE{S) OF 1/ISPECliON"·"S11\TE.:r:IP cooe, COUliTm'"·
#   "EIITABI.ISHMENT NSP€0TEO"·"l>F:PARTMENT OF HEALTII ANO Hli!\IAN SERVICF.S"·"ADORES$ AID PHO~E NU.,BER".
# 양식 칸은 늘 대문자로 찍히므로 **대소문자를 가린다** — 본문 소문자("the inspection", "issued a recall")는 걸리지
# 않아 본문 숫자·코드 대조는 그대로 남는다(tests: GarbledFormMaskTest — 뮤테이션·소문자 본문·강조 문장).
_FORM_OCR_ALTS = (
    # 서명·발행일 칸
    r"\bEMPL\S{0,3}[VY]\S?EE|\bS[I1l]\S?[CG]?N\S{0,3}(?:ATURE|ATWIE|A\S?TURE|A\S?\s?J)"
    r"|\b[OD0]\S?A\S?T\S?[EG£F]\S{0,4}\s?[I1l]\S?S{1,2}\S{0,3}[UJ]?\S{0,2}[EG]\S?[DO0I)]"
    r"|\b[OD0]ATE\S{0,3}\s?[I1l]S\S{0,2}\s?[\"'`]?\s?[UJ]?[EG]?[DO0]\b|\bDATE\s+IS\S{0,3}\s+JED\b"
    # FEI 번호·날짜 칸
    r"|\bFE[I1l]\s?N\S{0,3}[UI1lM]?\S{0,2}[MB8]\S{0,2}ER|\bFEI\s+NU\S{1,4}ER"
    r"|\b[OD0]ATE\S{0,5}\s?\S{0,4}\s?(?:O[Ff]\s?)?\S{0,3}[I1l/]?\S?[NS]\S{0,2}P\S{1,4}[CT]\S{0,3}[OI]\S?[N~,]?"
    # 주소·도시·우편번호·국가 칸
    r"|\bA(?![A-Z]*(?:ED|ING)\b)[DOC0]{2}[RI1l]{1,2}E\S{0,2}S\S?|\bPH\S?O?\S?[NE]\S?E?\s+N\S{0,3}[UI1lM]?\S{0,3}[BE8]\S{0,2}ER"
    r"|\bCITY\W{0,3}\s?S\S{1,4}E\b|\b[Z2][IlJf1/]\S?P\s?[CO0]{1,2}\S{0,3}[EeD]\b|\b[Z2][IlJf1/]P\s?[cC][oO]{2}[eE]\b"
    r"|\bCOU(?!NTS?\b|NTED\b|NTING\b)\S{1,4}[TY]\S{1,3}|\bCOUNTR\S?Y\b"
    # 업소 유형 칸은 "ESTABLISHMENT INSPECTED" 짝으로만 — 본문 강조 문장의 "ESTABLISHMENT INSPECTION"(…FROM THE 2013
    # ESTABLISHMENT INSPECTION)은 가리지 않는다. 깨진 INSPECTED 는 끝이 ED·EO·eO·1ED·tW 로 남는다.
    r"|\bE\S{0,2}[ST]\S{0,2}A\S{0,3}[BI1l]\S{0,4}[SI]\S{0,3}[HM]\S{0,3}E\S?NT\s+[I1lN]\S{3,10}(?:[EeC1][DO0]|tW)\b"
    r"|\b\S{0,3}NSP\S{1,2}[OC0]T\S?E[OD0]\b|\bINSPEC\S{0,3}TEO\b"
    # 성명·직함 칸·보고 대상
    r"|\bNAME\s+AN[DO0]\s+T\S{0,3}[LT]\S{0,2}E\b|\bT\S?ITLE\s+O\S\s+\S{0,3}N\S{0,3}[DO0]\S{0,3}[VI]\S{0,3}[DO0]\S{0,2}UAL"
    r"|\bTO\s?\S{0,3}[WV]\S?[HI]?\S?OM\b|\b\S{0,3}[RE]\S?PO\S?R\S?T\s+IS\S{1,4}[EO0][DO0)]"
    # 부처 머리글(DEPARTMENT OF HEALTH AND HUMAN SERVICES · FOOD AND DRUG ADMINISTRATION)
    r"|\bDEPARTMENT\s+O\S\s+\S{0,2}EAL\S{0,3}|\b\S{0,3}EP\S?A\S{0,3}RT\S{0,3}ENT\s+O\S\s+\S{0,3}[EI]AL"
    r"|\bH\S{0,4}A\S?N\s+SER\s?V\S{0,3}C\S{0,3}S\b|\bF\S?OOD\s+\S{0,2}N\S?[DO0]?\s?DR\S{1,2}[GC]\s+A\S{0,2}M"
    r"|\bA[DO0]M\S{2,6}STRAT\S{0,4}|\bD[I1l]?S\S?TR\S?[I1l]?C\S?T\s?A\S{0,2}[DO0]{0,2}RES"
    # 쪽 꼬리말(SEE REVERSE OF THIS PAGE · FORM FDA 483 (09/08) · PREVIOUS EDITION OBSOLETE · INSPECTIONAL OBSERVATIONS)
    r"|\bSEE\s?REVER\S{1,3}|\bREVERSE\s+OF\b|\bOF\s+THIS\s+PAGE\b|\bFOR\S{1,3}\s?F\s?D\s?A\b|\bOBSOLE\S{1,3}"
    r"|\bINSPECTIO\S?\s?\S{0,2}\s?\S?L?\s?OBS|\bPREVIOUS\s+E\S{1,3}T\S{1,4}|\bSEE\s+REV\s?E\S{0,2}\s?S\s?E\b"
    # 483 뒷면 고지문("THIS DOCUMENT LISTS OBSERVATIONS … DO NOT REPRESENT A FINAL AGENCY DETERMINATION … IF YOU HAVE AN
    # OBJECTION REGARDING … SUBMIT THIS INFORMATION TO FDA") — 판에 박힌 양식 문구다.
    r"|\bDOCU\S{0,3}\s?\S{0,3}ENT\s?LISTS|\bAGE\S{0,2}CY\s+\S?ETER|\bOBJE\S{0,3}ION\s+R\S{0,2}GAR|\bOR\s?SUBMIT\s?TH\S{1,2}S"
    r"|\bCORRECTIVE\s+ACTION\s+IN\s+RESPONSE\s+TO\s+AN|\bREPRESENT\S{0,3}\s?ATIVE\S{0,4}\s+\S{0,6}\s+\S?E\s+\S{0,3}SPECT"
    # FDA 본청 주소·팩스·Industry Information 칸("12420 Parklawn Drive"·"Eax:"·"lndu,tl') lnforma11on")
    r"|\bParkl(?:\S{0,3}wn\b|\S{0,8}\s+Dr)|\b[FE][.a]\S?x\s?:|\b[Il1]ndu\S{1,4}\s?\S{0,3}\s+\S?nfor\S{0,2}m"
    # 업소 주소 칸 — 표지 없이 값만 남은 꼴: 인도 우편번호+India("Telangana 509302 India … Sy No. 411/P"), 업소 유형 값
    # ("C:A 30501 f-- Produc~r of St<:ril<:!") 앞의 주소, 더 깨진 FEI 표지("FE' NL~IBER")
    r"|\b\d{6}\s+India\b|\bProduc\S{0,3}r\s+of\s+St|\bFE['`’]\s?N\S{0,3}[MB8]\S{0,2}ER"
    # 실사관 직함("nves~ i gato~"·"Inve!:it::..gato:r:"·"nvestigdCO~") — 문장 첫머리 "Investigation" 은 빼려고 gat 뒤 o 를 본다
    # 본문 주어 "Investigators observed …" 는 직함이 아니다 — 복수형 뒤에 소문자 낱말이 오면 뺀다
    r"|\b(?![I\[]?nvestigators\s+[a-z])(?:[I\[]?nve\S{0,4}\s?\S{0,4}\s?[gq]\s?\S?at[oO0~]\S{0,3}|nvestig(?!at[i1l]on)\S{1,5})")
# 표지는 모두 대문자·숫자·기호나 "lndu"·"nve" 로 시작한다 — 시작 자리를 먼저 거르면 본문 소문자 낱말마다 40여 갈래를
# 시험하지 않는다(outbox 전수 CI 관문 시간).
FORM_OCR_RE = re.compile(r"(?<![A-Za-z0-9])(?=[A-Z0-9\[!$£(|]|l[A-Z]|lndu|nve)(?:" + _FORM_OCR_ALTS + ")")
# 정규식으로 다 못 쫓는 더 깨진 꼴("Oli JIEAL'fH"·"NJORESS"·"ESTASUSI<:JEHT"·"CMP~OYEE"·"6iS1RICT AOc;tF-SS")은
# 낱말 닮음으로 찾는다. 대문자 위주 낱말만 보고(본문 소문자 문장 제외), 양식 낱말이 60자 안에 **둘 이상** 모일 때만
# 양식 칸으로 본다 — 본문 강조 문장("THIS IS A REPEAT OBSERVATION")의 낱말 하나로는 가리지 않는다. 모인 낱말 가운데
# 하나는 **깨진 꼴**이어야 한다: 본문 강조 문장은 철자가 멀쩡하다("THE FIRM ISSUED A REPORT" 는 가리지 않는다).
# OBSERVATION·INSPECTION 은 본문 강조 문장에 늘 나오므로 뺀다(양식 꼬리말은 정규식이 맡는다).
_FORM_VOCAB = ("DEPARTMENT", "HEALTH", "HUMAN", "SERVICES", "ADMINISTRATION", "DISTRICT", "ADDRESS", "PHONE",
               "NUMBER", "EMPLOYEE", "SIGNATURE", "ISSUED", "ESTABLISHMENT", "INSPECTED", "COUNTRY",
               "STREET", "REVERSE", "OBSOLETE", "PREVIOUS", "EDITION", "INDIVIDUAL", "TITLE", "REPORT", "ZIPCODE",
               "FIRMNAME", "STATE", "WHOM", "DATES", "AMENDMENT")
_OCR_MAP = str.maketrans({"0": "O", "1": "I", "l": "I", "|": "I", "!": "I", "5": "S", "$": "S", "8": "B",
                          "6": "G", "£": "E", "€": "E", "(": "C", "2": "Z"})
_TOKEN_RE = re.compile(r"\S+")
_VOCAB_MIN_RATIO = 0.75
_VOCAB_CLUSTER = 60


def _vocab_hit(raw: str) -> int:
    """0 = 양식 낱말 아님, 1 = 철자가 멀쩡한 양식 낱말, 2 = 깨진 양식 낱말."""
    letters = [c for c in raw if c.isalpha()]
    if len(letters) < 3 or sum(c.isupper() for c in letters) < 0.6 * len(letters):
        return 0
    if not _vocab_norm_hit(re.sub(r"[^A-Z]", "", raw.translate(_OCR_MAP).upper())):
        return 0
    # 깨진 꼴 = 대문자 말고 다른 글자(숫자·기호·소문자)가 낀 낱말. 대문자로만 된 닮은 낱말(REDACTION≈EDITION·
    # PREVIOUSLY·DATE)은 본문에도 흔한 다른 낱말이라 멀쩡한 꼴로 센다.
    return 2 if re.search(r"[^A-Z]", raw.rstrip(".,:;")) else 1


@lru_cache(maxsize=65536)
def _vocab_norm_hit(norm: str) -> bool:
    # 가림 도장(REDACTION·RED ACTION)은 EDITION 과 닮았지만 본문 한가운데 찍힌다 — 양식 낱말로 세지 않는다.
    if len(norm) < 4 or "DACT" in norm or "EDACT" in norm:
        return False
    for w in _FORM_VOCAB:
        if abs(len(w) - len(norm)) <= 3:
            sm = SequenceMatcher(None, norm, w)
            if sm.real_quick_ratio() >= _VOCAB_MIN_RATIO and sm.quick_ratio() >= _VOCAB_MIN_RATIO \
                    and sm.ratio() >= _VOCAB_MIN_RATIO:
                return True
    return False


def _vocab_spans(en: str) -> list[tuple[int, int]]:
    toks = [(m.start(), m.end(), m.group(0)) for m in _TOKEN_RE.finditer(en)]
    hits: list[tuple[int, int, int]] = []
    for i, (a, b, t) in enumerate(toks):
        kind = _vocab_hit(t)
        if kind:
            hits.append((a, b, kind))
        # 붙여 볼 짝은 둘 다 홀로는 양식 낱말이 아닐 때만("A REPORT"·"2013 ESTABLISHMENT" 를 깨진 꼴로 세지 않게)
        elif i + 1 < len(toks) and toks[i + 1][0] - b <= 2 and not _vocab_hit(toks[i + 1][2]):
            kind = _vocab_hit(t + toks[i + 1][2])
            if kind:
                hits.append((a, toks[i + 1][1], 2))  # 띄어 쓴 낱말("INS PECn ON"·"SER VICES")은 깨진 꼴
    spans: list[tuple[int, int]] = []
    for j in range(1, len(hits)):
        if hits[j][0] - hits[j - 1][1] <= _VOCAB_CLUSTER and 2 in (hits[j][2], hits[j - 1][2]):
            spans.append((_form_back(en, hits[j - 1][0]), _form_fwd(en, hits[j][1])))
    return spans


# 가림 도장 낱말(R EDACTED·RE DACTION·REDACT ED) — 정보가 없는 가림 표시다.
_REDACT_WORD_RE = re.compile(r"\bR\s?E\s?D\s?A\s?C\s?T\s?(?:E\s?D|I\s?O\s?N)\b")
# 대문자 낱말 3개 이상이 잇따르면 약어가 아니라 양식 칸·강조 문장이다("THIS IS A REPEAT OBSERVATION") — 번역 대상.
_CAPS_RUN_RE = re.compile(r"\b[A-Z]{2,}\b(?:[\s,.*:;/-]+\b[A-Z]{1,}\b){2,}")
ESTAB_HEADER_RE = re.compile(
    r"\b(?:API|Drug|Device|Outsourcing|Pharmaceutical|Biologics?|Sterile|Human\s+Drug|Medical\s+Device)\s+"
    r"(?:Manufacturer|Facility|Packager|Relabeler|Repacker)\b|\bproducer\s+of\b|\bCompounding\s+Pharmacy\b",
    re.IGNORECASE)
# 조항 인용(503B(b)(2)(A)·211.67(b)(4))은 가림 표시가 아니다 — 숫자나 "숫자+대문자" 바로 뒤의 (b)(n) 은 뺀다(11-25 표제 오탐 25건).
REDACT_VARIANT_RE = re.compile(r"(?<!\d)(?<!\d[A-Z])\(b\)\s*\(\d\)|(?<![(\dA-Z])b\)\s*\(\d\)|\(\)\s*\(\d\)|(?<!\d)(?<!\d[A-Z])\(b\s*\(\d\)")
_QUOTED_RE = re.compile(r"\"[^\"]{1,200}\"|“[^”]{1,200}”|‘[^’]{1,200}’|「[^」]{1,200}」")
_LATIN_RUN_RE = re.compile(r"(?:[A-Za-z][A-Za-z'’.\-]*[\s,;:/]+){4,}[A-Za-z][A-Za-z'’.\-]*")
_FUNC_WORD_RE = re.compile(
    r"(?<![A-Za-z])(?:the|of|and|for|to|in|is|was|were|are|not|with|that|by|on|from|this|which|have|has|been)"
    r"(?![A-Za-z])", re.IGNORECASE)
OCR_TOKEN_RE = re.compile(r"[A-Za-z]*(?:[a-z][0-9|!~\\][A-Za-z]|[A-Za-z][0-9|!~\\][a-z])[A-Za-z]*")
_OCR_TOKEN_ALLOW = re.compile(r"^q\d+h$", re.IGNORECASE)  # 투약 간격(q12h)
_NUM_STRICT_RE = re.compile(r"(?<![A-Za-z])\d+(?:[.,/:\-]\d+)*(?![A-Za-z])")
_REDACT_DIGITS_RE = re.compile(r"(?<!\d)(0?[67]?1{0,2}[46][1l]{0,2}[46]?[1l]{0,2})(?![\d.,/:\-]\d)")
_HEADER_LEAD = 90  # 머리글 줄은 업소 유형 앞에 도시·우편번호가 온다
_FORM_BACK = 80     # 양식 칸 표지 앞(서명·날짜)
_FORM_SPAN = 220    # 양식 칸 표지 뒤의 주소·전화·날짜
# 깨진 표지는 낱말 하나로도 걸리므로 앞쪽 창은 **본문 문장에서 멈춘다** — 표지 바로 앞 본문 문장
# ("…8 mg added to 250 mL of 5% Dextrose EMPLOYEE(S) SIGNATURE")의 숫자까지 가리지 않게. 소문자 낱말 셋이 잇따르면
# 본문 글로 보고, 그 뒤부터만 가린다(양식 찌꺼기·실사관 이름·날짜는 소문자 낱말이 잇따르지 않는다).
_PROSE_RE = re.compile(r"(?<![A-Za-z])[a-z]{2,}[,;]?\s+[a-z]{2,}[,;]?\s+[a-z]{2,}(?![A-Za-z])")


_SENT_END_RE = re.compile(r"[.;](?=\s)")
# 실사관 직함 표지 — 이름은 앞에, 서명 날짜만 바로 뒤에 온다. 뒤 창을 짧게 둔다(뒤따르는 안정성 표 숫자 보호).
_INVESTIGATOR_RE = re.compile(r"[I\[]?nve\S{0,4}\s?\S{0,4}\s?[gq]\s?\S?at[oO0~]|nvestig")
_INVESTIGATOR_FWD = 40


# 앞 창 전용 본문 신호 — 소문자 낱말 둘 뒤 아무 낱말("to fill Rx"), 그리고 로트·유효기한·용량("Lot #20190620",
# "exp 11/02/21", "18.75 mg/ml"). 양식 칸(서명·발행일·실사관 이름)에는 나오지 않는다.
_BACK_PROSE_RE = re.compile(r"(?<![A-Za-z])[a-z]{2,}[,;]?\s+[a-z]{2,}[,;]?\s+[A-Za-z]{2,}(?![A-Za-z])")
_BODY_CUE_RE = re.compile(r"\b(?:[Ll]ot|[Ee]xp|[Bb]atch)\b\.?:?\s*#?\s*\S+|\S+\s?(?:mg|mL|ml|mcg|g|kg)(?:/\S+)?(?![A-Za-z])")
_BODY_START_RE = re.compile(r"\b[Ss]pecifically\b")


def _form_back(en: str, start: int) -> int:
    lo = max(0, start - _FORM_BACK)
    last = None
    for last in _BACK_PROSE_RE.finditer(en, lo, start):
        pass
    if last:
        # 본문 문장은 마침표까지 본문이다("…was expired on 2/20/2021. lndu;t.ry") — 문장이 표지까지 이어지면 앞은 안 가린다.
        end = _SENT_END_RE.search(en, last.end(), start)
        if not end:
            return start
        lo = end.end()
    cue = None
    for cue in _BODY_CUE_RE.finditer(en, lo, start):
        pass
    bound = max(lo, cue.end()) if cue else lo
    # 숫자로 끝나는 본문 문장("…to December 2013. EMPLOVEE(S)")은 마침표까지 본문이다.
    sent = None
    for sent in re.finditer(r"\d[.;](?=\s)", en[bound:start]):
        pass
    return bound + sent.end() if sent else bound


def _form_fwd(en: str, end: int, cap: int = _FORM_SPAN) -> int:
    """표지 뒤 창도 본문 문장이 다시 시작하면 거기서 멈춘다(쪽 꼬리말 뒤에 이어지는 다음 관찰 본문)."""
    hi = end + cap
    m = _PROSE_RE.search(en, end, hi)
    s = _BODY_START_RE.search(en, end, hi)
    return min(x.start() for x in (m, s) if x) if (m or s) else hi


# 주소 표지 바로 앞 번지("IS~ 12420 Parklawn"·"!2-120 Parkl.l")는 본문 문장이 표지까지 이어져도 주소다.
_ADDR_MARK_RE = re.compile(r"Parkl|\d{6}\s+India|Produc")
_STREET_NO_RE = re.compile(r"\S*\d\S*\s+$")
_ADDR_CONT_RE = re.compile(r"\b(?:Sy\.?\s*No|Plot|Survey\s+No|Unit)\b")
_PRODUCER_FWD = 30


def _form_ocr_span(en: str, m: re.Match) -> tuple[int, int]:
    cap = _INVESTIGATOR_FWD if _INVESTIGATOR_RE.match(m.group(0)) else _FORM_SPAN
    back = _form_back(en, m.start())
    if _ADDR_MARK_RE.match(m.group(0)):
        no = _STREET_NO_RE.search(en, max(0, m.start() - 20), m.start())
        if no:
            back = min(back, no.start())
        # 표지 없는 주소 값은 값 자체만 — 뒤 창은 "India" 다음에 주소 낱말(Sy No·Plot·Unit)이 이을 때만,
        # "Producer of Sterile…" 은 업종 칸 한 줄(30자)만. 그 뒤는 대개 본문이다("…India The firm's SOP 1035").
        if m.group(0).startswith("Produc"):
            cap = _PRODUCER_FWD
        elif not m.group(0).startswith("Parkl"):
            if not _ADDR_CONT_RE.search(en, m.end(), m.end() + 60):
                return back, m.end()
    return back, _form_fwd(en, m.end(), cap)


def _header_mask(en: str) -> list[tuple[int, int]]:
    spans = [(max(0, m.start() - _HEADER_LEAD), m.end()) for m in ESTAB_HEADER_RE.finditer(en)]
    spans += [(max(0, m.start() - _FORM_BACK), m.end() + _FORM_SPAN) for m in FORM_BLOCK_RE.finditer(en)]
    spans += [_form_ocr_span(en, m) for m in FORM_OCR_RE.finditer(en)]
    spans += _vocab_spans(en)
    spans += [(m.start(), m.end()) for m in _REDACT_WORD_RE.finditer(en)]
    # 가림 표시 (b)(4) 의 4 는 수치가 아니다 — [redacted] 로 바로잡으면 사라진다.
    spans += [(m.start(), m.end()) for m in REDACT_VARIANT_RE.finditer(en)]
    # OCR 이 (b)(4)·(b)(6) 을 숫자로 읽은 꼴(실측 "forf61141"·"r 1141"·"~bf<4>") — 1·4·6·7 로만 된 숫자가
    # 4자리 이상이거나, 글자·기호에 들러붙어 있으면 수치가 아니라 가림 표시다.
    for m in _REDACT_DIGITS_RE.finditer(en):
        d = m.group(1)
        glued = bool(re.match(r"[A-Za-z()<>~|!{}'\[\]]", en[m.start(1) - 1:m.start(1)] or " ")
                     or re.match(r"[A-Za-z()<>~|!{}'\[\]]", en[m.end(1):m.end(1) + 1] or " "))
        if len(d) >= 4 or glued:
            spans.append((m.start(1), m.end(1)))
    # 겹치는 창을 합친다 — 뜻은 같고, 표지가 많은 항목에서 _outside·본문 길이 계산이 빨라진다.
    merged: list[tuple[int, int]] = []
    for a, b in sorted(spans):
        if merged and a <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], b))
        else:
            merged.append((a, b))
    return merged


def _outside(spans: list[tuple[int, int]], pos: int) -> bool:
    return not any(a <= pos < b for a, b in spans)


_MEDWATCH_RE = re.compile(r"www\.fda\.gov/medwatch(?![A-Za-z0-9_/-])", re.I)

def readability(ko: str, kept: Any = None) -> list[str]:
    """국문이 읽히는 글인지 — 영문 찌꺼기 검사(strict 전용). 순수 함수.

    kept: 낱말 속 숫자 때문에 찌꺼기처럼 보이지만 원문 그대로인 실제 이름(Anti-C3d·LZRSE-Col7A1) — 항목의 kept_tokens.
    """
    kept_set = {str(t) for t in kept} if isinstance(kept, list) else set()
    plain = str(ko or "").replace(_REDACTED, " ")
    problems: list[str] = []
    # 라벨에 빠졌다고 지적한 이상사례 보고 주소는 본문이다 — 이 주소만 정확히 지우고 본다.
    m = FORM_BLOCK_RE.search(_MEDWATCH_RE.sub(" ", plain))
    if m:
        problems.append("form_block:" + m.group(0)[:30])
    m = ESTAB_HEADER_RE.search(plain)
    if m:
        problems.append("estab_header:" + m.group(0)[:30])
    m = REDACT_VARIANT_RE.search(plain)
    if m:
        problems.append("redact_variant:" + m.group(0))
    # 따옴표 안(SOP·양식의 공식 제목 원문)은 영어로 둘 수 있다 — 지침 규칙 2.
    for run in _LATIN_RUN_RE.finditer(_QUOTED_RE.sub(" ", plain)):
        if len(_FUNC_WORD_RE.findall(run.group(0))) >= 2:
            problems.append("untranslated:" + run.group(0)[:40])
            break
    toks = [t for t in OCR_TOKEN_RE.findall(plain) if not _OCR_TOKEN_ALLOW.match(t)
            and not any(t in k for k in kept_set)]
    if toks:
        problems.append("ocr_token:" + ",".join(toks[:5]))
    return problems


def _nums(text: str) -> Counter:
    return Counter(m.group(0).rstrip(".,") for m in _NUM_RE.finditer(text or ""))


def _codes(text: str) -> set[str]:
    return {c for c in _CODE_RE.findall(text or "") if c not in _CODE_ALLOW and len(c) >= 2}


OCR_DROPPED_MAX = 10
_LOT_AT_RE = re.compile(r"(?<![\w@])\d{4,}@\d{1,3}(?![\w@])")


def _check_strict(en: str, ko: str, dropped: Any = None, kept: Any = None) -> list[str]:
    problems: list[str] = []
    if not _HANGUL_RE.search(ko):
        problems.append("no_hangul")
    if _HANJA_RE.search(ko):
        problems.append("hanja")
    # ocr_dropped: 번역자가 "OCR 이 깨뜨린 원문 토큰이라 옮기지 않았다"고 밝힌 숫자·코드(실측: 201'1 의 1·LJMS→LIMS·
    # IO→10·POR→PQR). 원문에 실제로 있는 토큰만, 항목당 10개까지 — 배치 파일에 남아 사람이 검토한다.
    drop: set[str] = set()
    if dropped:
        toks = [str(t) for t in dropped] if isinstance(dropped, list) else ["<not-a-list>"]
        bad = [t for t in toks if not t or t not in en]
        if bad or len(toks) > OCR_DROPPED_MAX:
            problems.append("ocr_dropped_invalid:" + ",".join(bad[:5] or [str(len(toks))]))
        drop = {t for t in toks if t and t in en}
    # "[redacted]" 를 적은 만큼 가림 개수 하한을 내린다 — OCR 이 두 번 찍은 구절을 한 번만 옮긴 경우.
    redact_dropped = sum(1 for t in (dropped if isinstance(dropped, list) else []) if str(t) == _REDACTED)
    if kept:
        ktoks = [str(t) for t in kept] if isinstance(kept, list) else ["<not-a-list>"]
        kbad = [t for t in ktoks if not t or t not in en or t not in ko]
        if kbad or len(ktoks) > OCR_DROPPED_MAX:
            problems.append("kept_tokens_invalid:" + ",".join(kbad[:5] or [str(len(ktoks))]))
    mask = _header_mask(en)
    need: Counter = Counter(m.group(0).rstrip(".,") for m in _NUM_STRICT_RE.finditer(en) if _outside(mask, m.start()))
    have = _nums(ko)
    missing = [n for n, c in need.items() if have[n] < c and n not in ko and n not in drop]
    if missing:
        problems.append("numbers_missing:" + ",".join(missing[:5]))
    # 로트 번호(170612@1·07022014@43)는 통째로 옮긴다 — 숫자 검사는 @ 앞뒤를 따로 세므로, 뒷자리를 ocr_dropped 로
    # 빼고 [redacted] 로 바꾼 번역이 통과했다(11-25 표제 실측). 토큰 전체를 ocr_dropped 에 적은 경우만 면제.
    lots = sorted({m.group(0) for m in _LOT_AT_RE.finditer(en) if _outside(mask, m.start())
                   and m.group(0) not in ko and m.group(0) not in drop})
    if lots:
        problems.append("lot_missing:" + ",".join(lots[:5]))
    if ko.count(_REDACTED) < en.count(_REDACTED) - redact_dropped:
        problems.append(f"redacted_count:{en.count(_REDACTED)}->{ko.count(_REDACTED)}")
    # 길이 비율은 양식 칸·머리글을 뺀 본문 기준(머리글이 큰 항목에서 머리글을 덧붙이게 만들지 않게).
    body_len = len(en) - sum(max(0, min(b, len(en)) - a) for a, b in mask)  # mask 는 겹침 없이 합쳐져 있다
    if en.strip() and body_len:
        ratio = len(ko) / body_len
        if ratio < RATIO_MIN or len(ko) / len(en) > RATIO_MAX:
            problems.append(f"length_ratio:{ratio:.2f}")
    caps =[(m.start(), m.end()) for m in _CAPS_RUN_RE.finditer(en)]
    lost = sorted({m.group(0) for m in _CODE_RE.finditer(en)
                   if m.group(0) not in _CODE_ALLOW and len(m.group(0)) >= 2 and _outside(mask, m.start())
                   and (_outside(caps, m.start()) or re.search(r"[\d-]", m.group(0)))
                   and m.group(0) not in ko and m.group(0) not in drop})
    if lost:
        problems.append("codes_missing:" + ",".join(lost[:5]))
    problems.extend(readability(ko, kept))
    return problems


# [사람 PDF 확인 2026-11-25] 영문 detail_text 가 판독 불가 수준(손글씨·깨진 글자층)인 행은 사람이 FDA 원본 PDF 를
# 보고 국문을 쓴다. 그때 국문 숫자·코드는 원본과 맞고 OCR 영문과는 어긋나므로, 확인 기록이 온전한 행만
# **숫자·코드·로트 대조**를 면제한다. 한글·한자·가림 개수·길이·읽기 좋음 검사는 그대로 본다.
# 기록 = {"by": 확인한 사람, "at": "YYYY-MM-DD", "source": "https://www.fda.gov/media/<번호>/download", "pages": "2-3"}
# — 배치 파일(git)에 그대로 남아 누가 언제 어느 쪽을 봤는지가 감사 기록이 된다. 표시가 없는 행은 종전대로 검사.
PDF_VERIFIED_EXEMPT = ("numbers_missing:", "codes_missing:", "lot_missing:")
_PDF_SOURCE_RE = re.compile(r"https://www\.fda\.gov/media/\d+/download")
_ISO_DATE_RE = re.compile(r"20\d\d-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])")


def pdf_verified_problem(rec: Any) -> str:
    """pdf_verified 기록의 형식 오류 사유(없으면 ""). 순수 함수."""
    if not isinstance(rec, dict):
        return "not_a_dict"
    if not str(rec.get("by") or "").strip():
        return "by"
    if not _ISO_DATE_RE.fullmatch(str(rec.get("at") or "")):
        return "at"
    if not _PDF_SOURCE_RE.fullmatch(str(rec.get("source") or "")):
        return "source"
    if not str(rec.get("pages") or "").strip():
        return "pages"
    return ""


def check(en: str, ko: str, *, strict: bool = False, ocr_dropped: Any = None, kept_tokens: Any = None,
          pdf_verified: Any = None) -> list[str]:
    """어긴 규칙 목록(빈 목록 = 통과). 순수 함수. strict=True 는 11-15 읽기 좋음 규칙까지 본다.

    pdf_verified: 사람이 원본 PDF 로 확인한 기록(위 주석) — 온전하면 숫자·코드·로트 대조만 면제, 형식이 틀리면 실격."""
    if strict:
        probs = _check_strict(str(en or ""), str(ko or ""), ocr_dropped, kept_tokens)
        if pdf_verified is None:
            return probs
        why = pdf_verified_problem(pdf_verified)
        if why:
            return probs + ["pdf_verified_invalid:" + why]
        return [p for p in probs if not p.startswith(PDF_VERIFIED_EXEMPT)]
    problems: list[str] = []
    en, ko = str(en or ""), str(ko or "")
    if not _HANGUL_RE.search(ko):
        problems.append("no_hangul")
    if _HANJA_RE.search(ko):
        problems.append("hanja")
    missing = [n for n, c in _nums(en).items() if _nums(ko)[n] < c and n not in ko]
    if missing:
        problems.append("numbers_missing:" + ",".join(missing[:5]))
    if en.count(_REDACTED) != ko.count(_REDACTED):
        problems.append(f"redacted_count:{en.count(_REDACTED)}->{ko.count(_REDACTED)}")
    if en.strip():
        ratio = len(ko) / len(en)
        if not RATIO_MIN <= ratio <= RATIO_MAX:
            problems.append(f"length_ratio:{ratio:.2f}")
    lost = sorted(c for c in _codes(en) if c not in ko)
    if lost:
        problems.append("codes_missing:" + ",".join(lost[:5]))
    return problems


# [2027-01-02] 영문 상세를 원문에서 이어 붙일 때 다음 관찰사항까지 딸려 온 사고. 머리말이 "45. The", "4. adequate" 처럼
# 번호뿐인 경우를 놓쳤다. 번호 목록의 하위 항목도 걸리므로 거부 규칙이 아니라 "사람이 읽을 곳" 목록이다.
_APPENDED_HEAD_RE = re.compile(
    r"(?:(?<=[.\]\)}:;_|\"\u201d] )|(?<=\n))([0-9]{1,2}) ?\. (?=[A-Za-z\u201c\"])"
    r"|(?<!(?i:see) )(?<!(?i:refer to) )(?i:\bobservation) ?#? ?([0-9]{1,2})\b(?![)-])")


def appended_observation_heads(base_en: str, new_en: str) -> list[int]:
    """new_en 에 새로 생긴 번호 머리말의 번호들(base_en 에 이미 있던 것은 뺀다). 순수 함수."""
    def squeeze(text: str) -> str:
        return re.sub(r"[^a-z0-9]", "", text.lower())

    base = squeeze(str(base_en or ""))
    new = str(new_en or "")
    return [int(m.group(1) or m.group(2)) for m in _APPENDED_HEAD_RE.finditer(new)
            if squeeze(new[m.start():m.start() + 45])[:25] not in base]


def check_items(items: list[dict[str, Any]], *, strict: bool = False) -> dict[str, list[str]]:
    """finding_id → 어긴 규칙(통과 항목은 빠짐)."""
    out: dict[str, list[str]] = {}
    for it in items:
        probs = check(it.get("detail_text", ""), it.get("detail_text_ko", ""), strict=strict,
                      ocr_dropped=it.get("ocr_dropped"), kept_tokens=it.get("kept_tokens"),
                      pdf_verified=it.get("pdf_verified"))
        if probs:
            out[str(it.get("finding_id"))] = probs
    return out


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    args = list(argv if argv is not None else sys.argv[1:])
    strict = "--strict" in args
    paths = [Path(a) for a in args if a != "--strict"]
    bad = 0
    for p in paths:
        items = json.loads(p.read_text(encoding="utf-8"))
        res = check_items(items, strict=strict)
        bad += len(res)
        print(f"{p.name}: {len(items)} items, {len(res)} failed")
        for fid, probs in list(res.items())[:50]:
            print(f"  {fid}: {'; '.join(probs)}")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
