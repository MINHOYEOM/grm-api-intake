"""[회원 기능 알리기 2026-12-30] 첫 화면 배너, 푸터 링크, 등록 화면(/me/)의 '등록 후 조회 항목' 가드.

막는 것: 스위치가 꺼졌는데 배너·링크가 나가는 것, 옛 소개 화면 주소(/company/)가 끊기는 것, 마이페이지와 다른 칸 이름, 아직 켜지 않은 기능을 되는 것처럼 적는 것,
첫 화면이 등록 여부를 따로 판정하는 것, 모르는 것을 '등록 안 함'이나 틀린 수로 보이는 것, 로그인하지 않은 방문자가 회원 파일을 받는 것.
"""
import json
import pathlib
import re
import shutil
import subprocess
import sys
import unittest

WEB_DIR = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(WEB_DIR))
sys.path.insert(0, str(WEB_DIR.parent))
import grm_i18n  # noqa: E402
import member_intro  # noqa: E402
import render  # noqa: E402

HOME_JS = (WEB_DIR / "member" / member_intro.HOME_JS).read_text(encoding="utf-8")
UI = (WEB_DIR / "member" / "member-company.js").read_text(encoding="utf-8")
DATA = (WEB_DIR / "member" / "member-company-data.js").read_text(encoding="utf-8")
FILES = ["member-company.css", "member-company-data.js", "member-company-source.js", "member-company-local.js",
         "member-company.js", "member-company-move.js", "member-alert-off.js"]


def draw(template, lang, on, **ctx):
    tr = grm_i18n.Translator(lang)
    env = render._make_env(lang, tr)
    if lang == "en":
        env.globals["_"] = tr.template_gettext()
    env.globals.update(
        reactions_enabled=True, en_paths={"me/"}, member_assets=[(n, "v1") for n in FILES] if on else [],
        member_intro=member_intro.view(lang) if on else None, member_home_js=(member_intro.HOME_JS, "v1") if on else None)
    return env.get_template(template).render(lang=lang, page_title="t", latest_slug="x", **ctx)


def words(value):
    if isinstance(value, dict):
        return [w for v in value.values() for w in words(v)]
    if isinstance(value, (list, tuple)):
        return [w for v in value for w in words(v)]
    return [str(value)]


class SwitchTest(unittest.TestCase):
    def test_home_and_footer(self):
        for lang in ("ko", "en"):
            on, off = (draw("landing.html", lang, x, rel_root="", nav_active="home") for x in (True, False))
            self.assertEqual(on.count('id="grm-mb"'), 1)
            self.assertEqual(on.count('src="/assets/member-home.js?v=v1"'), 1)
            foot = [page[page.index('<footer class="site">'):] for page in (on, off)]
            label = {"ko": "회사 등록", "en": "Add a company"}[lang]
            self.assertEqual(foot[0].count(f'<a href="me/index.html">{label}</a>'), 1)
            self.assertNotIn(label, foot[1])
            box = on.split('id="grm-mb"')[1].split('<script>')[0]
            self.assertEqual(box.count('href="me/index.html"'), 2)          # 회사 등록과 규제 현황 조회
            for word in ("grm-mb", "has-mb", "member-home", "member-company"):
                self.assertNotIn(word, off, word)
            for page in (on, off):
                self.assertNotIn("company/", page)

    def test_render_is_gated_by_the_same_switch(self):
        src = (WEB_DIR / "render.py").read_text(encoding="utf-8")
        for line in ('env.globals["member_intro"] = member_intro.view(lang) if member_files else None',
                     "for _mf in [*member_files, member_intro.HOME_JS] if member_files else []:"):
            self.assertIn(line, src)

    def test_old_intro_address_goes_to_my_page(self):
        want = {f"{p}/company{tail}": f"{p}/me/" for p in ("", "/en") for tail in ("", "/", "/index.html")}
        self.assertEqual(dict(render.company_redirects(True)), want)
        self.assertEqual(render.company_redirects(False), [])      # /me/ 가 없는 빌드는 없는 화면을 가리키지 않는다
        # 스위치가 아니라 /me/ 가 실제로 쓰였는지를 본다. 회원 기능을 꺼도 나간 주소가 끊기지 않는다
        self.assertIn('company_redirects("me/index.html" in written)', (WEB_DIR / "render.py").read_text(encoding="utf-8"))
        self.assertFalse((WEB_DIR / "templates" / "company.html").exists())
        self.assertNotIn("/company/", render.build_llms_txt([], en_paths={"me/"}))

    def test_nothing_lives_in_public_assets(self):
        self.assertFalse((WEB_DIR / "assets" / member_intro.HOME_JS).exists())

    def test_visitors_without_a_session_download_no_member_file(self):
        # 파일 이름은 적어 두기만 한다. script 로 바로 싣는 것은 member-home.js 하나다.
        on = draw("landing.html", "ko", True, rel_root="", nav_active="home")
        self.assertEqual(re.findall(r'<script src="/assets/(member[^"?]+)', on), ["member-home.js"])
        listed = re.search(r'data-files="([^"]*)"', on)[1].split()
        self.assertEqual([re.sub(r"^/assets/|\?.*$", "", f) for f in listed], FILES[1:4])   # 등록 여부를 읽는 자료 파일만. 마이페이지 화면·옮기기·메일 끄기는 받지 않는다


class CopyTest(unittest.TestCase):
    def test_same_shape_in_both_languages(self):
        def shape(v):
            return {k: shape(x) for k, x in v.items()} if isinstance(v, dict) else [shape(x) for x in v] if isinstance(v, (list, tuple)) else 0
        self.assertEqual(shape(member_intro._KO), shape(member_intro._EN))

    def test_only_what_works_now(self):
        for w in words(member_intro._KO) + words(member_intro._EN):
            for bad in ("우리 " + "회사", "우리 " + "제품", "확인함", "시그널", "소식", "다른 회사", "메일", "알림", "mail", "alert"):
                self.assertNotIn(bad, w.lower())

    def test_banner_kinds_are_the_ones_on_my_page(self):
        self.assertEqual({r[0] for r in member_intro._KO["banner"]["rows"]} - {ko for ko, _ in KINDS.values()}, set())

    def test_english_page_marks_korean_names(self):
        self.assertEqual(member_intro.view("en")["banner"]["product"], '<span lang="ko">예시현탁액</span>')
        self.assertNotIn("<", member_intro.view("en")["nav"])


# 등록 화면(/me/)의 '등록 후 조회 항목'. 줄마다 (칸, 국문 제목, 영문 제목, 아래 줄, 날짜)
EXAMPLE = UI[UI.index("  function example() {"):]
EXAMPLE = EXAMPLE[:EXAMPLE.index("\n  }\n")]
ROWS = re.findall(r'\[KIND\.(\w+), "([^"]+)", "([^"]+)", (.+?), "(\d{4}-\d\d-\d\d)"\]', EXAMPLE)
KINDS = {k: (ko, en) for k, ko, en in re.findall(r'(\w+): T\("([^"]+)", "([^"]+)"\)', re.search(r"  var KIND = \{.*", UI)[0])}


class ExampleTest(unittest.TestCase):
    def row(self, kind, word):
        return next(r for r in ROWS if r[0] == kind and word in r[1])

    def test_kinds_are_the_ones_on_my_page(self):
        # 칸 이름을 글로 적지 않고 규제 현황이 쓰는 KIND 를 그대로 쓴다
        self.assertEqual(len(ROWS), len(re.findall(r'"\d{4}-\d\d-\d\d"', EXAMPLE)))
        self.assertGreater(len(ROWS), 4)
        self.assertEqual({r[0] for r in ROWS} - set(KINDS), set())
        self.assertEqual(KINDS["own"], ("회수·처분", "Recalls and administrative actions"))
        self.assertEqual(KINDS["cases"], ("동일 성분 회수", "Recalls of same-ingredient products"))

    def test_says_it_is_an_example(self):
        self.assertIn('T("등록 후 조회 항목", "Shown after registration")', EXAMPLE)
        self.assertIn('T("예시", "Example")', EXAMPLE)
        for name in re.findall(r"[가-힣]+(?:제약|현탁액|정|겔)(?![가-힣])", " ".join(r[1] + " " + r[3] for r in ROWS)):
            if not name.endswith(("지정", "규정")):
                self.assertTrue(name.startswith("예시"), name)

    def test_only_what_works_now(self):
        for bad in ("우리 " + "회사", "우리 " + "제품", "확인함", "시그널", "소식", "다른 회사", "메일", "알림", "mail", "alert"):
            self.assertNotIn(bad, EXAMPLE.lower())

    def test_same_ingredient_recalls_read_like_my_page(self):
        # 수는 마이페이지 caseCount 와 같은 꼴, 범위(12개월, 주성분·제형)는 236 이 자르는 그대로
        self.assertIn('T("회수 " + N(n) + "건, 업체 " + N(f) + "곳"', UI)
        _, ko, en, under, _ = self.row("cases", "회수")
        self.assertRegex(ko, r"^회수 \d+건, 업체 \d+곳$")
        self.assertRegex(en, r"^\d+ recalls, \d+ companies$")
        for w in ("동일 성분·제형", "최근 12개월", "Same active ingredients and form", "past 12 months"):
            self.assertIn(w, under)

    def test_titles_use_the_words_my_page_shows(self):
        # 수탁사 처분·적합판정서·재심사(238)의 제목. 국문은 화면이 바꾼 말(member-company-data.js reword), 나머지는 마이그레이션이 만드는 글과 같다
        sql = next((WEB_DIR / "migrations").glob("238_*.sql")).read_text(encoding="utf-8") + DATA
        for i, words_ in ((1, ("수탁사 ", "적합판정서 유효기간 만료", "재심사기간 만료")),
                          (2, ("Contract manufacturer ", "GMP certificate expiry", ", finished products", "Re-examination period ends"))):
            text = " | ".join(r[i] for r in ROWS)
            for w in words_:
                self.assertIn(w, sql)
                self.assertIn(w, text)
        self.assertIn('T("위탁제조 품목 " + N(n) + "개", cnt(n, "product") + " made by this contract manufacturer")', UI)

    def test_notice_without_an_english_title_reads_like_my_page(self):
        # 영문 제목이 없는 공고: 자동 연결이 붙이는 영문 종류 이름이 제목, 국문 원제목이 아래 줄
        _, ko, en, under, _ = self.row("regs", "일부개정고시")
        self.assertIn(f'"{en}"', (WEB_DIR.parent / "product_change_rules.py").read_text(encoding="utf-8"))
        self.assertIn(f'"{ko}")', under)


DOM = r"""
const KEEP = new Map(Object.entries(STORE)), loaded = [], out = {}, bad = [];
process.on('unhandledRejection', e => bad.push(String(e)));
globalThis.localStorage = {getItem: k => KEEP.has(k) ? KEEP.get(k) : null, setItem: (k, v) => KEEP.set(k, String(v)), removeItem: k => KEEP.delete(k)};
const node = () => { let t = ''; const n = {kids: [], className: '', attr: {}, setAttribute: (k, v) => { n.attr[k] = v; }, appendChild: c => { n.kids.push(c); return c; }};
  Object.defineProperty(n, 'textContent', {get: () => t || n.kids.map(c => c.textContent).join('|'), set: v => { t = v; n.kids = []; }}); return n; };
const b = node(), ul = node();
const box = {className: CLS, querySelector: s => s === '.mb-h b' ? b : ul, getAttribute: () => '/assets/one.js /assets/two.js',
  getBoundingClientRect: () => ({top: TOP, bottom: TOP + 46}), previousElementSibling: {getBoundingClientRect: () => ({top: 0, bottom: TOP})}};
globalThis.innerHeight = 800;
if (NARROW) globalThis.matchMedia = () => ({matches: true});
let chan;
globalThis.BroadcastChannel = class { constructor(n) { chan = this; this.n = n; } };
globalThis.window = globalThis;
globalThis.document = {documentElement: {lang: LANG}, getElementById: () => box, createElement: () => node(), head: {appendChild: s => { loaded.push(s.src); setTimeout(() => FAIL ? s.onerror() : s.onload()); }}};
let tell;
const give = v => v === 'error' ? Promise.reject(new Error('x')) : Promise.resolve(v);
globalThis.GRM_MEMBER_DATA = {onSession: cb => { tell = cb; cb(USER); }, registration: () => give(REG), soon: () => give(ROWS)};
const tick = () => new Promise(r => setTimeout(r, 15));
const now = () => [box.className, b.textContent, ul.kids.map(c => c.textContent), KEEP.get('grm-mc-home') || null, loaded.length];
"""


@unittest.skipUnless(shutil.which("node"), "node 없음")
class HomeStateTest(unittest.TestCase):
    AUTH = {"grm-public-auth-v1": "{}"}
    REG = {"company": {"id": "x", "name": "(주)예시제약"}}
    ROWS = [dict(title="동등성 재평가 자료 제출", title_en="Re-evaluation", kind="재평가", kind_en="Re-evaluation", due=True, date="2027-01-03", days=3, why="", why_en=""),
            dict(title="전 제조업무정지 1개월", title_en="Administrative action", kind="행정처분", kind_en="Administrative action", due=False, date="2027-01-11", days=11, why="", why_en=""),
            dict(title="예시시럽 회수", title_en="Recall", kind="회수", kind_en="Recall", due=False, date="2026-12-18", days=None, why="함량 부적합", why_en="")]

    def run_js(self, store, cls="mb", user=None, reg=None, rows=(), fail=False, lang="ko", after="", narrow=False, top=400):
        head = "".join(f"const {k} = {json.dumps(v, ensure_ascii=False)};\n" for k, v in
                       dict(STORE=store, CLS=cls, USER=user, REG=reg, ROWS=rows, FAIL=fail, LANG=lang, NARROW=narrow, TOP=top).items())
        tail = "\n(async () => { await tick(); out.a = now(); " + after + " out.bad = bad; console.log(JSON.stringify(out)); process.exit(0); })();"
        r = subprocess.run([shutil.which("node"), "-"], input=head + DOM + HOME_JS + tail, capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        got = json.loads(r.stdout)
        self.assertEqual(got["bad"], [])
        return got

    def test_signed_out_loads_nothing(self):
        self.assertEqual(self.run_js({})["a"], ["mb", "", [], None, 0])

    def test_registered_member_sees_the_company_and_three_lines(self):
        a = self.run_js(self.AUTH, "mb is-wait", {"id": "u"}, self.REG, self.ROWS)["a"]
        self.assertEqual(a, ["mb is-member", "예시제약", ["동등성 재평가 자료 제출|기한 2027-01-03|3일 남음", "전 제조업무정지 1개월|행정처분 2027-01-11|11일 후 처분 시작",
                                                    "예시시럽 회수|회수 2026-12-18|함량 부적합"], "3", 2])
        en = self.run_js(self.AUTH, "mb is-wait", {"id": "u"}, self.REG, self.ROWS, lang="en")["a"]
        self.assertEqual(en[2], ["Re-evaluation|Deadline 2027-01-03|3 days left", "Administrative action|Administrative action 2027-01-11|In 11 days", "Recall|Recall 2026-12-18"])

    def test_nothing_to_show_or_a_failed_read_shows_nothing(self):
        self.assertEqual(self.run_js(self.AUTH, "mb is-wait", {"id": "u"}, self.REG)["a"][:4], ["mb is-none", "", [], "0"])
        for kw in ({"reg": "error"}, {"reg": self.REG, "rows": "error"}, {"fail": True}):
            a = self.run_js({**self.AUTH, "grm-mc-home": "2"}, "mb is-wait is-n2", {"id": "u"}, **kw)["a"]
            self.assertEqual(a[:4], ["mb is-none", "", [], "2"])      # 지난번 줄 수는 그대로 둔다

    def test_on_a_phone_a_late_answer_does_not_move_the_page(self):
        def go(n, rows=self.ROWS, reg=self.REG, top=400, **kw):
            seen = {"grm-mc-home": n} if n else {}
            a = self.run_js({**self.AUTH, **seen}, "mb is-wait" + ("" if n == "g" else " is-n" + (n or "3")), {"id": "u"}, reg, rows, narrow=True, top=top, **kw)["a"]
            return [a[0], a[1], len(a[2]), a[3]]
        self.assertEqual(go("3"), ["mb is-member is-n3", "예시제약", 3, "3"])
        self.assertEqual(go("1"), ["mb is-member is-n1", "예시제약", 1, "3"])     # 잡아 둔 자리만큼. 다음에 열 때 세 줄
        self.assertEqual(go(None), ["mb is-member is-n3", "예시제약", 3, "3"])    # 처음 여는 브라우저도 세 줄
        self.assertEqual(go("0"), ["mb is-none", "", 0, "3"])
        self.assertEqual(go("3", rows=()), ["mb is-member is-n3", "예시제약", 0, "0"])
        self.assertEqual(go("3", fail=True), ["mb is-wait is-n3", "", 0, "3"])
        self.assertEqual(go("3", reg=None), ["mb is-guest is-n3", "", 0, "g"])
        self.assertEqual(go("g", reg=None), ["mb is-guest", "", 0, "g"])          # 등록 전이면 다음부터 안내 높이만 잡는다
        for n in ("1", "0", None):                                               # 아직 화면 아래에 있으면 다 보인다
            self.assertEqual(go(n, top=900), ["mb is-member", "예시제약", 3, "3"])

    def test_visitors_and_unregistered_members_see_the_same_box(self):
        for user in (None, {"id": "u"}):
            self.assertEqual(self.run_js({**self.AUTH, "grm-mc-home": "3"}, "mb is-wait is-n3", user)["a"][:4], ["mb is-guest", "", [], "g"])

    def test_sign_in_and_sign_out_on_the_page(self):
        r = self.run_js({}, "mb", {"id": "u"}, self.REG, self.ROWS, after="chan.onmessage({data: {event: 'SIGNED_IN'}}); await tick(); out.b = now(); tell(null); out.c = now();")
        self.assertEqual(r["a"][4], 0)
        self.assertEqual(r["b"][:2], ["mb is-member", "예시제약"])
        self.assertEqual(r["c"][:4], ["mb is-guest", "", [], None])   # 로그아웃하면 회사 이름이 남지 않는다

    def test_lines_are_picked_without_the_product_list(self):
        day = "2026-12-31"
        base = {"url": "https://example.com/1", "ref": False, "match": {}, "published": "2026-10-01"}
        items = [
            {**base, "id": "a", "kind_code": "notice", "kind": "재평가", "title": "재평가", "stages": [{"key": "d", "due": "2027-01-20"}], "match": {"seqs": ["1", "2"]}},
            {**base, "id": "b", "kind_code": "notice", "kind": "재평가", "title": "만료 품목뿐", "stages": [{"key": "d", "due": "2027-01-02"}], "match": {"seqs": ["9"]}},
            {**base, "id": "c", "kind_code": "action", "kind": "행정처분", "reach": ["firm"], "title": "[행정처분] 전 제조업무정지 1개월(2027. 1. 11. ~ 2027. 2. 10.) — 예시제약"},
            {**base, "id": "d", "kind_code": "action", "kind": "행정처분", "reach": ["firm"], "published": "2026-12-20", "title": "[행정처분] 전 제조업무정지 1개월(2026. 12. 21. ~ 2027. 1. 20.) — 예시제약"},
            {**base, "id": "e", "kind_code": "recall", "kind": "회수", "published": "2026-12-28", "title": "예시정 회수", "summary": "함량"},
            {**base, "id": "f", "kind_code": "recall", "kind": "회수", "published": "2026-11-01", "title": "오래된 회수"},
            {**base, "id": "g", "kind_code": "case", "kind": "회수", "ref": True, "published": "2026-12-28", "title": "동일 성분"},
            {**base, "id": "h", "kind_code": "cert", "kind": "GMP 적합판정서", "title": "적합판정서 만료 예정", "stages": [{"key": "d", "due": "2027-06-20"}]},
            {**base, "id": "i", "kind_code": "excipient", "kind": "USP", "title": "성분 이름으로 견줄 공고", "due": "2027-01-05", "match": {"families": [{"stems": ["x"]}]}},
        ]
        js = "const ITEMS = " + json.dumps(items, ensure_ascii=False) + ", RealDate = Date;\nDate.now = () => RealDate.parse('" + day + "T03:00:00Z');\n" + DATA + """
          const calls = [];
          globalThis.GRM_MEMBER_SOURCE = {listSignals: () => { calls.push('signals'); return Promise.resolve({items: ITEMS}); }, listProducts: () => { calls.push('products'); },
            getProduct: s => { calls.push(s); return Promise.resolve({item_seq: s, item_name: 'x', cancel_name: s === '2' ? '정상' : '유효기간만료'}); }};
          GRM_MEMBER_DATA.soon({id: 'x', name: '예시제약'}).then(r => { console.log(JSON.stringify([r.map(x => [x.title, x.date, x.days]), calls])); process.exit(0); });"""
        r = subprocess.run([shutil.which("node"), "-"], input=js, capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        rows, calls = json.loads(r.stdout)
        self.assertEqual(rows, [["전 제조업무정지 1개월", "2027-01-11", 11], ["재평가", "2027-01-20", 20], ["예시정 회수", "2026-12-28", None]])
        self.assertEqual(calls, ["signals", "9", "1", "2"])   # 품목 목록은 부르지 않는다. 정상 허가가 하나도 없는 공고는 빠진다

    def test_registration_is_read_only_through_my_page_code(self):
        for word in ("grm-mc-local", "member_item", "rpc(", "createClient", "GRM_MEMBER_SOURCE", "D.load(", "fetch("):
            self.assertNotIn(word, HOME_JS, word)
        self.assertEqual(set(re.findall(r"localStorage\.\w+\((\w+)", HOME_JS)), {"SEEN", "AUTH"})

    def test_registering_forgets_the_size(self):
        # 다른 회사로 바꾸거나 해제한 뒤 첫 화면에서 앞 회사의 줄 수만큼 자리를 잡지 않게
        self.assertIn('root.localStorage.removeItem("grm-mc-home")', DATA)
        self.assertEqual(len(re.findall(r"cardSeen\(\);", DATA)), 3)


if __name__ == "__main__":
    unittest.main()
