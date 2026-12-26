"""뉴스레터 구독 접수 창구(newsletter-subscribe) 전환 가드 (2026-12-08).

문제: 구독 폼이 Brevo 호스팅 공개 가입 주소(sibforms)로 직접 POST 되어 ① 누구나 그 주소로 남의 이메일을
보낼 수 있고 ② 확인 메일 링크를 메일 보안 스캐너가 대신 열어 남의 주소가 확인 완료로 구독됐다.

지키는 것
1. 전환 스위치(GRM_NEWSLETTER_SUBSCRIBE_URL) 가 비어 있으면 폼은 종전 sibforms 그대로(창구 표지 0).
2. 켜면 구독 칸 전부(한·영, 하단 밴드·줄형·팝업)가 창구 주소를 action 으로 달고 data-sub-api 를 갖는다.
   sibforms 주소는 어디에도 남지 않는다. Turnstile 사이트 키는 있을 때만 실린다.
3. 사이트 스크립트는 문법이 맞고, 코드 입력 단계와 링크 확인 없음 원칙이 드러난다.
4. 함수·마이그레이션 계약: RLS·anon 차단·verify_jwt·이메일 비로깅·Turnstile 키 없음 경로·수신거부 보존.
5. 함수 핵심 로직 시험(logic_test.ts: 만료·시도 제한·Turnstile 없음·수신거부·링크 확정·GET 405)이 돈다.
6. [구독 확정 한 번에 2026-12-15] 메일 '구독 확정' 링크 → 확정 화면. 화면을 여는 것(GET·스캐너 미리 열기)만으로는
   창구에 아무것도 보내지 않고, 버튼을 눌러야 confirm_link POST 가 간다. 코드·링크 24시간.
   코드 대기 상태는 브라우저에 기억하되 이메일 원문은 저장하지 않는다(pid·가린 주소·언어·만료).
"""
from __future__ import annotations

import json
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

REPO = pathlib.Path(__file__).resolve().parent.parent
WEB = REPO / "web"
sys.path.insert(0, str(WEB))
sys.path.insert(0, str(WEB / "tests"))
sys.path.insert(0, str(REPO))
import render  # noqa: E402
import site_tmp  # noqa: E402,F401  (임시 폴더를 프로세스 끝에 지운다)

FN_DIR = REPO / "supabase" / "functions" / "newsletter-subscribe"
KO_FORM = "https://ko.example.com/subscribe"
EN_FORM = "https://en.example.com/subscribe"
API = "https://proj.supabase.co/functions/v1/newsletter-subscribe"
SITEKEY = "1x00000000000000000000AA"  # Cloudflare 공식 테스트 사이트 키(항상 통과). 실키는 환경변수로만 — 코드에 박지 않는다.
FORM_RE = re.compile(r"<form [^>]*(?:grm-inl-form|sub-form|grm-cta-form)[^>]*>")


def _build(tmp: pathlib.Path, *, api: str, key: str) -> pathlib.Path:
    from test_render import _minimal_brief, _DOC_PAGES_IN_TESTS
    data, out = tmp / "data", tmp / "out"
    data.mkdir(parents=True)
    br = _minimal_brief("2026-06-15")
    (data / "brief_web_2026-06-15.json").write_text(json.dumps(br, ensure_ascii=False), encoding="utf-8")
    names = ("NEWSLETTER_FORM_ACTION", "NEWSLETTER_FORM_ACTION_EN", "NEWSLETTER_SUBSCRIBE_URL", "TURNSTILE_SITE_KEY")
    saved = {n: getattr(render, n) for n in names}
    try:
        render.NEWSLETTER_FORM_ACTION = KO_FORM
        render.NEWSLETTER_FORM_ACTION_EN = EN_FORM
        render.NEWSLETTER_SUBSCRIBE_URL = api
        render.TURNSTILE_SITE_KEY = key
        render.render_site(data, out, render_doc_pages=_DOC_PAGES_IN_TESTS)
    finally:
        for n, v in saved.items():
            setattr(render, n, v)
    return out


def _pages(out: pathlib.Path):
    for p in sorted(out.rglob("index.html")):
        html = p.read_text(encoding="utf-8")
        if 'id="grm-cta"' in html:
            yield p.relative_to(out).as_posix(), html


class SwitchOffKeepsSibforms(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = pathlib.Path(tempfile.mkdtemp(prefix="grmweb_subgate_off_"))
        cls.addClassCleanup(shutil.rmtree, tmp, ignore_errors=True)
        cls.out = _build(tmp, api="", key=SITEKEY)

    def test_no_gate_markers_and_old_actions(self):
        seen = 0
        for rel, html in _pages(self.out):
            seen += 1
            self.assertNotIn('data-sub-api="1"', html, rel)
            self.assertNotIn("form[data-sub-api]", html, rel)
            self.assertNotIn("grm-sub-msg", html, rel)
            self.assertNotIn("challenges.cloudflare.com", html, rel)
            want = EN_FORM if rel.startswith("en/") else KO_FORM
            for m in FORM_RE.findall(html):
                self.assertIn(f'action="{want}"', m, rel)
        self.assertGreater(seen, 10)


class SwitchOnUsesGate(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = pathlib.Path(tempfile.mkdtemp(prefix="grmweb_subgate_on_"))
        cls.addClassCleanup(shutil.rmtree, tmp, ignore_errors=True)
        cls.out = _build(tmp, api=API, key=SITEKEY)
        tmp2 = pathlib.Path(tempfile.mkdtemp(prefix="grmweb_subgate_nokey_"))
        cls.addClassCleanup(shutil.rmtree, tmp2, ignore_errors=True)
        cls.out_nokey = _build(tmp2, api=API, key="")

    def test_every_form_posts_to_the_gate_in_both_languages(self):
        seen = {"ko": 0, "en": 0}
        for rel, html in _pages(self.out):
            lang = "en" if rel.startswith("en/") else "ko"
            forms = FORM_RE.findall(html)
            self.assertTrue(forms, rel)
            for m in forms:
                seen[lang] += 1
                self.assertIn(f'action="{API}"', m, rel)
                self.assertIn('data-sub-api="1"', m, rel)
            self.assertNotIn(KO_FORM, html, rel)
            self.assertNotIn(EN_FORM, html, rel)
        self.assertGreater(seen["ko"], 10)
        self.assertGreater(seen["en"], 10)

    def test_language_picker_offers_both_and_points_to_gate(self):
        html = (self.out / "index.html").read_text(encoding="utf-8")
        radios = re.findall(r'<input type="radio" name="grm_sub_lang"[^>]*>', html)
        self.assertGreaterEqual(len(radios), 2)
        for r in radios:
            self.assertIn(f'data-action="{API}"', r)

    def assert_confirm_only_from_button_or_own_browser(self, page):
        self.assertEqual(page.count("action:'confirm_link'"), 1)
        start = page.index("function sendConfirm(){")
        body_end = page.index("\n  }\n", start)
        self.assertIn("action:'confirm_link'", page[start:body_end], "링크 확정 요청이 sendConfirm 밖에 있다")
        calls = [m.start() for m in re.finditer(r"\bsendConfirm\b", page) if m.start() != start + len("function ")]
        sites = sorted(page[page.rfind("\n", 0, i) + 1:page.find("\n", i)].strip() for i in calls)
        self.assertEqual(sites, ["btn.addEventListener('click',sendConfirm);", "if(mine())sendConfirm();"],
                         "확정 요청을 버튼·같은 브라우저 기억 확인 말고 다른 곳에서 부른다")
        mine = page[page.index("function mine(){"):page.index("function clearPend")]
        self.assertIn("getItem('grm-sub-pending')", mine)
        self.assertIn("p.pid&&p.x>Date.now()", mine, "기억이 없거나 만료돼도 자동 확정한다")

    def test_script_has_code_step_and_no_link_confirmation(self):
        html = (self.out / "index.html").read_text(encoding="utf-8")
        self.assertIn("one-time-code", html)
        self.assertIn("action:'confirm'", html)
        self.assertIn("action:'request'", html)
        # 성공 표시(grm-sub-ok)는 코드 확정(finish) 안에서만 세운다 — 제출 시점에 세우지 않는다.
        script = self._gate_script(html)
        fin = script[script.index("function finish"):script.index("function confirmCode")]
        self.assertIn("setItem('grm-sub-ok'", fin)
        self.assertEqual(script.count("setItem('grm-sub-ok'"), 1)
        self.assertNotIn("no-cors", script)
        self.assertNotIn("sibforms", html)
        # 옛 sibforms 안내("확인 메일의 버튼을 누르면 구독 완료" = 링크를 여는 것만으로 확정)는 창구 빌드의 **구독 칸**에 남지 않는다.
        # (스크립트 안의 옛 핸들러 문구는 이 빌드에서 돌지 않는 죽은 갈래라 화면 문구만 본다.)
        # [구독 확정 한 번에 2026-12-15] 메일 버튼은 이제 있다 — 다만 확정 화면의 버튼 POST 로만 확정된다.
        #   그래서 "메일의 버튼"이라는 말 자체가 아니라 ①구독 칸에 옛 sibforms 문구가 없고 ②링크 확정 요청은
        #   확정 화면의 click 처리기 안에서만 나가며(구독 칸 스크립트는 보내지 않는다) ③함수가 POST 만 받는 것을 지킨다.
        #   (개인정보 처리방침처럼 구독 칸 밖의 설명 문장은 대상이 아니다 — 12-15 처방침에 'confirmation email' 이 들어갔다.)
        old_phrases = ("확인 메일의 버튼을 누르면", "메일의 구독 확인 버튼을 누르면",
                       "Click the button in the confirmation email", "Click the button in the email to confirm")
        regions_seen = 0
        for rel, h in _pages(self.out):
            visible = re.sub(r"<script>.*?</script>", "", h, flags=re.S)
            for start, end in (('<section class="subscribe"', "</section>"), ('<aside class="grm-inl', "</aside>"),
                               ('<aside class="grm-cta"', "</aside>")):
                i = visible.find(start)
                if i < 0:
                    continue
                regions_seen += 1
                region = visible[i:visible.index(end, i)]
                for ph in old_phrases:
                    self.assertNotIn(ph, region, f"{rel}: 구독 칸에 옛 링크 확인 안내")
        self.assertGreater(regions_seen, 20)
        self.assertNotIn("confirm_link", script, "구독 칸 스크립트가 링크 확정을 보낸다")
        page = (self.out / "subscribe" / "confirm" / "index.html").read_text(encoding="utf-8")
        # [링크 한 번 2026-12-17] 약속은 그대로 "링크를 여는 것만으로는 확정 요청이 나가지 않는다"이다.
        #   같은 브라우저 자동 확정이 생겨 요청이 click 처리기 '안'에만 있지는 않다 — 대신 요청을 한 함수(sendConfirm)에
        #   가두고, 그 함수를 부르는 곳이 ①버튼 click ②살아 있는 코드 대기 기억 확인(mine) 분기 둘뿐임을 지킨다.
        self.assert_confirm_only_from_button_or_own_browser(page)
        self.assertEqual(page.count("fetch("), 1)
        fn = page.index("function sendConfirm(){")
        self.assertTrue(fn < page.index("fetch(") < page.index("\n  }\n", fn), "확정 화면이 확정 함수 밖에서 요청을 보낸다")
        logic = (FN_DIR / "logic.ts").read_text(encoding="utf-8")
        self.assertIn('if (method !== "POST") return err(405, "method_not_allowed");', logic)

    @staticmethod
    def _gate_script(html: str) -> str:
        for m in re.finditer(r"<script>(.*?)</script>", html, re.S):
            if "form[data-sub-api]" in m.group(1):
                return m.group(1)
        raise AssertionError("창구 스크립트가 없다")

    def test_gate_script_is_valid_javascript(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node 없음")
        for rel in ("index.html", "en/index.html"):
            js = self._gate_script((self.out / rel).read_text(encoding="utf-8"))
            f = pathlib.Path(tempfile.mkdtemp(prefix="grm_gate_js_")) / "gate.js"
            self.addCleanup(shutil.rmtree, f.parent, ignore_errors=True)
            f.write_text(js, encoding="utf-8")
            r = subprocess.run([node, "--check", str(f)], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, f"{rel}: {r.stderr}")

    def test_turnstile_site_key_only_when_set(self):
        html = (self.out / "index.html").read_text(encoding="utf-8")
        self.assertIn(f"SITEKEY='{SITEKEY}'", html)
        html2 = (self.out_nokey / "index.html").read_text(encoding="utf-8")
        self.assertIn("SITEKEY=''", html2)
        # 키가 없어도 폼·코드 단계는 그대로 나간다.
        self.assertIn('data-sub-api="1"', html2)

    def test_invalid_site_key_is_dropped(self):
        self.assertTrue(re.fullmatch(r"[0-9A-Za-z_-]{0,80}", render.TURNSTILE_SITE_KEY))
        self.assertEqual(render._safe_url("javascript:alert(1)"), "")

    def test_old_submit_handlers_step_aside(self):
        base = (WEB / "templates" / "base.html").read_text(encoding="utf-8")
        self.assertEqual(base.count("hasAttribute('data-sub-api')"), 3)


class PendingAndConfirmPage(unittest.TestCase):
    """[구독 확정 한 번에 2026-12-15] 코드 대기 기억 + 메일 링크 확정 화면."""

    @classmethod
    def setUpClass(cls):
        tmp = pathlib.Path(tempfile.mkdtemp(prefix="grmweb_subconfirm_on_"))
        cls.addClassCleanup(shutil.rmtree, tmp, ignore_errors=True)
        cls.out = _build(tmp, api=API, key="")
        tmp2 = pathlib.Path(tempfile.mkdtemp(prefix="grmweb_subconfirm_off_"))
        cls.addClassCleanup(shutil.rmtree, tmp2, ignore_errors=True)
        cls.out_off = _build(tmp2, api="", key="")
        cls.page = cls.out / "subscribe" / "confirm" / "index.html"
        cls.page_en = cls.out / "en" / "subscribe" / "confirm" / "index.html"

    def _script(self, en: bool = False) -> str:
        html = (self.page_en if en else self.page).read_text(encoding="utf-8")
        m = re.search(r"<script>\s*\(function\(\)\{\s*var box=document.getElementById\('grm-confirm'\).*?</script>", html, re.S)
        self.assertTrue(m, "확정 화면 스크립트가 없다")
        return m.group(0)[len("<script>"):-len("</script>")]

    def test_page_only_with_gate_and_not_indexed(self):
        self.assertTrue(self.page.is_file())
        self.assertFalse((self.out_off / "subscribe" / "confirm" / "index.html").exists())
        html = self.page.read_text(encoding="utf-8")
        self.assertIn('<meta name="robots" content="noindex, nofollow">', html)
        self.assertIn(f'data-api="{API}"', html)
        self.assertNotIn('rel="canonical"', html)
        self.assertNotIn('id="grm-cta"', html)  # 구독 권유 칸·팝업 없음
        en = self.page_en.read_text(encoding="utf-8")
        self.assertFalse((self.out_off / "en" / "subscribe" / "confirm" / "index.html").exists())
        self.assertIn('<meta name="robots" content="noindex, nofollow">', en)
        self.assertNotIn('rel="canonical"', en)
        self.assertNotIn('id="grm-cta"', en)
        for path in ("/subscribe/*", "/en/subscribe/*"):
            self.assertIn(f"\n{path}\n  X-Robots-Tag: noindex", render.build_headers_txt())
        for rel in ("sitemap.xml", "sitemap-full.xml"):
            f = self.out / rel
            if f.is_file():
                self.assertNotIn("subscribe/confirm", f.read_text(encoding="utf-8"), rel)

    def _run_page(self, search: str, click: bool, pend: str = "junk", reply: str = '{"ok":true,"status":"subscribed"}',
                  en: bool = False) -> dict:
        node = shutil.which("node")
        if not node:
            self.skipTest("node 없음")
        harness = r'''
const calls = [], store = {}, listeners = {};
function el(id){ return { id, hidden:false, disabled:false, textContent:"", attrs:{}, getAttribute(k){return this.attrs[k]??null;},
  setAttribute(k,v){this.attrs[k]=v;}, addEventListener(t,f){ listeners[id+":"+t]=f; }, querySelectorAll(){ return []; } }; }
const els = { "grm-confirm": el("grm-confirm"), "grm-confirm-btn": el("grm-confirm-btn"), "grm-confirm-msg": el("grm-confirm-msg"),
  "grm-confirm-again": Object.assign(el("grm-confirm-again"), { hidden: true }),
  "grm-confirm-contact": Object.assign(el("grm-confirm-contact"), { hidden: true }),
  "grm-confirm-get": Object.assign(el("grm-confirm-get"), { hidden: true }) };
els["grm-confirm"].attrs["data-api"] = "https://api.test/fn";
globalThis.document = { getElementById: (id) => els[id] || null, documentElement: {} };
globalThis.location = { search: process.argv[2], pathname: "/subscribe/confirm/" };
globalThis.history = { replaceState: (_a,_b,u) => { calls.push(["replace", u]); } };
globalThis.localStorage = { setItem:(k,v)=>{store[k]=v;}, removeItem:(k)=>{delete store[k];}, getItem:(k)=>store[k]??null };
globalThis.sessionStorage = { setItem(){}, removeItem(){}, getItem(){ return null; } };
const pendMode = process.argv[5] || "junk";
store["grm-sub-pending"] = pendMode === "live" ? JSON.stringify({ pid: "p1", m: "a***@x.test", l: "ko", x: Date.now() + 3600e3 })
  : pendMode === "old" ? JSON.stringify({ pid: "p1", m: "a***@x.test", l: "ko", x: Date.now() - 1000 }) : "x";
globalThis.fetch = (url, init) => { calls.push(["fetch", url, init.method, init.body]);
  return Promise.resolve({ json: () => Promise.resolve(JSON.parse(process.argv[6])) }); };
require(process.argv[3]);
(async () => {
  await new Promise(r => setTimeout(r, 20));
  if (process.argv[4] === "1" && listeners["grm-confirm-btn:click"]) { listeners["grm-confirm-btn:click"](); await new Promise(r => setTimeout(r, 20)); }
  console.log(JSON.stringify({ calls, store, btn: { disabled: els["grm-confirm-btn"].disabled }, clickable: !!listeners["grm-confirm-btn:click"], contact: !els["grm-confirm-contact"].hidden, get: !els["grm-confirm-get"].hidden,
    again: !els["grm-confirm-again"].hidden, btnHidden: els["grm-confirm-btn"].hidden, msg: els["grm-confirm-msg"].textContent }));
})();
'''
        d = pathlib.Path(tempfile.mkdtemp(prefix="grm_confirm_js_"))
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        (d / "page.js").write_text(self._script(en), encoding="utf-8")
        (d / "h.js").write_text(harness, encoding="utf-8")
        r = subprocess.run([node, str(d / "h.js"), search, str(d / "page.js"), "1" if click else "0", pend, reply],
                           capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout.strip().splitlines()[-1])

    TOKEN = "A" * 21 + "b_-" + "9" * 19  # 43자 base64url

    def test_opening_the_link_sends_nothing(self):
        """GET(스캐너 미리 열기 포함) = 화면을 여는 것 → 창구로 나가는 요청 0, 구독 표시 0."""
        out = self._run_page(f"?t={self.TOKEN}", click=False)
        self.assertEqual([c for c in out["calls"] if c[0] == "fetch"], [])
        self.assertNotIn("grm-sub-ok", out["store"])
        self.assertTrue(out["clickable"])
        # 토큰은 주소창에서 지운다
        self.assertEqual(out["calls"][0], ["replace", "/subscribe/confirm/"])

    def test_button_click_confirms_once_with_post(self):
        out = self._run_page(f"?t={self.TOKEN}&l=en", click=True, en=True)
        fetches = [c for c in out["calls"] if c[0] == "fetch"]
        self.assertEqual(len(fetches), 1)
        self.assertEqual(fetches[0][1:3], ["https://api.test/fn", "POST"])
        self.assertEqual(json.loads(fetches[0][3]), {"action": "confirm_link", "token": self.TOKEN})
        self.assertEqual(out["store"].get("grm-sub-ok"), "1")
        self.assertNotIn("grm-sub-pending", out["store"])
        self.assertEqual(out["calls"][0], ["replace", "/subscribe/confirm/"])

    def test_download_buttons_appear_only_after_confirmation(self):
        """[2026-12-22] 회신 질문지·용어집 받기 버튼 — 확정 전에는 숨어 있고, 확정되면 보인다. 영문 메일(l=en)에는 없다."""
        html = self.page.read_text(encoding="utf-8")
        block = html[html.index('id="grm-confirm-get"'):]
        block = block[:block.index("</div>")]
        self.assertTrue(block.startswith('id="grm-confirm-get" hidden>'))
        for path in (render.REPLY_CHECKLIST_PDF_PATH, render.GLOSSARY_PDF_PATH):
            self.assertIn(f'href="../../{path}" download', block)
        self.assertIn(".gc-get[hidden]{display:none}", html)
        self.assertFalse(self._run_page(f"?t={self.TOKEN}", click=False)["get"])
        self.assertTrue(self._run_page(f"?t={self.TOKEN}", click=True)["get"])
        self.assertNotIn('id="grm-confirm-get"', self.page_en.read_text(encoding="utf-8"))

    def test_code_confirmation_links_to_the_downloads_in_korean_only(self):
        """코드 입력으로 확인을 마친 칸(줄형·밴드·팝업)도 받는 곳(/welcome/)으로 이어진다. 영문 화면에는 없다."""
        label = "483 회신 점검 질문지 받기"
        home = (self.out / "index.html").read_text(encoding="utf-8")
        done = home[home.index('<p class="grm-inl-done"'):]
        self.assertIn(f'<a href="welcome/index.html">{label}</a>', done[:done.index("</p>")])
        self.assertIn(f"getT:'{label}',getH:'welcome/index.html'", home)
        archive = (self.out / "archive" / "index.html").read_text(encoding="utf-8")
        band = archive[archive.index('id="grm-sub-done"'):]
        self.assertIn(f'<a href="../welcome/index.html">{label}</a>', band[:band.index("</section>")])
        glossary = (self.out / "glossary" / "index.html").read_text(encoding="utf-8")
        self.assertIn("getT:'GMP 용어집 PDF 받기'", glossary)   # 용어사전은 용어집을 앞세운다
        self.assertNotIn(label, glossary)
        for rel, html in _pages(self.out):
            if rel.startswith("en/"):
                self.assertNotIn("welcome/index.html\">", html, rel)
                self.assertIn("getT:''", html, rel)

    def test_expired_link_offers_a_place_to_sign_up_again(self):
        """[2026-12-25] 만료된 링크로 온 사람에게는 다시 신청할 곳을 준다 — 그 전에는 숨어 있고 구독 표시도 없다."""
        html = self.page.read_text(encoding="utf-8")
        self.assertIn('id="grm-confirm-again" hidden><a class="gc-btn" href="../../index.html#subscribe"', html)
        self.assertIn('id="grm-confirm-again" hidden><a class="gc-btn" href="../../index.html#subscribe"',
                      self.page_en.read_text(encoding="utf-8"))
        for rel in ("index.html", "en/index.html"):
            self.assertIn('id="subscribe"', (self.out / rel).read_text(encoding="utf-8"), rel)
        out = self._run_page(f"?t={self.TOKEN}", click=True, reply='{"error":"expired"}')
        self.assertEqual((out["again"], out["btnHidden"]), (True, True))
        self.assertNotIn("grm-sub-ok", out["store"])
        self.assertFalse(self._run_page(f"?t={self.TOKEN}", click=True)["again"])

    def test_unsubscribed_address_gets_the_contact_link(self):
        """[2026-12-26] '문의해 주세요'로 끝나는 답에는 문의 링크가 함께 보인다 — 다른 답에서는 숨어 있다."""
        for page in (self.page, self.page_en):
            self.assertRegex(page.read_text(encoding="utf-8"), r'<a id="grm-confirm-contact" href="mailto:[^"]+" hidden>')
        for en in (False, True):
            out = self._run_page(f"?t={self.TOKEN}", click=True, en=en, reply='{"ok":true,"status":"blocked_unsubscribed"}')
            self.assertTrue(out["contact"])
            self.assertFalse(self._run_page(f"?t={self.TOKEN}", click=True, en=en)["contact"])

    def test_used_link_is_not_called_expired(self):
        out = self._run_page(f"?t={self.TOKEN}&l=en", click=True, en=True, reply='{"ok":true,"status":"already"}')
        self.assertIn("already used", out["msg"])
        self.assertEqual((out["again"], out["get"]), (False, False))
        self.assertNotIn("grm-sub-ok", out["store"])  # 수신거부한 주소일 수도 있어 구독 표시는 세우지 않는다
        self.assertNotIn("grm-sub-pending", out["store"])

    def test_finished_states_drop_the_press_the_button_line(self):
        """[2026-12-25] 버튼이 사라지는 네 답(확정·이미 씀·만료·수신거부)에서는 '버튼을 누르면' 안내도 걷는다 — 국·영 두 화면."""
        for page in (self.page, self.page_en):
            html = page.read_text(encoding="utf-8")
            for mark in ("j.status==='subscribed'", "j.status==='already'", "j.status==='blocked_unsubscribed'",
                         "j.error==='expired'"):
                seg = html[html.index(mark):]
                self.assertIn("lede();", seg[:seg.index("return;")], mark)

    def test_english_mail_moves_to_the_english_page(self):
        """영문 메일 링크(l=en)는 국문 화면이 아무것도 보내지 않고 영문 화면으로 넘긴다 — 토큰은 주소에 실려 간다."""
        head = self.page.read_text(encoding="utf-8").split("</head>")[0]
        self.assertIn("location.replace('../../en/subscribe/confirm/'+location.search)", head)
        for pend in ("junk", "live"):
            out = self._run_page(f"?t={self.TOKEN}&l=en", click=True, pend=pend)
            self.assertEqual((out["calls"], out["clickable"]), ([], False), pend)
        en = self.page_en.read_text(encoding="utf-8")
        self.assertIn('<html lang="en"', en)
        self.assertNotIn("location.replace(", en)
        body = en[en.index('id="grm-confirm"'):en.index("</main>")]
        self.assertIsNone(re.search(r"[가-힣]", re.sub(r"<!--.*?-->", "", body, flags=re.S)))
        self.assertEqual(len([c for c in self._run_page(f"?t={self.TOKEN}", click=False, pend="live", en=True)["calls"]
                              if c[0] == "fetch"]), 1)

    def test_link_alone_confirms_for_the_person_who_signed_up_here(self):
        """[링크 한 번 2026-12-17] 이 브라우저에 24시간 안의 코드 대기 기억이 있으면(=여기서 직접 신청한 사람)
        버튼 없이 링크를 여는 것만으로 확정 POST 가 한 번 나간다."""
        out = self._run_page(f"?t={self.TOKEN}", click=False, pend="live")
        fetches = [c for c in out["calls"] if c[0] == "fetch"]
        self.assertEqual(len(fetches), 1)
        self.assertEqual(json.loads(fetches[0][3]), {"action": "confirm_link", "token": self.TOKEN})
        self.assertEqual(out["store"].get("grm-sub-ok"), "1")
        self.assertNotIn("grm-sub-pending", out["store"])

    def test_scanner_or_other_browser_still_needs_the_button(self):
        """대기 기억이 없거나(스캐너·다른 기기) 만료됐으면 화면을 여는 것만으로는 아무것도 보내지 않는다."""
        for pend in ("junk", "old"):
            out = self._run_page(f"?t={self.TOKEN}", click=False, pend=pend)
            self.assertEqual([c for c in out["calls"] if c[0] == "fetch"], [], pend)
            self.assertNotIn("grm-sub-ok", out["store"], pend)

    def test_bad_token_never_posts(self):
        out = self._run_page("?t=short", click=True)
        self.assertEqual([c for c in out["calls"] if c[0] == "fetch"], [])
        self.assertTrue(out["btn"]["disabled"])

    def test_pending_memory_has_no_raw_email(self):
        html = (self.out / "index.html").read_text(encoding="utf-8")
        script = SwitchOnUsesGate._gate_script(html)
        m = re.search(r"function pendSet\(u\)\{(.*?)\n", script)
        self.assertTrue(m)
        body = m.group(1)
        self.assertIn("pid:u.pid", body)
        self.assertIn("m:mask(u.addr)", body)
        self.assertNotRegex(body, r"[:,{]\s*u\.addr\b")  # 원문 주소는 넣지 않는다
        self.assertIn("TTL=24*3600*1000", script)
        # 다른 화면·재방문: 대기 상태가 있으면 칸을 코드 입력으로 연다(포커스는 옮기지 않는다)
        self.assertIn("var pend=pendGet();", script)
        self.assertIn("toCode(forms[k],fu,true)", script)
        # 코드 확인은 pid 로도 간다 · 신청에 칸 이름(slot)을 싣는다
        self.assertIn("body.pid=u.pid", script)
        self.assertIn("slot:slotOf(f)", script)

    def _pend_fns(self) -> str:
        script = SwitchOnUsesGate._gate_script((self.out / "index.html").read_text(encoding="utf-8"))
        parts = []
        for name in ("mask", "stores", "subOk", "pendGet", "pendSet", "pendClear", "sp"):
            # 한 줄짜리 먼저 — 여러 줄 갈래(.*?)가 한 줄 함수를 다음 블록 끝까지 삼키지 않게.
            m = re.search(r"\n  function " + name + r"\([^\n]*\}\n|\n  function " + name + r"\(.*?\n  \}\n", script, re.S)
            self.assertTrue(m, name)
            parts.append(m.group(0))
        return "var PK='grm-sub-pending',TTL=24*3600*1000;\n" + "".join(parts)

    def test_pending_survives_without_localstorage(self):
        """[메일 앱 갔다 오기 2026-12-17] localStorage 가 막힌 브라우저에서도 같은 탭 기억(sessionStorage)으로
        코드 대기가 돌아온다 · 신청 화면 주소를 함께 기억한다 · 이메일 원문은 어디에도 없다."""
        node = shutil.which("node")
        if not node:
            self.skipTest("node 없음")
        js = self._pend_fns() + r'''
const ss = {};
globalThis.location = { pathname: "/glossary/index.html" };
Object.defineProperty(globalThis, "localStorage", { get(){ throw new Error("blocked"); } });
globalThis.sessionStorage = { getItem:(k)=>ss[k]??null, setItem:(k,v)=>{ss[k]=v;}, removeItem:(k)=>{delete ss[k];} };
pendSet({ pid: "p9", addr: "alice@corp.example", lang: "ko" });
const got = pendGet();
const raw = ss["grm-sub-pending"] || "";
pendClear();
console.log(JSON.stringify({ got, raw, after: pendGet() }));
'''
        r = subprocess.run([node, "-e", js], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(r.returncode, 0, r.stderr)
        out = json.loads(r.stdout.strip().splitlines()[-1])
        self.assertEqual(out["got"]["pid"], "p9")
        self.assertEqual(out["got"]["p"], "/glossary/")
        self.assertNotIn("alice@", out["raw"])
        self.assertIsNone(out["after"])

    def test_returning_from_mail_app_brings_the_code_box_back(self):
        """같은 화면으로 돌아오면 코드 칸을 화면 가운데로 · 캐시 복귀(pageshow)·다른 탭 확정(storage)도 맞춘다."""
        script = SwitchOnUsesGate._gate_script((self.out / "index.html").read_text(encoding="utf-8"))
        self.assertIn("pend.p===sp(location.pathname)", script)
        self.assertIn("shown.scrollIntoView({block:'center'})", script)  # 복원한 코드 칸 자체를 가운데로
        self.assertRegex(script, r"addEventListener\('pageshow',function\(e\)\{if\(!e\.persisted\)return;settleAll\(\);restore\(\);\}\)")
        self.assertRegex(script, r"addEventListener\('storage',function\(e\)\{[^}]*settleAll\(\)")
        self.assertIn("restore();", script)

    def _bounce(self, reply: str, change_pid: bool = False) -> dict:
        """화면 스크립트의 반송 확인(askBounce·watchBounce)만 떼어 가짜 창구·가짜 시계로 돌린다."""
        node = shutil.which("node")
        if not node:
            self.skipTest("node 없음")
        script = SwitchOnUsesGate._gate_script((self.out / "index.html").read_text(encoding="utf-8"))
        block = script[script.index("  function askBounce"):script.index("  function send(f,u){")]
        js = """
const asks=[],delays=[],log=[];const T={bounced:"BOUNCED"};
globalThis.setTimeout=(f,ms)=>{delays.push(ms);timers.push(f);};const timers=[];
function post(p){asks.push(p);return Promise.resolve(REPLY);}
function toEmail(f,u,quiet){u.stage="email";u.pid="";log.push(["email",quiet===true]);}
function say(u,t){log.push(["say",t]);}
function others(){}
BLOCK
(async()=>{const u={stage:"code",pid:"p1",busy:false};watchBounce({},u);if(CHANGE)u.pid="p2";
for(const f of timers){f();for(let i=0;i<5;i++)await null;}
console.log(JSON.stringify({asks,delays,log,stage:u.stage}));})();
""".replace("BLOCK", block).replace("REPLY", reply).replace("CHANGE", "true" if change_pid else "false")
        r = subprocess.run([node, "-e", js], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout.strip().splitlines()[-1])

    def test_bounced_address_returns_to_email_box(self):
        """[반송 안내 2026-12-22] 메일이 되돌아오면 이메일 칸으로 돌려보내고 까닭을 알린다. 요청에는 번호만 싣는다."""
        out = self._bounce("{ok:true,bounced:true}")
        self.assertEqual(out["asks"], [{"action": "status", "pid": "p1"}])  # 알린 뒤에는 더 묻지 않는다
        self.assertEqual(out["log"], [["email", True], ["say", "BOUNCED"]])
        self.assertEqual(out["delays"], [10000, 30000, 90000])

    def test_no_bounce_or_old_function_changes_nothing(self):
        for reply in ("{ok:true,bounced:false}", '{error:"bad_request"}', "{}"):
            out = self._bounce(reply)
            self.assertEqual((out["log"], out["stage"], len(out["asks"])), ([], "code", 3), reply)

    def test_bounce_check_stops_when_request_changed(self):
        out = self._bounce("{ok:true,bounced:true}", change_pid=True)
        self.assertEqual((out["asks"], out["log"]), ([], []))

    def test_bounce_wiring_and_spam_hint_on_return(self):
        script = SwitchOnUsesGate._gate_script((self.out / "index.html").read_text(encoding="utf-8"))
        self.assertIn("say(u,T.sent,codeActs(f,u));watchBounce(f,u);", script)
        self.assertIn("if(pend.x-TTL>Date.now()-BW)askBounce(forms[k],fu);", script)
        self.assertIn("var BW=15*60*1000;", script)
        self.assertIn("BOUNCE_WINDOW_MS = 15 * 60 * 1000", (FN_DIR / "logic.ts").read_text(encoding="utf-8"))
        for rel, hint in (("index.html", "스팸함"), ("en/index.html", "spam folder")):
            s = SwitchOnUsesGate._gate_script((self.out / rel).read_text(encoding="utf-8"))
            pend = re.search(r"\n    pending:'(.*?)',\n", s).group(1)
            self.assertIn(hint, pend, rel)
            sent = re.search(r"\n    sent:'(.*?)',\n", s).group(1)
            self.assertIn({"스팸함": "이 화면은 닫아도 됩니다", "spam folder": "you can close this page"}[hint], sent, rel)

    def test_code_can_be_sent_after_coming_back(self):
        """[2026-12-26] 돌아온 칸은 이메일이 비어 있다 — 숨긴 필수 칸이 제출을 말없이 막지 않게 검사에서 뺀다.
        이메일 칸으로 돌아가면 다시 필수로 살아난다."""
        script = SwitchOnUsesGate._gate_script((self.out / "index.html").read_text(encoding="utf-8"))
        code = script[script.index("function toCode("):script.index("function toEmail(")]
        email = script[script.index("function emailBox("):script.index("function codeActs(")]
        self.assertIn("u.email.style.display='none';u.email.disabled=true;", code)
        self.assertIn("u.email.style.display='';u.email.disabled=false;", email)

    # 구독 칸 하나짜리 가짜 화면. click() 은 브라우저 규칙을 따른다 — disabled 가 아닌 필수 칸이 비었거나 형식이 틀리면
    # submit 이벤트가 아예 나가지 않는다(숨긴 칸이라도 같다).
    _RETURN_JS = r"""
const fs=require('fs');const sent=[],noop=()=>{};
const cl=()=>({add:noop,remove:noop,contains:()=>false});
function el(tag){const L={};return {tag,style:{},value:'',textContent:'',hidden:false,disabled:false,required:false,classList:cl(),
  setAttribute:noop,getAttribute:()=>null,appendChild:noop,focus:noop,scrollIntoView:noop,offsetParent:{},
  addEventListener(t,f){(L[t]=L[t]||[]).push(f);},fire(t,e){(L[t]||[]).forEach(f=>f(e));},
  checkValidity(){return this.disabled||(!(this.required&&!this.value)&&!(this.pattern&&this.value&&!new RegExp('^(?:'+this.pattern+')$').test(this.value)));}};}
const email=Object.assign(el('input'),{required:true}),btn=el('button'),fields=[email];
email.parentNode={insertBefore(n){fields.push(n);}};
const form=Object.assign(el('form'),{id:'grm-sub-form',closest:()=>null,
  querySelector:q=>q==='input[type=email]'?email:q==='button[type=submit]'?btn:null});
function click(){if(fields.every(f=>f.checkValidity()))form.fire('submit',{preventDefault:noop});}
const mem={'grm-sub-pending':JSON.stringify({pid:'p1',m:'a***@corp.example',l:'ko',p:'/x/',x:Date.now()+8e7})};
const store={getItem:k=>k in mem?mem[k]:null,setItem:(k,v)=>{mem[k]=v;},removeItem:k=>{delete mem[k];}};
const doc={readyState:'complete',documentElement:el('html'),head:el('head'),createElement:el,createTextNode:()=>({}),addEventListener:noop,
  getElementById:()=>null,querySelector:()=>null,querySelectorAll:q=>q==='form[data-sub-api]'?[form]:[]};
const fetch=(u,o)=>{sent.push(JSON.parse(o.body));return Promise.resolve({json:()=>Promise.resolve({error:'invalid_code'})});};
const win={fetch,addEventListener:noop};
new Function('window','document','location','localStorage','sessionStorage','fetch',fs.readFileSync(process.argv[2],'utf8'))
  (win,doc,{pathname:'/'},store,store,fetch);
const code=fields[1];code.value='693316';click();
console.log(JSON.stringify({emailHidden:email.style.display==='none',email:email.value,sent}));
"""

    def test_returned_box_really_sends_the_code(self):
        """[2026-12-26] 새로고침·다른 화면에서 이어 온 칸(이메일은 비어 있다)에서 코드를 넣고 확인을 누르면
        확정 요청이 실제로 나간다. 국문·영문 화면 모두. 고치기 전에는 요청이 0건이었다."""
        node = shutil.which("node")
        if not node:
            self.skipTest("node 없음")
        for page in ("index.html", "en/index.html"):
            with self.subTest(page=page), tempfile.TemporaryDirectory() as d:
                run, script = pathlib.Path(d) / "run.js", pathlib.Path(d) / "gate.js"
                run.write_text(self._RETURN_JS, encoding="utf-8")
                script.write_text(SwitchOnUsesGate._gate_script((self.out / page).read_text(encoding="utf-8")), encoding="utf-8")
                r = subprocess.run([node, str(run), str(script)], capture_output=True, text=True, encoding="utf-8")
                self.assertEqual(r.returncode, 0, r.stderr)
                out = json.loads(r.stdout.strip().splitlines()[-1])
                self.assertEqual((out["emailHidden"], out["email"]), (True, ""))
                self.assertEqual(out["sent"], [{"action": "confirm", "code": "693316", "pid": "p1"}])

    def test_pasted_code_keeps_six_digits(self):
        """메일에서 붙여 넣은 빈칸·글자는 걷고 숫자 여섯을 남긴다. 글자 수 제한은 앞 빈칸을 세어 끝자리를 잘랐다."""
        node = shutil.which("node")
        if not node:
            self.skipTest("node 없음")
        script = SwitchOnUsesGate._gate_script((self.out / "index.html").read_text(encoding="utf-8"))
        self.assertNotIn("maxLength", script)
        fn = re.search(r"\n  function digits\([^\n]*\}\n", script).group(0)
        r = subprocess.run([node, "-e", fn + "console.log([' 693316','693 316','코드 693316','\uff16\uff19\uff13\uff13\uff11\uff16','6933','6933160'].map(digits).join())"],
                           capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), "693316,693316,693316,693316,6933,693316")

    def test_every_box_on_the_page_moves_together(self):
        """하단 팝업에서 신청한 뒤 팝업이 비키거나 닫혀도 화면의 구독 칸이 코드 입력으로 남는다. 확정·이메일 바꾸기도 함께."""
        script = SwitchOnUsesGate._gate_script((self.out / "index.html").read_text(encoding="utf-8"))
        self.assertIn("watchBounce(f,u);follow(f,u);return;", script)
        self.assertIn("emailBox(f,u);others(f,function(g,gu){if(gu.stage==='code')emailBox(g,gu);});", script)
        self.assertIn("pendClear();u.stage='done';rest(f);", script)
        self.assertIn("if(u.busy||u.stage==='done')return;", script)

    def test_dead_code_offers_a_way_to_sign_up_again(self):
        script = SwitchOnUsesGate._gate_script((self.out / "index.html").read_text(encoding="utf-8"))
        self.assertIn("dead&&!u.addr?[[T.again,function(){toEmail(f,u);}]]:codeActs(f,u)", script)

    def test_mask_hides_local_part(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node 없음")
        script = SwitchOnUsesGate._gate_script((self.out / "index.html").read_text(encoding="utf-8"))
        fn = re.search(r"function mask\(a\)\{.*?\}\n", script).group(0)
        r = subprocess.run([node, "-e", fn + "console.log(mask('alice.kim@corp.example'))"],
                           capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(r.stdout.strip(), "a***@corp.example")


class FunctionContract(unittest.TestCase):
    INDEX = (FN_DIR / "index.ts").read_text(encoding="utf-8")
    LOGIC = (FN_DIR / "logic.ts").read_text(encoding="utf-8")
    SQL = (REPO / "supabase" / "migrations" / "20261208000001_newsletter_signup_challenge.sql").read_text(encoding="utf-8")
    CFG = (REPO / "supabase" / "config.toml").read_text(encoding="utf-8")
    WF = (REPO / ".github" / "workflows" / "grm-admin-backend-deploy.yml").read_text(encoding="utf-8")

    def test_header_explains_why_and_principles(self):
        head = self.INDEX[: self.INDEX.index("const TABLE")]
        for needle in ("스캐너", "숫자 코드", "Turnstile", "수신거부", "SIGNUP_PATH", "이메일을 남기지 않는다"):
            self.assertIn(needle, head)

    def test_migration_rls_and_no_anon_access(self):
        s = self.SQL
        self.assertIn("enable row level security", s)
        self.assertNotIn("create policy", s)
        self.assertIn("revoke all on public.newsletter_signup_challenge from anon", s)
        self.assertIn("revoke all on function public.newsletter_signup_bump_attempt(uuid, integer) from anon", s)
        self.assertNotRegex(s, r"(?i)\bemail\s+text")  # 이메일 원문 열 없음
        self.assertIn("email_hash", s)
        self.assertIn("ip_hash", s)

    def test_function_registered(self):
        self.assertIn("[functions.newsletter-subscribe]\nverify_jwt = false", self.CFG)
        self.assertIn("supabase/functions/newsletter-subscribe/index.ts", self.WF)
        self.assertIn("supabase functions deploy newsletter-subscribe", self.WF)

    def test_no_email_in_logs_or_responses(self):
        for src in (self.INDEX, self.LOGIC):
            self.assertNotIn("console.", src)
        self.assertNotRegex(self.LOGIC, r"body:\s*\{[^}]*email")
        self.assertNotIn("emailBlacklisted: false", self.INDEX)

    def test_blacklist_never_revived_and_signup_path_always_filled(self):
        self.assertIn("emailBlacklisted === true", self.INDEX)
        self.assertIn("SIGNUP_PATH: signupPath", self.INDEX)
        self.assertIn('ch.signup_path || "/"', self.LOGIC)
        self.assertNotIn("emailBlacklisted:", self.INDEX.replace("payload.emailBlacklisted", ""))

    def test_turnstile_skipped_only_without_secret(self):
        self.assertIn("if (!turnstileSecret) return true", self.INDEX)
        self.assertIn("siteverify", self.INDEX)

    def test_ttl_24h_and_post_only(self):
        self.assertIn("export const CODE_TTL_MS = 24 * 3600 * 1000;", self.LOGIC)
        self.assertIn('if (method !== "POST") return err(405, "method_not_allowed");', self.LOGIC)
        self.assertIn('if (req.method !== "POST") return jsonResponse({ error: "method_not_allowed" }, 405);', self.INDEX)
        self.assertIn("/subscribe/confirm/?t=", self.INDEX)

    def test_migration_190_additive_and_closed(self):
        sql = (REPO / "web" / "migrations" / "190_newsletter_signup_link_confirm.sql").read_text(encoding="utf-8")
        for col in ("link_hash", "email_enc", "slot", "confirm_via"):
            self.assertIn(f"add column if not exists {col} text", sql)
        self.assertIn("confirm_via in ('code', 'link')", sql)
        self.assertNotIn("create policy", sql)
        self.assertNotRegex(sql, r"(?i)grant [^;]* to (anon|authenticated)")
        self.assertNotRegex(sql, r"(?i)\bemail\s+text")
        self.assertNotRegex(sql, r"(?i)\bdrop\b")

    def test_code_is_hashed_not_stored(self):
        self.assertIn("code_hash", self.LOGIC)
        self.assertNotRegex(self.LOGIC, r"insert\(\{[^}]*\bcode\b\s*[,:]")


class CoreLogicTests(unittest.TestCase):
    def test_logic_suite_passes(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node 없음")
        ver = subprocess.run([node, "--version"], capture_output=True, text=True).stdout.strip().lstrip("v")
        if int(ver.split(".")[0]) < 22:
            self.skipTest("타입 제거 실행은 node 22.6 이상")
        r = subprocess.run([node, "--experimental-strip-types", "--no-warnings", "--test", "logic_test.ts"],
                           cwd=FN_DIR, capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


if __name__ == "__main__":
    unittest.main()
