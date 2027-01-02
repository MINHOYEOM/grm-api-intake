"""[회원 마이페이지 2026-12-28] 회사 등록·제품·시그널 화면 가드.

막는 것: 스위치가 꺼졌는데 화면이나 표본이 공개되는 것, 표본이 실제 자료인 척 회원에게 나가는 것,
모르는 것을 '해당 아님'으로 보이는 것, 회사·원료 이름이 주소에 남는 것, 식약처 글이 HTML 로 들어가는 것.
"""
import contextlib
import io
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

WEB_DIR = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(WEB_DIR))
sys.path.insert(0, str(WEB_DIR.parent))
import grm_i18n  # noqa: E402
import member_intro  # noqa: E402
import render  # noqa: E402

M = WEB_DIR / "member"
UI = (M / "member-company.js").read_text(encoding="utf-8")
DATA = (M / "member-company-data.js").read_text(encoding="utf-8")
SAMPLE = (M / "member-company-sample.js").read_text(encoding="utf-8")
LIVE_JS = (M / "member-company-source.js").read_text(encoding="utf-8")
LOCAL_JS = (M / "member-company-local.js").read_text(encoding="utf-8")
MOVE_JS = (M / "member-company-move.js").read_text(encoding="utf-8")
CASES = json.loads((WEB_DIR.parent / "tests/fixtures/member_deadline_cases.json").read_text(encoding="utf-8"))["cases"]
ON = {"SUPABASE_URL": "https://example.supabase.co", "SUPABASE_ANON_KEY": "k"}


class SwitchTest(unittest.TestCase):
    def files(self, value, **kw):
        with mock.patch.multiple(render, MEMBER_COMPANY=value, **{**ON, **kw}), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            return render.member_company_files(), out.getvalue()

    def test_off_by_default_and_without_login(self):
        self.assertEqual(self.files("")[0], [])
        self.assertEqual(self.files("yes")[0], [])
        self.assertEqual(self.files("sample", SUPABASE_URL="")[0], [])

    def test_live_switch_never_ships_the_sample(self):
        files, out = self.files("1")
        self.assertNotIn("member-company-sample.js", files)
        self.assertIn("member-company-source.js", files)
        with mock.patch.object(render, "MEMBER_DIR", M / "none"):   # 파일이 없으면 켜지 않고 알린다
            files, out = self.files("1")
        self.assertEqual(files, [])
        self.assertIn("::warning::", out)

    def test_mail_off_ships_only_with_the_server(self):
        self.assertEqual(self.files("1")[0][-1], "member-alert-off.js")
        self.assertNotIn("member-alert-off.js", self.files("local")[0])
        self.assertNotIn("member-alert-off.js", self.files("sample")[0])

    def test_deploy_passes_only_the_live_value(self):
        # 변수에 sample 을 잘못 넣어도 배포본에는 표본이 없다. sample 은 짓고 검사만 하는 작업에만 있다.
        y = (WEB_DIR.parent / ".github" / "workflows" / "grm-web-deploy.yml").read_text(encoding="utf-8")
        self.assertEqual(re.findall(r"GRM_MEMBER_COMPANY: (.+)", y),
                         ["${{ vars.GRM_MEMBER_COMPANY == '1' && '1' || vars.GRM_MEMBER_COMPANY == 'local' && 'local' || '' }}", "sample"])
        job = y[y.index("  member-company-build:"):]
        for word in ("wrangler", "secrets.", "upload-artifact", "deploy-pages"):
            self.assertNotIn(word, job, word)

    def test_local_switch_keeps_the_choice_in_the_browser(self):
        files, _ = self.files("local")
        self.assertEqual(files, ["member-company.css", "member-company-data.js", "member-company-source.js", "member-company-local.js", "member-company.js"])
        self.assertNotIn("member-company-local.js", self.files("1")[0])   # 서버 저장에는 싣지 않는다
        self.assertEqual(self.files("1")[0], ["member-company.css", "member-company-data.js", "member-company-source.js", "member-company-move.js", "member-company.js", "member-alert-off.js"])
        self.assertNotIn("member-company-move.js", files)   # 옮기기는 서버 저장에만
        with tempfile.TemporaryDirectory() as d:   # 브라우저 저장 파일만 빠지면 서버 저장으로 켜지 않고 알린다
            for f in M.glob("member-company*"):
                if f.name != "member-company-local.js":
                    shutil.copy(f, d)
            with mock.patch.object(render, "MEMBER_DIR", pathlib.Path(d)):
                files, out = self.files("local")
        self.assertEqual(files, [])
        self.assertIn("member-company-local.js", out)

    @unittest.skipUnless(shutil.which("bash"), "bash 없음")
    def test_server_save_waits_for_the_privacy_policy_date(self):
        # 배포 단계가 KST 날짜를 보고, 계정 저장 시행일 전에는 '1' 을 'local' 로 내린다(배포는 멈추지 않는다).
        y = (WEB_DIR.parent / ".github" / "workflows" / "grm-web-deploy.yml").read_text(encoding="utf-8")
        block = y[y.index("# member-date-gate:start"):y.index("# member-date-gate:end")]
        self.assertIn('MEMBER_SERVER_FROM="2027-01-29"', block)
        script = "\n".join(l.strip() for l in block.splitlines()) + '\nprintf "%s" "$GRM_MEMBER_COMPANY"\n'
        for today, value, want, warned in (("2026-12-30", "1", "local", True), ("2027-01-28", "1", "local", True),
                                           ("2027-01-29", "1", "1", False), ("2027-01-28", "local", "local", False),
                                           ("2026-12-30", "", "", False), ("2027-02-01", "local", "local", False)):
            # date 는 함수로 바꿔 그날로 고정한다(TZ=Asia/Seoul 을 받는지까지 본다)
            fake = f'date() {{ [ "$TZ" = "Asia/Seoul" ] && [ "$1" = "+%F" ] && echo {today} || echo bad; }}\n'
            r = subprocess.run([shutil.which("bash"), "-c", fake + script], capture_output=True, text=True, encoding="utf-8",
                               env={**os.environ, "GRM_MEMBER_COMPANY": value}, timeout=30)
            self.assertEqual(r.returncode, 0, r.stderr)
            lines = r.stdout.splitlines()
            self.assertEqual(lines[-1] if lines and not lines[-1].startswith("::") else "", want, (today, value))
            self.assertEqual(any(l.startswith("::warning::") for l in lines), warned, (today, value))

    def test_sample_companies_are_made_up(self):
        names = re.findall(r'(?:entp_name|cnsgn_manuf): "([^"]+)"', SAMPLE)
        self.assertTrue(names)
        for n in names:
            self.assertRegex(n, "예시|가상")

    def test_sample_preview_loads_screen_last(self):
        files, _ = self.files("sample")
        self.assertEqual(files[-1], "member-company.js")
        self.assertTrue(all((M / f).is_file() for f in files))

    def test_nothing_lives_in_public_assets(self):
        # web/assets 의 파일은 스위치와 무관하게 전부 공개된다.
        self.assertEqual(list((WEB_DIR / "assets").glob("member-company*")), [])

    def test_template_only_wraps_the_existing_page(self):
        src = (WEB_DIR / "templates" / "me_company.html").read_text(encoding="utf-8")
        self.assertIn('{% extends "me.html" %}', src)
        self.assertEqual(src.count("{{ super() }}"), 2)


class PageTest(unittest.TestCase):
    """실제 템플릿(base.html 까지)으로 마이페이지 한 장을 켠 것과 끈 것 모두 그린다."""

    def _html(self, lang, on):
        tr = grm_i18n.Translator(lang)
        env = render._make_env(lang, tr)
        if lang == "en":
            env.globals["_"] = tr.template_gettext()
        env.globals.update(
            reactions_enabled=True, en_paths={"me/", "archive/"},
            member_assets=[(n, "v1") for n in ("member-company.css", "member-company-data.js", "member-company.js")] if on else [],
            nav_me_label={"ko": "마이페이지", "en": "My page"}[lang] if on else "")
        return env.get_template("me_company.html" if on else "me.html").render(
            lang=lang, rel_root="../", nav_active="me", interest_vocab=[], page_title="t")

    def test_on_and_off(self):
        for lang, name, old in (("ko", "마이페이지", "관심 목록"), ("en", "My page", None)):
            on, off = self._html(lang, True), self._html(lang, False)
            self.assertIn(f">{name}</a>", on)
            self.assertNotIn(f">{name}<", off)
            self.assertNotIn("member-company", off)
            for f in ("member-company.css", "member-company-data.js", "member-company.js"):
                self.assertEqual(on.count(f'"/assets/{f}?v=v1"'), 1, f)
            self.assertLess(on.index("member-company-data.js"), on.index("member-company.js"))
            # 옮겨 담을 기존 구역이 그대로 있어야 한다
            for i in ("grm-me-head", "grm-growth", "grm-my-terms", "grm-my-scraps", "grm-my-interests", "grm-my-firms"):
                self.assertEqual(on.count(f'id="{i}"'), 1, i)
                self.assertIn(f'"{i}"', UI)
            if old:
                self.assertIn(f">{old}</a>", off)


class SourceTextTest(unittest.TestCase):
    def test_words_the_owner_ruled_out(self):
        for p in list(M.glob("*")) + [WEB_DIR / "templates" / "me_company.html"]:
            self.assertNotIn("우리 " + "회사", p.read_text(encoding="utf-8"), p.name)

    def test_no_business_registration_number(self):
        self.assertNotIn("bizrno", (UI + DATA + SAMPLE).lower())

    def test_reexamination_comes_only_as_a_signal(self):
        # 허가 자료의 재심사 칸을 제품 화면에 옮기지 않는다. 종료일이 다가온 것만 서버가 시그널로 보낸다(238).
        self.assertIsNone(re.search("reexam_(date|target)|재심사 (대상|기간)", UI + DATA + SAMPLE, re.I))

    def test_old_safari_can_read_the_scripts(self):
        # 정규식 뒤돌아보기는 사파리 16.4 전에서 문법 오류라 파일 전체가 멈춘다.
        for p in M.glob("*.js"):
            self.assertIsNone(re.search(r"\(\?<[=!]", p.read_text(encoding="utf-8")), p.name)

    def test_only_a_failed_load_is_told_at_the_top(self):
        # 맨 위 띠는 조회 실패로 결과가 빠졌을 때만. 첨가제 정보가 원래 없는 품목과 등록 예정은 조회 범위에 적는다.
        top, low = UI[UI.index("function gaps("):UI.index("function notes(")], UI[UI.index("function notes("):UI.index("function noteList(")]
        for t in ("첨가제 정보 없는 품목 ", "등록 예정", "품목 미확인 공고 대상 "):
            self.assertNotIn(t, top)
            self.assertIn(t, low)
        self.assertIn("조회 실패", top)
        self.assertIn("gaps()];", UI)
        self.assertIn("noteList() ? el(", UI[UI.index("function coverage("):])
        self.assertIn("noteList(g)", UI[UI.index("function signal("):])

    def test_words_that_were_turned_down_are_not_on_the_screen(self):
        shown = [w for f in (UI, DATA) for line in f.split("\n") if not line.strip().startswith(("//", "/*", "*"))
                 for pair in re.findall(r'T\((?:[^"()]*)"((?:[^"\\]|\\.)*)"', line) for w in [pair]]
        self.assertGreater(len(shown), 200)
        for bad in ("시그널", "소식", "다른 회사", "우리 회사", "우리 제품", "참고 규제", "원료·품목 규제", "확인하지 못함", "지남", "맡긴"):
            self.assertEqual([w for w in shown if bad in w], [], bad)

    def test_member_screens_use_business_wording(self):
        """회원 화면의 단추·안내에 일상 말투를 다시 넣지 않는다(2027-01-01 대표 지적 '회사 바꾸기'). 단추는 변경·조회·삭제처럼 명사로 쓴다."""
        read = lambda p: (WEB_DIR / p).read_text(encoding="utf-8")  # noqa: E731
        code = lambda s: "\n".join(x for x in s.split("\n") if not x.strip().startswith(("//", "/*", "*")))  # noqa: E731
        words = lambda s: [w for x in code(s).split("\n")  # noqa: E731
                           for w in re.findall(r'"((?:[^"\\]|\\.)*)"', re.sub(r"\s//\s.*$", "", x)) if re.search("[가-힣]", w)]
        shown = {p.name: words(p.read_text(encoding="utf-8")) for p in sorted(M.glob("*.js")) if p.name != "member-company-sample.js"}
        shown["member_intro"] = words(json.dumps([member_intro._KO], ensure_ascii=False))
        shown["member_banner.html"] = re.findall(r"[가-힣][^<>{}]*", re.sub(r"(?s)\{#.*?#\}", "", read("partials/member_banner.html")))
        shown["me.html"] = re.findall(r"_\('([^']+)'\)", re.sub(r"(?s)\{#.*?#\}", "", read("templates/me.html")))
        # 메일 수신 동의를 받는 글은 동의 문구라 따로 둔다
        shown["reactions.js"] = [w for w in re.findall(r'_t\("([^"]+)"', code(read("assets/reactions.js"))) if not w.startswith("매주 월요일 규제 소식")]
        self.assertGreater(len(shown["member-company.js"]), 300)
        self.assertGreater(len(shown["reactions.js"]), 100)
        self.assertTrue(shown["member_intro"] and shown["me.html"])
        bad = re.compile(r"바꾸기|고르기|골라|지우기|켜기|끄기|[가-힣]받기$|불러오기|시작하기|돌아가기|둘러보기$|에서 보기|(?<!더 )보기$|모여요|쌓여요|모아볼"
                         r"|소식|시그널|우리 ?회사|우리 ?제품|다른 회사|확인함|옛 상호|적힌")
        self.assertEqual({f: hit for f, l in shown.items() if (hit := [w for w in l if bad.search(w)])}, {})
        for w in ("회사 바꾸기", "품목 보기", "새 소식", "우리 회사 품목"):                      # 걸러야 할 말은 걸린다
            self.assertTrue(bad.search(w), w)
        self.assertFalse(bad.search("3건 더 보기"))
        self.assertEqual(UI.count('T("등록 회사 변경", "Change registered company")'), 2)

    def test_titles_the_server_makes_use_the_screen_words(self):
        got = _pure("""const v = x => { const s = P.signalView({match: {}, ...x}, []); return [s.title, ((s.stages || [])[0] || {}).label || ""]; };
          console.log(JSON.stringify([v({kind_code: 'action', consign: true, title: '위탁 제조소 예시수탁 정제 제조업무정지'}), v({kind_code: 'action', title: '위탁 제조소 관리 위반'}),
            v({kind_code: 'cert', title: '완제의약품 GMP 적합판정서 만료 예정', stages: [{key: 'cert', due: '2027-01-01', label: '만료 예정일'}]}),
            v({kind_code: 'reexam', title: '재심사 종료', stages: [{key: 'reexam', due: '2027-01-01', label: '재심사 종료일'}]})]));""")
        self.assertEqual(got, [["수탁사 예시수탁 정제 제조업무정지", ""], ["위탁 제조소 관리 위반", ""],
                               ["완제의약품 GMP 적합판정서 유효기간 만료", "유효기간 만료일"], ["재심사기간 만료", "재심사기간 만료일"]])

    def test_manufacturing_suspension_is_said_only_of_a_suspension(self):
        body = UI[UI.index("  function reach(g)"):UI.index("  // 허가 목록에서 찾지 못한 제품")]
        got = subprocess.run([shutil.which("node"), "-"], input="const T = a => a, EN = false, D = {}, FORMS = {}, state = {}, dose = x => x, tx = (g, k) => g[k];" + body.split("  var OFF")[0] +
            "const r = (title, whole, forms) => reach({title, whole, forms: forms || [], lines: []}); process.stdout.write(JSON.stringify([r('[행정처분] 전 제조업무정지 1개월', ['firm']), r('[행정처분] 과징금 1,000만원', ['firm'])]));",
            capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(got.returncode, 0, got.stderr[-600:])
        self.assertEqual(json.loads(got.stdout), ["전 제조업무정지", "업체 전체"])

    def test_no_html_injection_or_logging(self):
        for word in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "console."):
            self.assertNotIn(word, UI, word)

    def test_screen_calls_data_only_through_one_file(self):
        for word in ("fetch(", "createClient", "XMLHttpRequest", "GRM_MEMBER_SOURCE", "GRM_MEMBER_SAMPLE"):
            self.assertNotIn(word, UI, word)

    def test_address_carries_only_the_screen_kind(self):
        self.assertEqual(re.findall(r"history\.\w+State\([^\n]*", UI), [
            'history.pushState({ mc: { id: id, f: v === "signal" ? here().f : "" } }, "", "#" + v);',
            'history.replaceState(history.state, "", "#signals"); h = here(); tab = TAB_OF[h.v]; }',      # 숨긴 제품 탭 주소 → 첫 화면(253). 화면 종류만
            'history.pushState({ mc: {} }, "", "#" + v); fresh(); keep = "f|" + k; home(); live.textContent = name + " " + T(N(n) + "건", N(n));'])
        self.assertIn('v = "signals" + (k ? "/" + k : "")', UI)      # 종류 이름만 붙는다

    def test_what_stays_in_the_browser_is_a_time_only(self):
        # 방문 통계·오류 기록으로 나갈 길이 없고, 브라우저에 두는 것은 마지막으로 불러온 때뿐이다.
        self.assertEqual(set(re.findall(r"localStorage\.\w+\(([^)]*)\)", UI)), {'"grm-mc-at"', '"grm-mc-at", v'})
        self.assertEqual(sorted(re.findall(r"\bmark\(([^)]*)\)", UI)), sorted(["v", "", "", "s.loaded", '""', '""']))
        for word in ("document.title", "sendBeacon", "gtag", "dispatchEvent", "GRM_PET", "grmTrack", "location.search", "new Error"):
            self.assertNotIn(word, UI, word)

    @unittest.skipUnless(shutil.which("node"), "node 없음")
    def test_account_menu_follows_the_header_name(self):
        # 실제 틀로 그린 위쪽 메뉴를 주고 실제 renderAuth 를 돌려, 계정 메뉴의 /me/ 이름을 견준다.
        js = (WEB_DIR / "assets" / "reactions.js").read_text(encoding="utf-8")
        fn = js[js.index("  function renderAuth() {"):]
        fn = fn[:fn.index("\n  }") + 4]
        src = (WEB_DIR / "render.py").read_text(encoding="utf-8")
        labels = dict(zip(("ko", "en"), re.findall(r'globals\["nav_me_label"\] = "([^"]+)" if member_files else ""', src)))
        self.assertEqual(labels, {"ko": "마이페이지", "en": "My page"})
        for lang, off in (("ko", "관심 목록"), ("en", "Watchlist")):
            for label, want in (("", off), (labels[lang], labels[lang])):
                page = self._page(lang, label)
                nav = re.search(r'<nav id="navmenu">(.*?)</nav>', page, re.S).group(1)
                tab = re.findall(r'<a href="([^"]*me/index\.html)"[^>]*>([^<]*)</a>', nav)
                self.assertEqual([t[1] for t in tab], [want])
                self.assertNotIn("me/index.html", page[page.index('<footer class="site">'):])
                for found in (tab[0][1], None):          # 위쪽 메뉴가 없는 화면에서는 꺼진 빌드의 이름
                    item = self._account_item(fn, found, off)
                    self.assertEqual(item, ["me/index.html", found or off], (lang, label))

    def _page(self, lang, label):
        tr = grm_i18n.Translator(lang)
        env = render._make_env(lang, tr)
        if lang == "en":
            env.globals["_"] = tr.template_gettext()
        env.globals.update(reactions_enabled=True, en_paths={"me/", "archive/"}, member_assets=[], nav_me_label=label)
        return env.get_template("me.html").render(lang=lang, rel_root="", asset_root="", nav_active="", interest_vocab=[], page_title="t")

    def _account_item(self, fn, header_name, fallback):
        code = """
let html = '';
const session = {user: {}}, cfgRoot = '', esc = String, acctInitial = () => 'x', _t = k => k === '관심 목록' ? %s : k;
const ensureAuthEl = () => ({appendChild: w => { html = w.innerHTML; throw new Error('done'); }});
const document = {createElement: () => ({}), querySelector: q => q === '#navmenu a[href$="me/index.html"]' && %s !== null ? {textContent: ' ' + %s + ' '} : null};
%s
try { renderAuth(); } catch (e) { if (e.message !== 'done') throw e; }
const m = /role="menuitem" href="([^"]*)"><i [^>]*><\\/i>([^<]*)<\\/a>/.exec(html);
console.log(JSON.stringify(m && [m[1], m[2]]));
""" % (json.dumps(fallback), json.dumps(header_name), json.dumps(header_name), fn)
        r = subprocess.run([shutil.which("node"), "-"], input=code, capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr[-800:])
        return json.loads(r.stdout)

    def test_a_missing_link_is_not_called_fine(self):
        for word in ("문제없음", "문제 없음", "이상 없음", "안전함", "No issues", "Compliant"):
            self.assertNotIn(word, UI, word)

    def test_sample_stops_on_the_public_domain(self):
        self.assertIn(r"/(^|\.)grm-solutions\.com$/.test(loc.hostname)) return;", SAMPLE)


NODE = r"""
globalThis.location = {hostname: HOST, search: ''};
%s
%s
(async () => {
  const P = GRM_MEMBER_PURE, D = GRM_MEMBER_DATA, out = {};
  if (!globalThis.GRM_MEMBER_SOURCE) { console.log(JSON.stringify({stopped: true})); return; }
  const names = async q => (await D.searchCompanies(q)).map(c => c.id);
  out.find = {};
  for (const q of ['예시', '(주) 예시 제약', '주식회사 예시제약', 'yesi pharm', '예시약품공업', '가상약품(주)', 'gasang medi', '90002', '없는회사', '예'])
    out.find[q] = await names(q);
  const co = GRM_MEMBER_SAMPLE.db[0].info, s = await D.load(co);
  out.entps = co.entps.length;
  out.count = [s.products.length, s.total, s.products.filter(p => p.status === 'active').length, s.blank];
  out.kinds = [...new Set(s.products.map(p => p.entp_no))].sort();
  const g = id => s.signals.find(x => x.id === id);
  const why = id => Object.fromEntries(g(id).hits.map(h => [h.product.name, h.grade]));
  out.grades = why('carbomer');
  const seq = n => s.products.find(p => p.name === n).seq;
  const ib = g('ibuprofen').hits.map(h => h.product.name);
  out.ibForms = ib.filter(n => !/정\d/.test(n)); out.ibN = ib.length;
  out.dex = ib.filter(n => n.includes('덱시'));
  out.cases3 = ['glycerin', 'ibuprofen', 'carbomer-kr'].map(id => [g(id).ref, 'status' in g(id).hits[0]]);
  out.own = g('recall-own').own; out.due = g('carbomer').due;
  out.ended = s.signals.flatMap(x => x.hits).filter(h => P.ended(h.product)).length;
  const cb = GRM_MEMBER_SAMPLE.signals.find(x => x.id === 'carbomer');
  const one = names => { const h = P.judge(cb, P.product({item_seq: '1', item_name: 'x', cancel_name: '정상', ingr_raw: names})); return h && h.grade; };
  out.names = Object.fromEntries(['카보머934', '카보머941', '카보머1342', '카르보머934P', '카르복시비닐폴리머940', '카보머호모폴리머', '카보머호머폴리머', '카르보머스', '카보머 인터폴리머', '카보머971G', '카보머980', '카보머(940)', '카보머나트륨혼합물', '정제수'].map(n => [n, one(n)]));
  out.hist = P.parseHistory('제조원/수입원 변경, 2020-01-02/성상변경, 2019-03-04');
  out.blankOn = ['carbomer', 'glycerin', 'ibuprofen'].map(id => g(id).blank.length);
  out.two = [one('카보머974P|카보머940'), one('카보머940|카보머974P')];
  out.cases = CASES.map(c => [c.name, P.deadlines(c.signal, c.today), c.expect]);
  out.single = [P.deadlines({due: '2026-01-02', due_label: 'x'}, '2026-01-02'), P.deadlines({}, '2026-01-02')];
  const see = id => { const x = g(id); return [x.hits.map(h => h.field), x.plan.next_due, x.plan.tracks.map(t => t.stages.map(y => y.passed))]; };
  out.term = [see('sample-notice'), see('sample-notice-2')];
  const p1 = P.product({item_seq: '1', item_name: 'x', cancel_name: '정상', ingr_raw: '정제수'}), jj = m => { const h = P.judge({match: m}, p1); return h && [h.field, h.text]; };
  out.check = [jj({check_seqs: ['1']}), jj({seqs: ['1']}), jj({excipients: ['정제수']}), jj({excipients: ['정제']})];
  const sc = await D.load(GRM_MEMBER_SAMPLE.db[4].info), sg = id => sc.signals.find(x => x.id === id);
  out.notice = [sg('sample-mfds-2').hits.map(h => h.seq).sort(), sg('sample-mfds-1').hits.length, sg('sample-mfds-1').ended.map(h => h.seq)];
  // 처리 표시(member_note)는 부르지 않는다 — 원천에 표시가 있어도 화면 자료는 비어 있다
  out.notes = [Object.keys(s.notes).length, s.signals.filter(x => x.checked).length];
  out.fictional = s.signals.filter(x => /^mfds-notice|제\d+-\d+호/.test(x.id + x.src)).length;
  const real = GRM_MEMBER_SAMPLE.db.filter(c => c.info.id[0] === 'a').flatMap(c => c.rows).map(P.detail);
  out.real = real.map(p => ({n: p.name, ex: p.excipients.map(i => i.name), codes: p.excipients.map(i => i.codes.length), act: p.actives.length, mat: p.materials, hist: p.history.length, docs: Object.keys(P.detail({...GRM_MEMBER_SAMPLE.db.flatMap(c => c.rows).find(r => r.item_seq === p.seq), doc_links: {ee: 'https://nedrug.mfds.go.kr/x/EE', ud: 'javascript:alert(1)', nb: 'https://example.com/a'}}).docs), exp: p.exported, form: p.form, kind: p.permit_kind, chart: p.chart, contract: p.contract, permit: p.permit_date, st: p.status, chg: p.change_date}));
  out.partial = await D.load(GRM_MEMBER_SAMPLE.db[3].info).then(x => [x.products.length, x.total]);
  out.empty = await D.load(GRM_MEMBER_SAMPLE.db[2].info).then(x => [x.products.length, x.signals.length]);
  out.status = ['정상', '유효기간만료', '취하', '허가취소', '', '새로운상태'].map(P.status);
  GRM_MEMBER_SOURCE.listSignals = async () => ({sources: [{name: 'a', ok_at: new Date(Date.now() - 50 * 3600e3).toISOString()}, {name: 'b', ok_at: new Date().toISOString()}], items: []});
  D.clear(); out.stale = await D.load(co).then(x => [x.stale, x.sources.map(y => y.stale)]);
  GRM_MEMBER_SOURCE.listSignals = async () => ({sources: [{name: 'a', ok_at: '2020-01-01T00:00:00Z'.replace('2020', '2999')}, {name: 'b', ok_at: null}], items: []});
  D.clear(); out.fixed = await D.load(co).then(x => [x.stale, x.checked.slice(0, 4)]);
  GRM_MEMBER_SOURCE.listSignals = async () => ({sources: [{name: 'b', ok_at: null}], items: []});
  D.clear(); out.untimed = await D.load(co).then(x => x.stale);
  GRM_MEMBER_SOURCE.listSignals = async () => ({sources: [], items: []});
  D.clear(); out.nosource = await D.load(co).then(x => x.stale);
  GRM_MEMBER_SOURCE.listProducts = async () => { throw new Error('x'); };
  D.clear(); out.fail = await D.load(co).then(() => 'ok', () => 'rejected');
  GRM_MEMBER_SOURCE.listProducts = async () => ({total: 0, rows: []});
  out.retry = await D.load(co).then(() => 'ok', () => 'rejected');
  console.log(JSON.stringify(out));
})();
"""


# 실제 자료 연결을 가짜 서버(221·222·224 함수와 같은 이름·모양)로 돌린다.
LIVE = r"""
const calls = [], seen = [], S = {items: [], notes: [], mail: false}; let fail = '', at = 0;
const row = i => ({item_seq: String(200000000 + i), item_name: '가상정' + i, entp_name: '가상제약', entp_no: '1', cancel_name: '정상', main_ingr_raw: '[M1]가상성분', ingr_raw: '[M2]가상첨가제'});
const rows = Array.from({length: 1203}, (_, i) => row(i));
const FN = {
  member_firm_search: a => ({items: [
    {entp_key: '가상제약', entp_name: '가상제약(주)', entp_eng_name: 'Gasang', total: 1203, active: 1203, sample_items: ['가상정0'], numbers: [{entp_no: '1', entp_name: '가상제약(주)'}, {entp_no: '2', entp_name: '가상제약'}]},
    {entp_key: '둘째', entp_name: '둘째', total: 1, active: 1, numbers: [{entp_no: '9', entp_name: '둘째'}]},
    {entp_key: '번호없음', entp_name: '번호없음', total: 0, active: 0, permits: false, recalls: 1, actions: 0, sample_items: [], numbers: [{entp_no: null, entp_name: '번호없음'}]}]}),
  mfds_permit_items_for_firm: a => ({total: rows.length, items: rows.slice(a.p_offset, a.p_offset + a.p_limit), synced: {at: '2026-12-28T09:40:00Z'}}),
  mfds_permit_item_detail: a => ({...row(0), item_seq: a.p_item_seq, doc_links: {ee: 'https://nedrug.mfds.go.kr/x/EE'}}),
  member_signal_list: a => (seen.push(a.p_entp_key || null), {sources: [{name: 'p', ok_at: new Date().toISOString()}, {name: 'n', ok_at: null}], items: [{id: 'n:1', title: 't', url: 'https://example.com/n', match: {seqs: ['200000001']}}]}),
  member_item_list: () => S.items,
  member_item_add: a => { a.p_items.forEach(x => { S.items = S.items.filter(y => y.key !== x.key).concat({...x, mark: null, created_at: new Date(1e12 + 1000 * at++).toISOString()}); }); return 1; },
  member_item_remove: a => { S.items = S.items.filter(y => !a.p_keys.includes(y.key)); return 1; },
  member_note_set: a => { S.notes = [{signal: a.p_signal, status: a.p_status, memo: a.p_memo, updated_at: 'x'}]; return null; },
  member_note_list: () => S.notes,
  member_alert_status: () => ({enabled: S.mail, lang: 'ko', last_ok: null, lost_since: null, lost_count: 0, reason: null, lost: []}),
  member_alert_set: a => { S.mail = a.p_enabled; S.lang = a.p_lang; return {enabled: stuck ? !S.mail : S.mail, reason: null}; },
  member_data_clear: () => { S.mail = false; S.items = []; S.notes = []; return 3; }
};
let auth, optin = {data: {ok: true, status: 'none'}}, asked = [], stuck = false;
globalThis.document = {getElementById: () => ({getAttribute: k => k})};
globalThis.supabase = {createClient: () => ({
  auth: {onAuthStateChange: f => { auth = f; }},
  functions: {invoke: (fn, o) => { asked.push([fn, o.body]); return Promise.resolve(optin); }},
  rpc: (fn, args, opt) => { calls.push([fn, Object.keys(args), opt === undefined]); return Promise.resolve(fn === fail ? {error: {message: '가상제약 비밀'}} : {data: JSON.parse(JSON.stringify(FN[fn](args)))}); }
})};
%s
%s
(async () => {
  const D = GRM_MEMBER_DATA, out = {}, who = [];
  D.onSession(u => who.push(u && u.id));
  auth('INITIAL_SESSION', {user: {id: 'u1', email: 'x'}}); out.sync = who.length;
  await new Promise(r => setTimeout(r, 5)); auth('SIGNED_OUT', null); await new Promise(r => setTimeout(r, 5)); out.who = who;
  out.before = await D.registration();
  const f = await D.searchCompanies('가상'); out.found = f.map(c => [c.id, c.name_en, c.entps.length]); out.permits = f.map(c => [c.permits, c.recalls, c.actions]);
  out.dash = [];
  await D.register('번호없음'); out.dash = [S.items.map(x => x.key), f.find(c => c.id === '번호없음').entps.map(e => e.no)];
  await D.load(f[0]); await D.register('둘째'); await D.load(f[0]); await D.register('가상제약');
  out.items = S.items.map(x => [x.kind, x.key, x.label]);
  const c = (await D.registration()).company; out.company = [c.id, c.name, c.entps.map(e => e.no)];
  const s = await D.load(c); out.seen = seen.slice(); out.load = [s.products.length, s.total, s.stale, s.as_of, s.signals.map(x => x.hits.length)];
  out.detail = (await D.product('200000007')).docs;
  fail = 'mfds_permit_items_for_firm'; D.clear(); out.error = await D.load(c).then(() => 'ok', e => e.message); fail = '';
  const flip = on => D.setAlerts(on, 'en').then(r => r.enabled, e => e.blocked ? 'blocked' : 'failed'), saved = () => S.mail;
  out.mail = [(await D.alerts()).enabled];
  optin = {data: {ok: true, status: 'blocked_unsubscribed'}}; out.mail.push(await flip(true), saved());
  optin = {error: {message: 'x'}}; out.mail.push(await flip(true), saved());
  optin = {data: {ok: true, status: 'subscribed'}}; out.mail.push(await flip(true), saved(), S.lang);
  const q = asked.length; out.mail.push(await flip(false), saved(), asked.length - q);
  stuck = true; out.mail.push(await flip(false)); stuck = false;
  out.asked = [...new Set(asked.map(x => JSON.stringify(x)))]; delete S.lang; delete S.mail;
  const wipe = FN.member_data_clear; FN.member_data_clear = () => { const r = wipe(); delete S.mail; return r; };
  await D.unregister(); out.after = [S, await D.registration()];
  out.fns = [...new Set(calls.map(x => x[0]))].sort(); out.post = calls.every(x => x[2]);
  console.log(JSON.stringify(out));
})();
"""


# 표본의 상태마다 따로 띄운다 — 공고 다섯 건, 제품 500개 넘는 회사, 시그널 없는 회사, 불러오기 실패, 저장 실패.
STATES = r"""
globalThis.location = {hostname: 'localhost', search: '?mc=' + MODE};
%s
%s
(async () => {
  const D = GRM_MEMBER_DATA, P = GRM_MEMBER_PURE, out = {}, co = GRM_MEMBER_SAMPLE.db[MODE === 'none' ? 1 : 0].info;
  const s = await D.load(co).catch(() => null);
  if (!s) { console.log(JSON.stringify({failed: true})); return; }
  out.products = s.products.length; out.active = s.products.filter(p => p.status === 'active').length; out.signals = s.signals.length;
  out.linked = s.signals.filter(x => x.hits.length + x.ended.length).length;
  out.notices = s.signals.filter(x => x.stages).map(x => [x.hits.length, x.plan.tracks.length, x.plan.next_due, x.plan.tracks.reduce((n, t) => n + t.stages.length, 0), x.stages.length]);
  out.unlinked = s.signals.map(x => x.unlinked || 0).reduce((a, b) => a + b, 0);
  out.covered = Object.keys(s.covered).sort();
  out.cover224 = P.covered([{name: '식약처 허가 자료', ok_at: 'x'}, {name: '식약처 재평가 공고', ok_at: null}]);
  out.coverStale = P.covered([{name: 'a', kinds: ['own', 'cases'], stale: true}, {name: 'b', kinds: ['cases', 'regs']}]);
  out.dose = ['예시정5밀리그램', '예시시럽', '예시주250mg(가상성분)', '예시캡슐', '가상젤로다정500', '예시점안겔', '예시점안현탁액', '예시1호', '정제수'].map(n => (P.dose(n) || {}).ko || null);
  const one = (n, form) => { const h = P.judge({match: {actives: ['가'], form}}, P.product({item_seq: '1', item_name: n, cancel_name: '정상', main_ingr_raw: '가'})); return !!h; };
  out.form = [one('예시정5', '정제'), one('예시시럽', '정제'), one('예시1호', '정제'), one('예시시럽')];
  out.form2 = [one('예시카타플라스마', '첩부제'), one('예시플라스타', '경피흡수제'), one('예시정', '새제형'), one('예시정', '카타플라스마제'), one('예시액', '외용액제')];
  const src = GRM_MEMBER_SOURCE.listSignals;
  GRM_MEMBER_SOURCE.listSignals = c => src(c).then(r => ({...r, items: r.items.map(i => i.id === 'recall-own' ? {...i, url: null} : i)}));
  D.clear(); const ns = await D.load(co); GRM_MEMBER_SOURCE.listSignals = src;
  out.nourl = [ns.signals.some(x => x.id === 'recall-own'), !!ns.covered.own, s.signals.every(x => /^https:/.test(x.url))];
  const extra = async items => { GRM_MEMBER_SOURCE.listSignals = c => src(c).then(r => ({...r, items: r.items.concat(items)})); D.clear(); const x = await D.load(co); GRM_MEMBER_SOURCE.listSignals = src; return x; };
  const W = s.signals.find(x => x.id === 'action-firm'), U = {url: 'https://example.com/x', published: '2026-12-01', title: 't', src: 's'};
  out.whole = W ? [W.whole, W.own, W.hits.length] : null;
  const x = await extra([{...U, id: 'u1', kind_code: 'action', match: {}}, {...U, id: 'u2', kind_code: 'recall', match: {seqs: ['999999999']}}, {...U, id: 'u3', stages: [{key: 'a', due: '2027-01-01'}], match: {}},
    {...U, id: 'u4', ref: true, match: {actives: ['없는성분']}}, {...U, id: 'u5', kind_code: 'action', reach: ['gmp_cert'], forms: ['주사제'], match: {}, url: null}, {...U, id: 'u6', kind_code: 'recall', match: {check_seqs: [s.products[0] && s.products[0].seq]}},
    {...U, id: 'u7', kind_code: 'action', reach: ['new_code'], match: {}}, {...U, id: 'u8', kind_code: 'action', scope: '공고 대상', match: {}}]);
  const lp = GRM_MEMBER_SOURCE.listProducts; GRM_MEMBER_SOURCE.listProducts = c => lp(c).then(r => ({...r, total: 0, rows: []}));
  const e = await extra([{...U, id: 'u9', kind_code: 'recall', reach: ['unlisted_item'], unlisted_items: ['예시환'], match: {}}]); GRM_MEMBER_SOURCE.listProducts = lp; D.clear();
  out.off = [e.signals.filter(y => y.id === 'u9').map(y => y.off), e.products];
  out.newcode = x.signals.filter(y => y.id === 'u7').map(y => [y.firmwide, y.whole])[0];
  out.lost = [s.lost, x.lost, Object.keys(x.covered).sort(), x.signals.filter(y => /^u/.test(y.id)).map(y => [y.id, y.own])];
  out.changes = s.changes.map(c => c.kind);
  out.signals = s.signals.length;
  const p = (a, b, c, st) => ({name: 'x', status: st || 'active', permit_date: a, change_date: b, ended: c});
  out.pure = P.changes([p('2026-12-20', '2026-12-20', ''), p('2026-11-01', '2026-12-01', ''), p('2010-01-01', '2026-11-29', ''), p('2010-01-01', '', '2026-12-10', 'withdrawn'), p('2010-01-01', '2026-12-28', '2026-01-10', 'withdrawn'), p('2027-01-05', '', '')], '2026-12-29').map(c => [c.kind, c.date]);
  console.log(JSON.stringify(out));
})();
"""


def _pure(body):
    r = subprocess.run([shutil.which("node"), "-"], input=DATA + "\nconst P = GRM_MEMBER_PURE;\n" + body, capture_output=True, text=True, encoding="utf-8", timeout=30)
    if r.returncode:
        raise AssertionError(r.stderr[-1500:])
    return json.loads(r.stdout)


def _state(mode):
    r = subprocess.run([shutil.which("node"), "-"], input=f"const MODE={json.dumps(mode)};" + STATES % (DATA, SAMPLE),
                       capture_output=True, text=True, encoding="utf-8", timeout=60)
    if r.returncode:
        raise AssertionError(r.stderr[-1500:])
    return json.loads(r.stdout)


@unittest.skipUnless(shutil.which("node"), "node 없음")
class StateTest(unittest.TestCase):
    def test_renewal_lines_past_dates_have_no_next_due(self):
        # 245 갱신 신청 기한: 날짜마다 한 줄. 지난 날짜는 다가오는 기한(next_due)이 없어 90일 칸·갈래 수에 들지 않는다
        o = _state("renew")
        r = [n for n in o["notices"] if n[4] == 1 and n[0] > 0]
        self.assertEqual(len(r), 57)
        self.assertEqual(sum(n[2] is None for n in r), 18)
        self.assertEqual(sum(n[0] for n in r), 164)

    def test_past_and_later_renewals_fold_into_one_line_each(self):
        # 지난 날짜, 90일 넘게 남은 날짜는 각각 한 줄로 접는다. 90일 안의 갱신만 90일 칸·갈래 수·차례에 든다
        self.assertIn('past = function (b) { return renew(b) && !b.g.plan.next_due; }', UI)
        self.assertIn('later = function (b) { return renew(b) && b.g.plan.next_due && daysTo(b.g.plan.next_due) > SOON; }', UI)
        self.assertIn('out.term = out.term.filter(function (b) { return !past(b) && !later(b); });', UI)
        self.assertIn('renewFold("renew-later", s.renewLater, "다가오는 갱신 신청 기한 "', UI)
        self.assertIn('renewFold("renew-past", s.renewPast, "지난 갱신 신청 기한 "', UI)
        self.assertIn('ko + N(l.length) + "건", T("품목 " + N(n) + "개"', UI)

    def test_five_notices_on_one_company(self):
        o = _state("five")
        self.assertEqual(len(o["notices"]), 5)
        for hits, tracks, _, shown, stages in o["notices"]:
            self.assertGreater(hits, 0)
            self.assertIn(tracks, (2, 3))
            self.assertEqual(shown, stages)          # 어떤 단계도 빠뜨리지 않는다
        self.assertEqual(sum(n[2] is None for n in o["notices"]), 1)   # 날짜가 모두 지난 공고도 남는다
        self.assertEqual(o["unlinked"], 1)

    def test_a_company_with_more_than_500_products(self):
        o = _state("home")
        self.assertGreater(o["active"], 500)
        self.assertGreater(o["products"], o["active"])
        self.assertEqual(o["changes"], ["new", "ended"])

    def test_a_company_without_signals(self):
        o = _state("none")
        self.assertEqual((o["products"], o["linked"]), (9, 0))

    def test_zero_is_said_only_for_what_was_checked(self):
        # 224 함수가 지금 주는 두 자료로는 회수·처분과 다른 회사 사례를 확인하지 않는다 — 0 이라고 적지 않는다.
        o = _state("none")
        self.assertEqual(o["covered"], ["cases", "own", "regs"])      # 재평가 공고는 확인 시각이 없다
        self.assertEqual((o["cover224"], o["coverStale"]), ({}, {"regs": True}))
        self.assertIn('T("조회 실패", "Not loaded")', UI)
        self.assertIn("concat(state.total ? [[term, ok.term], [regs, ok.regs], [KIND.cases, ok.cases]] : [])", UI)      # 허가 제품이 없는 회사에는 제품으로 세는 0 을 적지 않는다

    def test_a_recall_is_matched_down_to_the_dosage_form(self):
        o = _state("home")
        self.assertEqual(o["dose"], ["정제", "시럽제", "주사제", "캡슐제", "정제", None, "점안제", None, None])
        self.assertEqual(o["form"], [True, False, True, True])      # 제형을 모르면 빼지 않는다
        self.assertIn('(same ? g.form : "품목")', UI)
        self.assertEqual(o["form2"], [True, True, True, False, True])   # 카타플라스마도 첩부제, 모르는 제형 이름이면 빼지 않는다

    def test_past_rules_do_not_sit_above_new_notices(self):
        got = _pure("""const day = n => new Date(Date.now() + 9 * 3600000 + n * 86400000).toISOString().slice(0, 10);
          const l = [["지난 시행일", -150, -900], ["새 공고", null, -1], ["먼 시행일", 200, -300], ["가까운 시행일", 20, -400], ["옛 공고", null, -400]]
            .map(x => ({ id: x[0], due: x[1] === null ? null : day(x[1]), published: day(x[2]) }));
          console.log(JSON.stringify(l.sort(P.byRule).map(x => x.id)));""")
        self.assertEqual(got, ["가까운 시행일", "먼 시행일", "새 공고", "지난 시행일", "옛 공고"])
        # 급한 기한과 처분이 맨 앞, 새로 나온 것이 그다음, 나머지가 뒤
        order = [UI.index('[["soon", T(SOON'), UI.index('["fresh", T("최근 "'), UI.index('["else", soon.length')]
        self.assertEqual(order, sorted(order))
        self.assertIn("fresh.sort(function (a, b) { return rank(a) - rank(b) || newest(a.g, b.g); });", UI)   # 회사 자신의 회수·처분이 새것 가운데 맨 위

    def test_reference_rules_never_push_domestic_notices_down(self):
        body = UI[UI.index("  function split(all)"):UI.index("  // 다가오는 날짜 — 기한")]
        got = subprocess.run([shutil.which("node"), "-"], input="""const SOON = 90, NEW = 30, N = String, T = a => a, daysTo = d => Math.round((Date.parse(d) - Date.parse("2026-12-30")) / 864e5);
          const near = b => b.due ? { at: b.due, soon: daysTo(b.due) <= SOON } : null, when = g => [g.published], newest = (a, b) => a.published < b.published ? 1 : a.published > b.published ? -1 : 0;
          """ + body + """
          const b = (id, sort, published, due) => ({ id, sort, due, g: { published } });
          const l = [b("참고1", "limit", "2026-12-29"), b("참고2", "limit", "2026-12-20"), b("국내", "regs", "2026-12-15"), b("자기 회수", "own", "2026-12-10"), b("사례", "cases", "2026-12-20"),
            b("옛 참고", "limit", "2026-10-01"), b("옛 국내", "regs", "2026-02-01"), b("먼 기한", "term", "2026-01-01", "2027-09-01"), b("기한", "term", "2026-01-01", "2027-01-20")];
          process.stdout.write(JSON.stringify(split(l).map(x => x[2].map(y => y.id))));""", capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(got.returncode, 0, got.stderr)
        self.assertEqual(json.loads(got.stdout), [["기한"], ["자기 회수", "사례", "국내", "참고1", "참고2"], ["먼 기한", "옛 국내", "옛 참고"]])
        self.assertIn('b.sort !== "limit"; }).length + REFS)', UI)      # 새로 나온 것에서 참고 규제는 세 줄까지, 나머지는 '더 보기'

    def test_repeated_notices_make_one_row_and_keep_every_date(self):
        got = _pure("""const g = (id, title, published, x) => Object.assign({ id, title, published, auto: true, kind: "성분별 주의정보" }, x);
          const cert = (id, due) => ({ id, title: "완제의약품 GMP 적합판정서 만료 예정", kind_code: "cert", published: "2026-01-01", plan: { next_due: due } });
          const l = [g("a1", "「가상 성분 지정에 관한 규정」 일부개정고시", "2025-12-23"), g("b", "「다른 가상 규정」 일부개정고시", "2026-02-01"), g("a2", "「가상 성분 지정에 관한 규정」 일부개정고시", "2026-12-15"),
            g("c1", "2026년 4월 가상 선정 공고", "2026-04-28", { kind: "대조약" }), g("c2", "2026년 8월 가상 선정 공고", "2026-08-28", { kind: "대조약" }),
            g("d", "「가상 성분 지정에 관한 규정」 일부개정고시", "2026-12-15", { auto: false }), cert("e1", "2027-03-28"), cert("e2", "2027-03-28"), cert("e3", "2028-03-28")];
          console.log(JSON.stringify(P.bundle(l).map(b => [b.list.map(x => x.id), b.name, b.many])));""")
        self.assertEqual(got, [[["a2", "a1"], "「가상 성분 지정에 관한 규정」", True], [["b"], "", False], [["c2", "c1"], "", True], [["d"], "", False],
                               [["e1", "e2"], "", True], [["e3"], "", False]])
        # 숫자는 보이는 줄 수, 묶음 상세는 하나하나의 날짜·원문·제품을 모두 보인다
        self.assertIn('item(x[0], x[1], s[x[0]].length)', UI)
        body = UI[UI.index("function bundleView(b)"):UI.index("function bundleView(b)") + 1700]
        for part in ("b.list.map(function (g)", "original(g)", "prods(g, all, 12)", "because(g)", "g.published"):
            self.assertIn(part, body)

    def test_a_recall_elsewhere_is_not_labelled_like_an_own_recall(self):
        got = _pure("""const k = x => P.docKind(x).join("|"); console.log(JSON.stringify([k({ kind_code: "recall" }), k({ kind_code: "case", ref: true })]));""")
        self.assertEqual(got, ["식약처 회수|MFDS recall", "식약처 회수(동일 성분)|MFDS recall, same ingredient"])
        self.assertIn('(b.sort === "own" ? " mc-lo" : "")', UI)

    def test_the_kind_is_the_agency_and_the_document(self):
        # 원천의 종류 이름에는 주제가 섞여 온다(12-31 운영의 값 전부)
        mf = "https://www.mfds.go.kr/brd/%s/view.do?seq=1"
        rows = [({"kind_code": "ingredient", "kind": k, "src": "식약처", "url": mf % b}, want) for k, b, want in (
            ("동등성 가이드라인", "m_1060", "식약처 가이드라인"), ("성분별 주의정보", "m_207", "식약처 고시"), ("성분별 주의정보", "m_76", "식약처 공고"), ("대조약", "m_76", "식약처 공고"),
            ("국가필수의약품", "m_76", "식약처 공고"), ("소량포장단위", "m_76", "식약처 공고"), ("의약품 표준제조기준", "m_207", "식약처 고시"), ("행정예고, 오·남용우려의약품 지정", "m_209", "식약처 행정예고"))]
        rows += [({"kind_code": "reevaluation", "kind": "의약품 재평가", "src": "식약처 공고 제2026-491호", "url": mf % "m_76"}, "식약처 공고"),
                 ({"kind_code": "ingredient", "kind": "대한민국약전", "src": "식약처", "title": "「대한민국약전」 일부개정고시", "url": "https://example.com/1"}, "식약처 고시"),
                 ({"kind_code": "gmp_notice", "kind": "GMP 고시", "src": "식약처", "title": "의약품 제조 및 품질관리에 관한 규정"}, "식약처 고시"),
                 ({"kind_code": "ingredient", "kind": "원료 규제", "src": "미국약전(USP)"}, "미국약전(USP) 공지"),
                 ({"kind_code": "ingredient", "kind": "미국 연방관보", "src": "FDA", "url": "https://www.federalregister.gov/documents/1"}, "미국 연방관보"),
                 ({"kind_code": "ingredient", "kind": "초안, 동등성 가이드라인", "src": "EMA"}, "EMA 가이드라인 초안"), ({"kind_code": "ingredient", "kind": "동등성 가이드라인", "src": "EMA"}, "EMA 가이드라인"),
                 ({"kind_code": "limit", "id": "ema-nitrosamine:1", "kind": "참고 규제"}, "EMA 니트로사민 허용량 표"), ({"kind_code": "limit", "id": "ema-signal:1"}, "EMA 안전성 권고"), ({"kind_code": "limit", "id": "mhra:1"}, "MHRA 안전성 안내"),
                 ({"kind_code": "cert"}, "식약처 GMP 적합판정서"), ({"kind_code": "reexam"}, "식약처 재심사"), ({"kind_code": "renewal"}, "식약처 품목허가 갱신"),
                 ({"kind_code": "inspection"}, "식약처 GMP 실사"), ({"kind_code": "action"}, "식약처 행정처분"), ({"ref": True, "kind": "원료 시험", "src": "FDA 경고서한, 21 CFR 211.84(a)"}, "FDA 경고서한")]
        got = _pure("console.log(JSON.stringify(" + json.dumps([r[0] for r in rows], ensure_ascii=False) + ".map(x => P.docKind(x)[0])));")
        self.assertEqual(got, [r[1] for r in rows])

    def test_a_notice_on_most_products_does_not_pick_them(self):
        # 정상 품목의 30% 이상이면서 20개 이상에 걸린 공고만 거르개에서 뺀다. 회수·처분은 빼지 않고, 걸린 품목 수는 그대로다
        got = _pure("""const go = async (total, n, kind_code, over) => {
            const rows = Array.from({length: total}, (_, i) => ({item_seq: String(1000 + i), item_name: "예시정" + i, cancel_name: i < total - 5 ? "정상" : "취하"}));
            const sig = Object.assign({id: "n:1", kind_code, kind: "공고", title: "예시 공고", src: "식약처", url: "https://example.com/1", published: "2026-12-01", auto: kind_code !== "recall" && kind_code !== "action", match: {[kind_code === "case" ? "case_seqs" : "seqs"]: rows.slice(0, n).map(r => r.item_seq)}}, over);
            globalThis.GRM_MEMBER_SOURCE = {listProducts: async () => ({total, as_of: "", rows}), listSignals: async () => ({sources: [], items: [sig]}), docPages: async () => null};
            const st = await globalThis.GRM_MEMBER_DATA.load({id: [total, n, kind_code].join(), name: "예시제약", entps: []}), v = st.signals[0];
            return [v.wide, v.hits.length, Object.keys(st.bySeq).length]; };
          (async () => console.log(JSON.stringify([await go(105, 30, "notice"), await go(105, 29, "notice"), await go(45, 20, "notice"), await go(45, 19, "notice"), await go(105, 60, "recall"), await go(105, 60, "action"), await go(105, 60, "case")])))();""")
        self.assertEqual(got, [[True, 30, 30], [False, 29, 29], [True, 20, 20], [False, 19, 19], [False, 60, 60], [False, 60, 60], [False, 60, 60]])
        # 두 목록 화면이 같은 기준으로 가르고, 줄에는 그 공고도 적는다
        self.assertEqual(UI.count("return picked(p).length; })"), 2)
        self.assertEqual(UI.count("return !picked(p).length; })"), 2)
        self.assertIn("withSig ? [recent(p).map(", UI)

    def test_a_strength_cut_before_its_bracket_is_closed(self):
        got = _pure("""console.log(JSON.stringify(["2MG(0.05ML", "300MG/2ML (150MG/ML", "300MG/2ML (150MG/ML)", "5 mg/1", "", null].map(globalThis.GRM_MEMBER_DATA.strength)));""")
        self.assertEqual(got, ["2MG(0.05ML)", "300MG/2ML (150MG/ML)", "300MG/2ML (150MG/ML)", "5 mg", "", ""])

    def test_a_permit_shared_with_an_affiliate_is_summed_up_again(self):
        got = _pure("""const it = (key, s, unmarked) => ({ permit_no: "ANDA1", name: "Yesi", unmarked, products: [{ source: "us_ndc", product_key: key, form: "TABLET", ingredients: ["A"], strengths: [s] }] });
          const l = (own, i) => ({ country: "US", holder: "H", own, status: "active", items: [i] });
          const st = { sources: [], covered: {}, lost: {}, signals: [], bySeq: {}, total: 1 };
          P.widen(st, { foreign: { lists: [l(true, it("1-1", "5 mg/1", true)), l(false, it("2-1", "10 mg/1", false))], signals: { items: [] } } });
          const p = st.foreign.products; console.log(JSON.stringify([p.length, p[0].products.length, p[0].unmarked, p[0].actives.map(a => a.strengths.length)]));""")
        self.assertEqual(got, [1, 2, False, [2]])

    def test_kits_and_forms_as_the_real_data_sends_them(self):
        # 키트·일부 바이오 제품은 ingredients 가 빈 배열이고 strengths 에 빈 글자나 null 이 온다(249 의 운영 답)
        got = _pure("""const go = (form, ingredients, generic) => { const st = { sources: [], covered: {}, lost: {}, signals: [], bySeq: {}, total: 1 };
            P.widen(st, { foreign: { lists: [{ country: "US", own: true, status: "active", items: [{ permit_no: null, kind: "OTC MONOGRAPH DRUG", name: "Yesi", generic, products: [{ source: "us_ndc", product_key: "1-1", form, route: [], ingredients, ingredient_ids: [], strengths: ingredients.map(() => null) }] }] }], signals: { items: [] } } });
            const p = st.foreign.products[0]; return [p.actives.map(a => a.name), p.dose && p.dose.ko]; };
          console.log(JSON.stringify([go("KIT", [], "A and B"), go(null, [], null), go("SPRAY, METERED", ["A"], "B"), go("CLOTH", ["A"], "")]));""")
        self.assertEqual(got, [[["A and B"], "키트"], [[], None], [["A"], "스프레이제"], [["A"], "Cloth"]])

    def test_a_company_abroad_is_never_told_zero_or_none_without_a_source(self):
        body = UI[UI.index("function landText("):UI.index("function head(")]
        self.assertIn('filter(function (k) { return listed(k).length; })', body)      # 0 개는 적지 않는다
        self.assertIn('!p.permit_no; }) ? T("품목 "', body)                            # 허가번호 없는 품목이 섞이면 '허가 품목'이라 하지 않는다
        self.assertIn("if (land && !zero.length) out.push(any || !mineL.length ? null : ", UI)           # EU 회사는 조회하는 자료가 없다 — '해당 사항 없음' 대신 품목

    def test_a_late_fda_source_is_not_read_as_none(self):
        got = _pure("""const go = checked => { const st = { sources: [], covered: {}, lost: {}, signals: [], bySeq: {}, total: 1 };
            P.widen(st, { foreign: { lists: [{ country: "US", holder: "H", own: true, status: "active", items: [{ permit_no: "ANDA1", name: "Y", products: [] }] }], signals: { items: [], checked } } });
            return [st.foreign.checks && st.foreign.checks.filter(x => x.late).map(x => x.kind), !!st.covered.us_recall, !!st.covered.us_firm, st.foreign.checks && st.foreign.checks.filter(x => x.none).map(x => x.kind)]; };
          const ok = { at: "2026-12-31T22:00:00+00:00", late: false }, all = { fda_483: ok, fda_warning_letter: ok, fda_recall: ok, fda_import_alert: { at: "2026-12-31", late: false } };
          console.log(JSON.stringify([go(undefined), go(null), go(all), go({ ...all, fda_recall: { at: "2026-12-20T22:00:00+00:00", late: true } }), go({ ...all, fda_483: { at: null, late: true } })]));""")
        self.assertEqual(got, [[None, True, True, None], [None, True, True, None], [[], True, True, []], [["fda_recall"], False, True, []], [[], True, False, ["fda_483"]]])
        # 기록이 없는 자료(at 이 null)는 원천이 late 로 줘도 '조회 실패'가 아니고, 0 이라고도 적지 않는다
        self.assertIn('x.none ? "" : seenAt(x)', UI)
        self.assertIn("return !norecord(!i);", UI)

    def test_fda_check_dates_are_korean_dates_in_one_shape(self):
        """앞의 셋은 UTC 시각, 수입경보는 날짜로 온다. 화면에는 모두 한국 날짜 하나로 적는다(08:00 KST 는 UTC 로 전날이다)."""
        stamp = UI[UI.index("  function stamp("):UI.index("  function cname(")]
        at = UI.index("var seenAt = ")
        got = _pure("const EN = false;" + stamp + UI[at:UI.index("\n", at)] + """
          console.log(JSON.stringify(["2026-12-31T23:00:46.747626+00:00", "2027-01-01", "2026-12-31T14:59:59+00:00"].map(v => seenAt({ at: v }))));""")
        self.assertEqual(got, ["2027-01-01", "2027-01-01", "2026-12-31"])

    def test_the_import_alert_line_says_when_the_list_was_checked(self):
        # 249 는 수입경보에만 확인일을 준다. 483·경고서한 줄에는 날짜를 지어 붙이지 않는다
        self.assertIn('row(T("FDA 수입경보", "FDA import alerts"), alerted())', UI)
        self.assertIn('row(T("FDA 483·경고서한", "FDA 483s and warning letters"))', UI)
        self.assertIn("state.signals.reduce(function (m, g) { return (g.listed_as_of", UI)

    def test_the_period_of_an_action_is_read_from_its_text(self):
        got = _pure("""const a = (title, lines, x) => P.period(Object.assign({ own: true, kind_code: "action", title, lines: (lines || []).map(t => ({ text: t })) }, x));
          console.log(JSON.stringify([a("[행정처분] 가상 업무정지 1개월(2026.11.9.~2026.12.8.) — 예시제약"), a("x", ["제조업무정지(2026-11-18 ~ 2026-12-02)", "제조업무정지(2026. 12. 3. ~ 2027. 1. 2.)"]), a("[행정처분] 경고 — 예시제약"), a("업무정지(2026.11.9.~2026.12.8.)", [], { own: false })]));""")
        self.assertEqual(got, [{"from": "2026-11-09", "to": "2026-12-08"}, {"from": "2026-12-03", "to": "2027-01-02"}, None, None])

    def test_an_action_with_several_or_shortened_periods(self):
        got = _pure("""const a = (title, today) => P.period({ own: true, kind_code: "action", title, lines: [] }, today), many = "[행정처분] 제조업무정지(2026. 5. 4. ~ 2026. 6. 3.): 가상정\\n제조업무정지(2026. 9. 2. ~ 2026. 10. 1.): 예시정";
          console.log(JSON.stringify([a(many, "2026-05-20"), a(many, "2026-07-01"), a(many, "2026-12-01"), a("업무정지 3일(2026. 11. 23. ~ 25.)"), a("업무정지(2026. 11. 23. ~ 12. 7.)"), a("업무정지(2026.11.9.~2026.12.8.)")]));""")
        first, second = {"from": "2026-05-04", "to": "2026-06-03"}, {"from": "2026-09-02", "to": "2026-10-01"}
        self.assertEqual(got, [first, second, second, {"from": "2026-11-23", "to": "2026-11-25"}, {"from": "2026-11-23", "to": "2026-12-07"}, {"from": "2026-11-09", "to": "2026-12-08"}])

    def test_the_company_with_the_very_name_comes_first(self):
        got = _pure("""const l = [{ name: "가상제약바이오" }, { name: "(주)가상제약", name_en: "Gasang Pharm. Co., Ltd." }, { name: "가상제약헬스" }], n = q => P.sameFirst(l, q).map(x => x.name);
          console.log(JSON.stringify([n("가상제약"), n("gasang pharm"), n("가상")]));""")
        kept = ["가상제약바이오", "(주)가상제약", "가상제약헬스"]
        self.assertEqual(got, [["(주)가상제약", "가상제약바이오", "가상제약헬스"]] * 2 + [kept])

    def test_removing_the_company_forgets_the_last_load(self):
        self.assertIn('D.unregister().then(function () { company = null; state = null; mark("");', UI)

    def test_a_maker_not_matched_to_fda_is_not_told_everything_was_checked(self):
        self.assertIn('norecord(true) || norecord(false) : hasMade())', UI)

    def test_the_chosen_type_survives_back_and_reload(self):
        self.assertIn('if (at) return { v: "signals", f: at[1] };', UI)          # 주소에서 읽는다
        self.assertIn('a.setAttribute("aria-current", "true")', UI)              # 고른 것을 낭독기에 알린다
        self.assertIn('el("a", { "class": "mc-fi", href: "#" + v', UI)           # 링크라 키보드로 닿는다
        self.assertIn('all.length <= FEW', UI)                                  # 몇 건뿐이면 거르기도 묶음 제목도 없다

    def test_an_action_title_leaves_out_the_calculation_and_the_product_list(self):
        got = _pure("""const h = (title, kind_code = "action") => P.headline({ title, kind_code });
          console.log(JSON.stringify([
            h("[행정처분] ○ 해당 품목 판매업무정지 3개월을 갈음한 과징금 1,000원\\n  - (과징금 산정) 예시액 = 1일당 10 x 90일\\n○ 해당 품목 판매업무정지 3개월(2026. 5. 6. ~ 2026. 8. 5.)\\n  * (대상품목) 예시정, 예시캡슐\\n     예시액"),
            h("[행정처분] ○ 해당 제형* 제조업무정지 15일\\n * 해당 제형: 첩부제 — 예시제약(주)"), h("[행정처분] 경고 — 예시제약(주)"), h("[회수] 예시정(1→\\n5) — 예시제약(주)", "recall")]));""")
        self.assertEqual(got, ["[행정처분] 해당 품목 판매업무정지 3개월을 갈음한 과징금 1,000원, 해당 품목 판매업무정지 3개월(2026. 5. 6. ~ 2026. 8. 5.)",
                               "[행정처분] 해당 제형* 제조업무정지 15일\n* 해당 제형: 첩부제 — 예시제약(주)", "[행정처분] 경고 — 예시제약(주)", "[회수] 예시정(1→\n5) — 예시제약(주)"])

    def test_the_detail_shows_every_case_and_the_suspension_period(self):
        self.assertIn('g.kind_code === "case" && (g.cases || []).length ? sec(caseCount(g), caseList(g.cases))', UI)
        self.assertEqual(UI.count("(g.lines || []).map("), 3)          # 목록과 상세 모두 정지 기간을 적는다. 나머지 하나는 처분 범위(reach)
        self.assertIn("list.length <= MANY ? rows1(list)", UI)         # 수백 개 제품은 50개 뒤를 접는다

    def test_automatic_notice_says_why_it_is_here(self):
        """저절로 이은 공고(237): 회수·처분이 아니라 원료 규제로 가고, 이어진 이름은 제목 아래에, 공고의 비고는 그 제품 옆에 적는다."""
        r = subprocess.run([shutil.which("node"), "-"], input=DATA + """
const P = GRM_MEMBER_PURE, p = { seq: "1", name: "가상정", status: "active", actives: [], excipients: [] };
const go = x => { const h = P.judge(Object.assign({ id: "auto:x", match: { seqs: ["1"] } }, x), p); return h && [h.field, h.names, !!h.own, h.note]; };
process.stdout.write(JSON.stringify([go({ auto: true, via: { 1: ["적색3호"] }, via_role: "excipient" }), go({ auto: true, via: { 1: ["대조약 취소"] }, via_role: "note" }), go({ auto: true }), go({})]));""",
                           capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout), [["excipient", ["적색3호"], False, ""], ["product", [], False, "대조약 취소"], ["product", [], False, ""], ["product", [], True, ""]])
        self.assertEqual(UI.count("because(g)"), 4)                       # 정의, 목록의 제목 바로 아래, 묶음 상세, 상세
        self.assertIn('"open|" + g.id)), koTitle(g), because(g),', UI)
        self.assertIn("body, drafts(g)", UI)                              # 고시 줄 아래에 접힌 행정예고
        self.assertEqual(UI.count('h.note ? ko("small", "mc-cut", h.note)'), 2)

    def test_dosage_forms_follow_the_pharmacopoeia(self):
        # 이름은 가상이고 끝말만 실제 제품명에서 본 것이다. None 은 뜻이 갈려 모르는 제형으로 두는 말.
        want = {"예시플라스타": "첩부제", "예시카타플라스마": "첩부제", "예시패취10": "첩부제", "예시로션": "로션제", "예시엑스산": "산제", "예시산제": "산제", "예시환": "환제", "예시트로키": "트로키제",
                "예시점이액": "점이제", "예시점비액": "점비제", "예시나잘스프레이": "점비제", "예시비강분무액": "점비제", "예시흡입액": "흡입제", "예시흡입용캡슐": "흡입제", "예시흡입에어로솔": "흡입제",
                "예시관류액": "관류제", "예시관류용멸균생리식염수": "관류제", "예시복막투석액": "투석제", "예시관장액": "관장제", "예시안연고": "안연고제", "예시점안액0.5%": "점안제", "예시외용에어로솔": "에어로솔제",
                "예시연조엑스": "엑스제", "예시유동엑스": "유동엑스제", "예시팅크": "틴크제", "예시껌2mg": "껌제", "예시구강붕해필름": "구강용해필름", "예시프리필드시린지": "주사제", "예시시린지주": "주사제",
                "도네페질정": "정제", "예시건조시럽": "시럽제", "예시외용액": "액제", "예시크림": "크림제",
                "예시구강스프레이액": None, "예시스프레이": None, "예시에어로솔": None, "예시식염수액": None, "예시유액": None, "예시소프트겔": None, "예시나잘연고": None, "예시가루": None, "예시파스": None, "예시엑스": None,
                "예시염산": None, "예시탄력밴드": None, "예시병원": None}
        got = _pure("const n = %s; console.log(JSON.stringify([n.map(x => (P.dose(x) || {}).ko || null), ['첩부제', '카타플라스마제', '경피흡수제', '경질캡슐제', '외용액제', '점비액제', '정제', '새제형', ''].map(P.formName), P.doses]));" % json.dumps(list(want)))
        self.assertEqual(dict(zip(want, got[0])), want)
        self.assertEqual(got[1], ["첩부제", "첩부제", "첩부제", "캡슐제", "액제", "점비제", "정제", "", ""])
        self.assertTrue(all(v in got[2] for v in want.values() if v))

    def test_a_signal_without_a_source_link_is_not_shown(self):
        o = _state("home")
        self.assertEqual(o["nourl"], [False, False, True])          # 뺀 갈래는 0 이라고 하지 않는다

    def test_an_action_on_the_whole_company_is_shown(self):
        o = _state("home")
        self.assertEqual(o["whole"], [["firm"], True, 0])           # 이어진 제품이 없어도 회수·처분에 남는다
        self.assertNotIn("return x.firmwide; }).concat(", UI)   # 차례는 공개일 하나로
        for word in ("업체 전체", "전 제조업무정지", "GMP 적합판정", "처분 범위"):
            self.assertIn(word, UI)
        self.assertEqual(o["newcode"], [True, []])                  # 모르는 코드는 제목과 원문만. 코드를 적지 않는다
        self.assertIsNone(_state("none")["whole"])                  # 다른 회사에는 나오지 않는다

    def test_a_recall_on_a_product_outside_the_licence_list_is_shown_by_its_own_name(self):
        got = _pure("""const v = x => { const s = P.signalView({kind_code: 'recall', match: {}, ...x}, []); return [s.own, s.unlisted, s.firmwide, s.whole, s.off]; };
          console.log(JSON.stringify([v({reach: ['unlisted_item'], unlisted_items: ['예시과립', ' 예시과립 ', '', '예시환']}), v({reach: ['firm', 'unlisted_item'], unlisted_items: ['예시환']}), v({reach: ['unlisted_item']}), v({reach: ['firm'], unlisted_items: ['예시환']}), v({ref: true, reach: ['unlisted_item'], unlisted_items: ['예시환']})]));""")
        self.assertEqual(got[0], [True, True, False, [], ["예시과립", "예시환"]])     # 회사 단위로 치지 않는다
        self.assertEqual(got[1], [True, True, True, ["firm"], ["예시환"]])
        self.assertEqual(got[2], [True, True, False, [], []])                       # 이름을 몰라도 버리지 않는다
        self.assertEqual(got[3][4], [])
        self.assertFalse(got[4][1])                                                 # 다른 회사 사례
        both = _pure("""const p = P.product({item_seq: '1', item_name: '예시정', cancel_name: '정상'}), s = P.signalView({kind_code: 'recall', match: {seqs: ['1']}, reach: ['unlisted_item'], unlisted_items: ['예시크림']}, [p]);
          console.log(JSON.stringify([s.hits.map(h => h.seq), s.off]));""")
        self.assertEqual(both, [["1"], ["예시크림"]])                                # 허가 제품과 한 원문에 있으면 한 줄에 둘 다
        self.assertEqual(_state("home")["off"], [[["예시환"]], []])                    # 허가 제품이 하나도 없는 회사에서도 남는다
        body = UI[UI.index("function offs(g, titled)"):UI.index("function long(g)")]
        self.assertNotIn("name(", body)                                             # 제품 화면으로 가는 링크가 없다
        self.assertNotIn("put(out.concat(bell)); return;", UI)                      # 제품이 없다고 화면을 끝내지 않는다

    def test_an_own_action_without_a_product_says_so(self):
        # 248: 회사 전체 처분으로 읽히지 않고, 제품을 지어내지 않는다
        got = _pure("""const v = r => { const s = P.signalView({kind_code: 'action', match: {}, reach: r}, []); return [s.own, s.firmwide, s.unplaced, s.whole]; };
          console.log(JSON.stringify([v(['unplaced']), v(['unplaced', 'api']), v(['unlisted_item', 'api']), v(['dosage_form', 'api'])]));""")
        self.assertEqual(got, [[True, False, True, []], [True, False, True, ["api"]], [True, False, False, ["api"]], [True, True, False, ["dosage_form", "api"]]])
        title = _pure("""const T = '[행정처분] ○ 해당 품목 제조업무정지 1개월\\n * (대상품목) 붙임 참조 — 예시제약(주)', h = r => P.headline(P.signalView({kind_code: 'action', title: T, match: {}, reach: r}, []));
          console.log(JSON.stringify([h(['unplaced']), h(['unlisted_item'])]));""")
        self.assertEqual(title[0], "[행정처분] 해당 품목 제조업무정지 1개월\n* (대상품목) 붙임 참조 — 예시제약(주)")   # 원문 그대로
        self.assertNotIn("붙임", title[1])
        self.assertIn("v.unlisted || v.unplaced || v.visit", DATA)                  # 화면에서 빠지지 않는다
        self.assertIn('T("대상 품목 미확인", "Product not identified")', UI)
        self.assertIn('T("원료의약품", "Active pharmaceutical ingredient")', UI)

    def test_the_sanctioned_company_is_named(self):
        got = _pure("""const p = P.product({item_seq: '1', item_name: '예시정', cancel_name: '정상'}), co = {name: '예시제약(주)', former: ['옛예시(주)'], entps: []};
          const f = (match, firm, x) => P.target(P.signalView({kind_code: 'action', title: '[행정처분] 해당 품목 제조업무정지 1개월' + firm, match, ...x}, [p]), co), S = {seqs: ['1']}, C = {check_seqs: ['1']};
          console.log(JSON.stringify([f(C, ' — 예시수탁(주)'), f(C, ' — 주식회사 예시제약'), f(S, ' — 예시수탁(주)'), f(S, ' — 예시제약(주)'), f(S, ' — 옛예시(주)'), f(C, ''), f(C, ' — 예시수탁(주)', {ref: true})]));""")
        self.assertEqual(got, ["예시수탁(주)", "주식회사 예시제약", "예시수탁(주)", "", "", "", ""])
        self.assertIn('sortOf(g) === "own" ? T("확인 필요"', UI)      # 회수·처분은 이름만 맞춘 것을 '맞춤'이라고 하지 않는다
        self.assertNotIn("허가 목록에 없는 제품", UI)
        self.assertIn('"허가 목록과 이름이 다른 품목"', UI)

    def test_the_scope_of_the_licence_data_is_always_stated(self):
        # 품목 범위(BASE·PBASE)와 회사 찾기 범위(baseText)를 가른다. 247 로 원료의약품 제조사도 회사 찾기에 나온다
        one = lambda head: re.findall(r'T\("([^"]+)", "([^"]+)"\)', re.search(r"  " + re.escape(head) + ".*", UI)[0])   # noqa: E731
        item, firm = one("var BASE =") + one("var PBASE ="), one("function baseText()")
        self.assertEqual((len(item), len(firm)), (2, 2))
        for ko, en in item:
            self.assertRegex(ko, "^품목은 .*기준. 한약제제·의약외품·원료의약품 제외$")
            self.assertRegex(en, "^Products: .*APIs excluded$")
        for ko, en in firm:
            self.assertRegex(ko, "^회사는 .*완제의약품 허가·GMP 적합판정서·수탁제조.*기준$")
            self.assertRegex(en, "^Companies: .*GMP certificates and contract manufacturing")
            self.assertNotIn("원료의약품", ko)
            self.assertNotIn("API", en)
        self.assertIn('ic("search")), base(state && lands().length ? PBASE : "")); }', UI)   # 품목 목록. 결과가 0건이어도 그대로 있다
        self.assertIn('T("검색", "Search"))), base(baseText()));', UI)    # 회사 찾기. 해외 회사를 찾는 방식이면 처음부터 그 범위를 적는다
        self.assertIn("function baseText() { return D.foreign() ? ", UI)
        self.assertIn('text === PBASE && q ? QPBASE : text || (q ? QBASE : BASE)); }', UI)   # 품목 목록과 조회 범위는 품목 기준. 의약외품 판이 들어온 뒤(253)에만 의약외품을 넣는다
        for head in ("var QBASE =", "var QPBASE ="):
            for ko, en in one(head):
                self.assertRegex(ko, "^품목은 .*완제의약품·의약외품 허가.*기준. 한약제제·원료의약품 제외$")
                self.assertRegex(en, "^Products: .*quasi-drug licences.*Herbal medicines and APIs excluded$")
        self.assertIn('if (tabless()) { if ((state.quasi || []).length) out.push(quasiPart(state.quasi)); out.push(dmfSec()); }', UI)   # 제품 탭이 없는 회사는 첫 화면에
        self.assertIn("state.total || state.foreign || state.sites ? null : base()]);", UI[UI.index("function coverage("):])   # 허가 품목이 없는 회사는 규제 현황의 조회 범위에 적는다
        self.assertIn('NOLIC = T("완제의약품 허가 없음"', UI)

    def test_held_records_are_told_apart_from_none(self):
        # 이어졌으나 아직 싣지 않은 회수·처분이 있으면 0 이라고 하지 않는다. 칸이 없거나 0 이면 없는 것이다.
        r = subprocess.run([shutil.which("node"), "-"], input=DATA + """
globalThis.GRM_MEMBER_SOURCE = {listProducts: async () => ({total: 0, rows: []}), getNotes: async () => ({}), listSignals: async () => ({sources: [{name: 'a', ok_at: new Date().toISOString(), kinds: ['own'], held: H}, {name: 'b', ok_at: null}], items: []})};
let H; (async () => { const o = []; for (H of [2, 0, undefined, null]) { GRM_MEMBER_DATA.clear(); const s = await GRM_MEMBER_DATA.load({id: 'x'}); o.push([s.held, !!s.covered.own]); } console.log(JSON.stringify(o)); })();""",
                           capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(json.loads(r.stdout or "null"), [[2, True], [0, True], [0, True], [0, True]], r.stderr[-800:])
        self.assertIn('zero = [[own, ok.own, state.held], [T("지적이 공개된 GMP 실사", "GMP inspections with published observations"), ok.inspection, state.held_visits]]', UI)
        self.assertIn('state.held || state.held_visits ? T("표시할 규제 정보 없음"', UI)

    def test_the_three_companies_shown_for_review(self):
        # 허가 제품 없음, 회수·처분 0건, 실사만 있음, 공개 준비 중
        for mode, at, want in (("nolic", 5, [0, 3, 0, 0]), ("zero", 1, [9, 0, 0, 0]), ("visit", 1, [9, 1, 1, 0]), ("held", 5, [0, 0, 0, 2])):
            r = subprocess.run([shutil.which("node"), "-"], input="globalThis.location = {hostname: 'localhost', search: '?mc=%s'};" % mode + DATA + SAMPLE +
                               "GRM_MEMBER_DATA.load(GRM_MEMBER_SAMPLE.db[%d].info).then(s => console.log(JSON.stringify([[s.products.length, s.signals.length, s.signals.filter(x => x.visit).length, s.held], s.signals.every(x => x.own), s.covered])));" % at,
                               capture_output=True, text=True, encoding="utf-8", timeout=30)
            self.assertEqual(json.loads(r.stdout or "null"), [want, True, {"own": True, "inspection": True}], mode + r.stderr[-600:])

    def test_a_source_without_a_check_time_is_never_called_checked(self):
        got = _pure("""const t = 'x', c = P.covered;
          console.log(JSON.stringify([c([{kinds: ['own'], ok_at: null}]), c([{kinds: ['own'], ok_at: t}, {kinds: ['inspection'], ok_at: null}]), c([{kinds: ['own'], ok_at: t}, {kinds: ['own'], ok_at: null}])]));""")
        self.assertEqual(got, [{}, {"own": True}, {}])
        self.assertIn("return !s.stale && s.ok_at; })", UI)

    def test_an_inspection_links_to_its_page_only_when_there_is_one(self):
        r = subprocess.run([shutil.which("node"), "-"], input=DATA + """
const D = GRM_MEMBER_DATA, row = d => ({id: d, kind_code: 'inspection', document_id: d, summary: '글', url: 'https://example.com/' + d, match: {}});
const S = globalThis.GRM_MEMBER_SOURCE = {listProducts: async () => ({total: 0, rows: []}), getNotes: async () => ({}), listSignals: async () => ({sources: [{name: 'a', ok_at: new Date().toISOString(), kinds: ['own'], held: 2}, {name: 'b', ok_at: null, kinds: ['inspection'], held: 3}], items: ['a', 'b/1', 'c'].map(row)})};
const go = async () => { D.clear(); const s = await D.load({id: 'x'}); return [s.held, s.held_visits, s.signals.map(x => [x.visit.slug, x.summary])]; };
(async () => { const o = [];
  S.docPages = async () => ({schema: 'grm-doc-pages/v1', document_ids: ['a'], slug_by_document_id: {'b/1': 'b-1'}}); o.push(await go());
  S.docPages = async () => { throw new Error('x'); }; o.push(await go()); console.log(JSON.stringify(o)); })();""",
                           capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(json.loads(r.stdout or "null"), [[2, 3, [["a", ""], ["b-1", ""], ["", ""]]], [2, 3, [["", ""]] * 3]], r.stderr[-800:])

    def test_238_contract_site_certificate_and_reexamination(self):
        r = subprocess.run([shutil.which("node"), "-"], input=DATA + """
const D = GRM_MEMBER_DATA, U = {url: 'https://example.com/x', title: 't', src: 's'}, now = new Date().toISOString(), old = '2020-01-01T00:00:00Z';
const S = globalThis.GRM_MEMBER_SOURCE = {listProducts: async () => ({total: 1, rows: [{item_seq: '300000001', item_name: '가상정', cancel_name: '정상'}]}), getNotes: async () => ({}), docPages: async () => null,
  listSignals: async () => ({sources: [{name: 'a', ok_at: now, kinds: ['own']}, {name: 'c', ok_at: old, late: LATE, kinds: ['term']}], items: [
    {...U, id: 'mfds-consign:1', kind_code: 'action', consign: true, several: ['300000001'], match: {seqs: ['300000001']}, published: '2026-12-01'},
    {...U, id: 'mfds-cert:1', kind_code: 'cert', site: '가상시 하나로 1', match: {}, stages: [{key: 'a', due: '2027-01-01'}]},
    {...U, id: 'mfds-reexam:1', kind_code: 'reexam', match: {seqs: ['300000001']}, stages: [{key: 'a', due: '2027-01-01'}]}]})};
let LATE = false;
const go = async v => { LATE = v; D.clear(); const s = await D.load({id: 'x'}); return [s.signals.map(x => [x.id, !!x.dated, x.hits.length]), s.sources.filter(x => x.stale).map(x => x.name), s.checked]; };
(async () => { const a = await go(false), b = await go(true); console.log(JSON.stringify([a[0], a[1], b[1], a[2] === now])); })().catch(e => { console.error(e); process.exit(1); });""",
                           capture_output=True, text=True, encoding="utf-8", timeout=30)
        # 한 달에 한 번 받는 판정서 자료는 원천이 준 late 로만 밀림을 가르고, 화면의 확인 시각을 옛날로 돌리지 않는다
        self.assertEqual(json.loads(r.stdout or "null"),
                         [[["mfds-consign:1", False, 1], ["mfds-cert:1", True, 0], ["mfds-reexam:1", True, 1]], [], ["c"], True], r.stderr[-800:])
        for t in ("위탁제조 품목 ", "제조소 2곳 이상", "Two or more sites", "원문 자료"):
            self.assertIn(t, UI)

    def test_245_renewal_deadline_and_licence_validity(self):
        r = subprocess.run([shutil.which("node"), "-"], input=DATA + """
const D = GRM_MEMBER_DATA, P = GRM_MEMBER_PURE, now = new Date().toISOString();
globalThis.GRM_MEMBER_SOURCE = {listProducts: async () => ({total: 1, rows: [{item_seq: '300000001', item_name: '가상정', cancel_name: '정상'}]}), getNotes: async () => ({}), docPages: async () => null,
  listSignals: async () => ({sources: [{name: 'v', ok_at: now, kinds: ['term']}], items: [
    {url: 'https://www.data.go.kr/data/15111775/openapi.do', title: '품목허가 갱신 신청 기한', src: '식약처', id: 'mfds-renew:2027-03-31', kind_code: 'renewal', published: null, match: {seqs: ['300000001']},
     stages: [{key: 'renewal', due: '2027-03-31', label: '갱신 신청 기한'}]}]})};
const row = {item_seq: '300000001', item_name: '가상정', cancel_name: '정상'};
const a = P.detail({...row, validity: {valid_until: '2027-09-30', renew_due: '2027-03-31', renew_due_raw: '20270331'}});
const b = P.detail({...row, validity: {valid_until: null, valid_until_raw: '허가일로부터 5년', renew_due: null, renew_due_raw: null}});
const c = P.detail(row);
(async () => { const s = await D.load({id: 'x'}), g = s.signals[0];
  console.log(JSON.stringify([g.id, !!g.dated, g.hits.map(h => h.seq), g.plan.next_due || null, [a.licence_until, a.renew_due], [b.licence_until, b.renew_due], [c.licence_until, c.renew_due]])); })().catch(e => { console.error(e); process.exit(1); });""",
                           capture_output=True, text=True, encoding="utf-8", timeout=30)
        # 자료에 적힌 날짜 그대로, 날짜로 읽히지 않으면 원문 글자. 자료가 없으면 칸이 비어 화면에 나오지 않는다
        self.assertEqual(json.loads(r.stdout or "null"),
                         ["mfds-renew:2027-03-31", True, ["300000001"], "2027-03-31", ["2027-09-30", "2027-03-31"], ["허가일로부터 5년", ""], ["", ""]], r.stderr[-800:])
        for t in ("품목허가 유효기간", "Licence valid until", "갱신 신청 기한", "Renewal application deadline"):
            self.assertIn(t, UI)

    def test_239_ema_table_is_reference_only(self):
        r = subprocess.run([shutil.which("node"), "-"], input=DATA + """
const D = GRM_MEMBER_DATA, now = new Date().toISOString(), p = (s, c) => ({item_seq: s, item_name: '가상정' + s, cancel_name: c || '정상'});
globalThis.GRM_MEMBER_SOURCE = {listProducts: async () => ({total: 2, rows: [p('300000001'), p('300000002')]}), getNotes: async () => ({}), docPages: async () => null,
  listSignals: async () => ({sources: [{name: 'ema', ok_at: '2020-01-01T00:00:00Z', late: true, kinds: ['limit']}, {name: 'a', ok_at: now, kinds: ['own', 'regs', 'term']}], items: [
    {url: 'https://example.com/x', title: 't', src: 's', id: 'ema-nitrosamine:2026-10-01', kind_code: 'limit', ref: false, published: '2026-10-01', match: {limit_seqs: ['300000001']}, via: {'300000001': ['Donepezil Hydrochloride']}}]})};
(async () => { const s = await D.load({id: 'x'}), g = s.signals[0]; console.log(JSON.stringify([g.hits.map(h => [h.seq, h.field, h.text]), g.own, !!g.stages, g.plan.next_due || null, s.covered.regs, !!s.covered.limit, s.sources.filter(x => x.stale).map(x => x.name), s.checked === now])); })().catch(e => { console.error(e); process.exit(1); });""",
                           capture_output=True, text=True, encoding="utf-8", timeout=30)
        # 성분이 같은 제품만, 회수·처분도 기한도 아니다. 표가 밀려도 원료 규제를 '확인하지 못함'으로 만들지 않는다
        self.assertEqual(json.loads(r.stdout or "null"),
                         [[["300000001", "active", "Donepezil Hydrochloride"]], False, False, None, True, False, ["ema"], True], r.stderr[-800:])
        for t in ("EMA·MHRA", "EMA and MHRA", "동일 성분 품목 ", "EMA 표의 공개일", "EMA 권고 공개일", "MHRA 글 공개일"):
            self.assertIn(t, UI)

    def test_241_pharmacopoeia_row_is_a_rule_without_a_deadline(self):
        r = subprocess.run([shutil.which("node"), "-"], input=DATA + """
const D = GRM_MEMBER_DATA, now = new Date().toISOString(), p = (s, c) => ({item_seq: s, item_name: '가상주' + s, cancel_name: c || '정상'});
globalThis.GRM_MEMBER_SOURCE = {listProducts: async () => ({total: 2, rows: [p('300000001'), p('300000002')]}), getNotes: async () => ({}), docPages: async () => null,
  listSignals: async () => ({sources: [{name: 'a', ok_at: now, kinds: ['own', 'regs', 'term']}], items: [
    {url: 'https://example.com/x', title: 't', src: '식약처', id: 'kp:2026-44', kind_code: 'ingredient', ref: false, auto: true, via_role: 'active', published: '2026-06-29', match: {seqs: ['300000001']}, via: {'300000001': ['염화나트륨']}}]})};
(async () => { const s = await D.load({id: 'x'}), g = s.signals[0]; console.log(JSON.stringify([g.hits.map(h => [h.seq, h.field, h.text]), !!g.own, !!g.stages, g.plan.next_due || null, s.lost])); })().catch(e => { console.error(e); process.exit(1); });""",
                           capture_output=True, text=True, encoding="utf-8", timeout=30)
        # 회수·처분도 기한도 아니다. 시행일은 표 안의 글이라 남은 날수를 세지 않는다
        self.assertEqual(json.loads(r.stdout or "null"), [[["300000001", "active", "염화나트륨"]], False, False, None, {}], r.stderr[-800:])
        up = (WEB_DIR / "migrations/241_member_signal_kp_monograph.sql").read_text(encoding="utf-8")
        body = up.split("begin;", 1)[1]
        for t in ("우리 제품", "변경허가"):
            self.assertNotIn(t, body)
        # 각조마다 국문·영문·시행일이 다 있다. 이름만 바로잡은 각조와 제제 각조는 없다
        rows = json.loads(re.search(r"\$j\$(\s*\[.*?\])\$j\$", up, re.S).group(1))
        self.assertEqual([x["name"] for x in rows], ["염화나트륨", "콜린알포세레이트", "티옥트산", "글루타티온(환원형)", "아트로핀황산염수화물", "피나베륨브롬화물", "오매", "초과"])
        self.assertEqual({x["name"] for x in rows if x["from"] == "2026-06-29"}, {"오매", "초과"})
        for x in rows:
            self.assertEqual(set(x), {"name", "name_en", "from", "item", "item_en", "text", "text_en"})
            self.assertTrue(all(x.values()) and not re.search("[가-힣]", x["name_en"] + x["item_en"] + x["text_en"]), x["name"])
        # 표가 제품을 적으면 제품 표를 따로 두지 않는다. 부칙은 원문 그대로 접어 둔다
        for t in ("g.hits.length && !listed", "seqCell(k, c.seqs)", "g.clauses.lines"):
            self.assertIn(t, UI)

    def test_253_quasi_and_dmf_are_added_only_when_present(self):
        """의약외품·DMF 는 덧붙이는 자료다. 없거나 실패하면 제품·개수·시그널이 지금과 같고, 있으면 따로 담긴다."""
        r = subprocess.run([shutil.which("node"), "-"], input=DATA + """
const D = GRM_MEMBER_DATA, now = new Date().toISOString();
const base = {listProducts: async () => ({total: 2, rows: [{item_seq: '300000001', item_name: '가상정', cancel_name: '정상'}, {item_seq: '300000002', item_name: '가상액', cancel_name: '취하'}]}),
  getNotes: async () => ({}), listSignals: async () => ({sources: [{name: 'a', ok_at: now, kinds: ['own']}], items: []})};
const shape = s => [s.products.map(p => p.seq), s.total, s.signals.length, (s.quasi || []).map(p => [p.seq, p.kind, p.status, p.class_name]), s.dmf, !!s.quasi_on];
(async () => {
  const out = [];
  for (const extra of [{}, {listQuasi: async () => { throw new Error('no fn'); }, listDmf: async () => { throw new Error('no fn'); }},
                       {listQuasi: async () => ({total: 3, rows: [{item_seq: '900000001', item_name: '가상치약', cancel_name: '정상', class_name: '치약제'},
                                                               {item_seq: '300000001', item_name: '겹친코드', cancel_name: '정상'}, {item_seq: '900000002', item_name: '가상가글', cancel_name: '취하'}]}),
                        listDmf: async () => ({total: 1, rows: [{dmf_no: 'DMF-1', ingr_name: '가상성분', maker_name: 'Plant', maker_country: '인도', reg_date: '2025-03-01'}, {dmf_no: ''}]})}]) {
    globalThis.GRM_MEMBER_SOURCE = {...base, ...extra};
    out.push(shape(await D.load({id: 'x' + out.length})));
  }
  console.log(JSON.stringify(out));
})().catch(e => { console.error(e); process.exit(1); });""", capture_output=True, text=True, encoding="utf-8", timeout=30)
        got = json.loads(r.stdout or "null")
        self.assertIsNotNone(got, r.stderr[-800:])
        same = [["300000001", "300000002"], 2, 0]
        self.assertEqual(got[0], same + [[], [], False])              # 원천에 함수가 없다
        self.assertEqual(got[1], same + [[], [], False])              # 253 을 올리기 전 — 실패해도 화면은 지금과 같다
        self.assertFalse(got[2][5])                                   # 줄은 왔어도 판을 끝까지 받은 때(synced)가 없으면 문구는 그대로
        self.assertEqual(got[2][:3], same)                            # 의약품 제품·개수는 의약외품으로 늘지 않는다
        self.assertEqual(got[2][3], [["900000001", "quasi", "active", "치약제"], ["900000002", "quasi", "withdrawn", ""]])   # 의약품과 겹친 코드는 빼다
        self.assertEqual(got[2][4], [{"no": "DMF-1", "ingr": "가상성분", "maker": "Plant", "country": "인도", "reg": "2025-03-01"}])
        # 화면: 의약외품이 있을 때만 묶음 제목 둘. 의약외품 묶음은 펼친 채 50개씩. 제품 화면으로 잇지 않는다
        for s in ('if (quasi.length && found.length) add(box, el("h2", { "class": "mc-grp" }, T("의약품 "', 'T("의약외품 " + N(list.length) + "개"',
                  "Math.min(50, qlive.length - filter.qa)", '[qnames(p), sub ?', 'if (!l.length) return null;',
                  'qa: 50, land: "" }', "if (!words.length) add(box, dmfSec());", "if (!words.length && on(\"KR\")) add(box, dmfSec());",
                  "if (tabless()) { if ((state.quasi || []).length) out.push(quasiPart(state.quasi)); out.push(dmfSec()); }   // 253"):
            self.assertIn(s, UI)
        w = UI[UI.index("  function world()"):UI.index("  function farView(")]
        self.assertLess(w.index("quasiPart(qf, draw"), w.index("add(box, madeSec(12))"))
        self.assertIn('var qf = !on("KR") ? [] :', w)
        src = (WEB_DIR / "member/member-company-source.js").read_text(encoding="utf-8")
        self.assertIn("if (abroad(c.id)) return Promise.resolve(null);", src[src.index("listQuasi:"):src.index("listSignals:")])   # 해외 회사는 부르지 않는다
        for s in ('call("mfds_quasi_items_for_firm"', 'call("mfds_dmf_for_firm"'):
            self.assertIn(s, src)
        mig = (WEB_DIR / "migrations/253_mfds_quasi_dmf.sql").read_text(encoding="utf-8")
        self.assertNotRegex(mig, r"create or replace function public\.(member_signal_list_for|member_firm_search|mfds_permit_items_for_firm|mfds_permit_item_detail)\(")
        self.assertNotIn("bizrno", mig.lower())

    def test_253_one_licence_with_many_names_is_split_on_screen_only(self):
        """의약외품은 한 허가에 이름이 여럿이다. 이어지는 번호에서만 나누고, 모르는 꼴과 저장된 이름은 그대로 둔다."""
        cases = ["1.가상치약, 2.가상골드99치약(사과, 딸기),3.가상46치약", "1.가상액 2. 나상액 3.다상액", "1.가상폼엔2.나상폼", "1)가상거즈2)나상거즈",
                 "1.가상겔(과산화수소수3.5%), 2.나상겔", "1.삭제, 2.가상치약, 3.삭제", "1.삭제, 2.삭제", "1.가상치약(수출용)", "1.가상치약, 3.나상치약", "333가상치약", ""]
        got = _pure("console.log(JSON.stringify(" + json.dumps(cases, ensure_ascii=False) + ".map(c => P.names(c))));")
        self.assertEqual(got, [["가상치약", "가상골드99치약(사과, 딸기)", "가상46치약"], ["가상액", "나상액", "다상액"], ["가상폼엔", "나상폼"], ["가상거즈", "나상거즈"],
                               ["가상겔(과산화수소수3.5%)", "나상겔"], ["가상치약"]] + [[c] for c in cases[6:]])
        r = subprocess.run([shutil.which("node"), "-"], input=DATA + """
globalThis.GRM_MEMBER_SOURCE = {listProducts: async () => ({total: 0, rows: []}), getNotes: async () => ({}), listSignals: async () => ({sources: [], items: []}),
  listQuasi: async () => ({total: 1, active: 1, synced: 'x', rows: [{item_seq: '900000001', item_name: '1.가상치약, 2.나상치약', cancel_name: '정상', class_name: '[41400]치약제'}]})};
GRM_MEMBER_DATA.load({id: 'n'}).then(s => console.log(JSON.stringify(s.quasi.map(p => [p.name, p.names, p.class_name]))));""",
            capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(json.loads(r.stdout or "null"), [["1.가상치약, 2.나상치약", ["가상치약", "나상치약"], "치약제"]], r.stderr[-800:])   # 찾기는 name 으로 한다
        # 셋까지 보이고 나머지는 접는다. 줄 세우기는 첫 이름. 의약외품만 찾아져도 '검색 결과 없음'을 적지 않는다
        for t in ("rest = p.names.slice(3)", "open: hit || !!open[k]", "byName({ name: a.names[0] }, { name: b.names[0] })", "if (!ours.length && !far.length && !qf.length)", "if (found && qend.length) open.qend = true;",
                  'landText(act) + (qon ? " · " + counts(0, qact, true) : "")'):
            self.assertIn(t, UI)

    def test_253_copy_changes_only_after_quasi_data_arrives(self):
        """의약외품 자료가 끝까지 들어오기 전에는 지금 문구 그대로, 들어온 뒤에는 '의약품 N개'(· 의약외품 M개)와 새 기준 줄."""
        r = subprocess.run([shutil.which("node"), "-"], input=DATA + """
const D = GRM_MEMBER_DATA, now = new Date().toISOString();
const base = {listProducts: async () => ({total: 1, rows: [{item_seq: '300000001', item_name: '가상정', cancel_name: '정상'}]}),
  getNotes: async () => ({}), listSignals: async () => ({sources: [], items: []})};
const q = synced => async () => ({total: 1, synced, rows: [{item_seq: '900000001', item_name: '가상치약', cancel_name: '정상'}]});
(async () => {
  const on = [];
  for (const s of [null, '2026-12-31T00:00:00Z']) { globalThis.GRM_MEMBER_SOURCE = {...base, listQuasi: q(s)}; on.push((await D.load({id: 'k' + on.length})).quasi_on); }
  console.log(JSON.stringify({on, parts: [D.countParts(9, 0, false), D.countParts(9, 63, false), D.countParts(9, 0, true), D.countParts(0, 8, true), D.countParts(9, 63, true), D.countParts(0, 0, true)]}));
})().catch(e => { console.error(e); process.exit(1); });""", capture_output=True, text=True, encoding="utf-8", timeout=30)
        got = json.loads(r.stdout or "null")
        self.assertIsNotNone(got, r.stderr[-800:])
        self.assertEqual(got["on"], [False, True])
        self.assertEqual(got["parts"], [[["product", 9]], [["product", 9]],                 # 들어오기 전: 지금처럼 하나(의약외품 수는 모르는 것으로)
                                        [["drug", 9]], [["quasi", 8]], [["drug", 9], ["quasi", 63]], []])   # 뒤: 따로, 0 은 빼고, 더한 수 없음
        # 기준 줄 — 들어오기 전 문구(BASE·PBASE)는 그대로, 들어온 뒤에만 의약외품을 넣는다
        self.assertIn('var BASE = T("품목은 완제의약품 허가 기준. 한약제제·의약외품·원료의약품 제외"', UI)
        self.assertIn('var QBASE = T("품목은 완제의약품·의약외품 허가 기준. 한약제제·원료의약품 제외"', UI)
        self.assertIn('var q = state && state.quasi_on;', UI)
        # 회사 찾기·회사 머리: 들어오기 전에는 '허가 품목 N개' 그대로. 의약품 허가가 없는 회사만 의약외품 수
        self.assertIn('if (c.quasi_on && c.quasi) return T("의약외품 " + N(c.quasi) + "개"', UI)
        self.assertIn('qon = state.quasi_on && qact > 0;', UI)
        self.assertIn('(qon ? counts(act, qact, true) : act ?', UI)
        self.assertIn("return { quasi: typeof x.quasi === \"number\" ? x.quasi : null, quasi_on: !!qon,", LIVE_JS)
        self.assertIn("firm(x, r.quasi_synced)", LIVE_JS)       # 지금 247 찾기 함수는 quasi_synced 를 주지 않는다 → 지금 문구

    def test_253_quasi_and_dmf_are_read_to_the_end(self):
        """의약외품 500줄·DMF 200줄을 넘는 회사도 끝까지 나눠 받는다. 다 받지 못하면 받은 수를 전체처럼 적지 않는다."""
        r = subprocess.run([shutil.which("node"), "-"], input="""
const N = {q: 1203, d: 731}, stop = {q: Infinity, d: Infinity}, calls = [];
const q = i => ({item_seq: String(900000000 + i), item_name: '가상치약' + i, entp_name: '가상생활', cancel_name: i % 3 ? '정상' : '취하'});
const d = i => ({dmf_no: 'DMF-' + i, ingr_name: '가상성분' + i});
const FN = {
  mfds_quasi_items_for_firm: a => ({total: N.q, active: 802, synced: {at: 'x'}, items: a.p_offset >= stop.q ? [] : Array.from({length: Math.max(0, Math.min(a.p_limit, N.q - a.p_offset))}, (_, i) => q(a.p_offset + i))}),
  mfds_dmf_for_firm: a => ({total: N.d, items: a.p_offset >= stop.d ? [] : Array.from({length: Math.max(0, Math.min(a.p_limit, N.d - a.p_offset))}, (_, i) => d(a.p_offset + i))})
};
globalThis.document = {getElementById: () => ({getAttribute: k => k})};
globalThis.supabase = {createClient: () => ({auth: {onAuthStateChange: () => {}}, rpc: (fn, args) => { calls.push([fn, args.p_limit, args.p_offset]); return Promise.resolve({data: FN[fn](args)}); }})};
""" + LIVE_JS + """
(async () => {
  const S = GRM_MEMBER_SOURCE, c = {id: '가상생활'}, out = {};
  const a = await S.listQuasi(c), b = await S.listDmf(c);
  out.full = [a.total, a.active, a.rows.length, new Set(a.rows.map(x => x.item_seq)).size, b.total, b.rows.length, new Set(b.rows.map(x => x.dmf_no)).size];
  out.limits = [...new Set(calls.map(x => x[0] + ':' + x[1]))].sort();
  stop.q = 500; stop.d = 500;   // 쪽이 덜 온다
  const a2 = await S.listQuasi(c), b2 = await S.listDmf(c);
  out.short = [a2.total, a2.rows.length, b2.total, b2.rows.length];
  console.log(JSON.stringify(out));
})().catch(e => { console.error(e); process.exit(1); });""", capture_output=True, text=True, encoding="utf-8", timeout=30)
        got = json.loads(r.stdout or "null")
        self.assertIsNotNone(got, r.stderr[-800:])
        self.assertEqual(got["full"], [1203, 802, 1203, 1203, 731, 731, 731])
        self.assertEqual(got["limits"], ["mfds_dmf_for_firm:500", "mfds_quasi_items_for_firm:500"])
        self.assertEqual(got["short"], [1203, 500, 731, 500])          # 덜 받으면 rows 가 total 보다 적다
        # 데이터층: 전체 수·정상 수는 서버의 것, 받은 수는 따로
        r = subprocess.run([shutil.which("node"), "-"], input=DATA + """
const D = GRM_MEMBER_DATA, rows = n => Array.from({length: n}, (_, i) => ({item_seq: String(900000000 + i), item_name: 'q' + i, cancel_name: '정상'}));
globalThis.GRM_MEMBER_SOURCE = {listProducts: async () => ({total: 0, rows: []}), getNotes: async () => ({}), listSignals: async () => ({sources: [], items: []}),
  listQuasi: async () => ({total: 1203, active: 802, synced: 'x', rows: rows(500)}), listDmf: async () => ({total: 731, rows: [{dmf_no: 'DMF-1'}]})};
D.load({id: 'z'}).then(s => console.log(JSON.stringify([s.quasi_total, s.quasi_active, s.quasi_got, s.quasi.length, s.dmf_total, s.dmf_got])));""",
            capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(json.loads(r.stdout or "null"), [1203, 802, 500, 500, 731, 1], r.stderr[-800:])
        # 화면: 덜 받았으면 '전체 N개 중 M개', 머리 아래 '…만 조회됨', 머리의 정상 수는 서버의 전체 정상 수
        for s in ('T("의약외품 전체 " + N(state.quasi_total) + "개 중 " + N(list.length) + "개"', 'var part1 = !found && state.quasi_got < state.quasi_total;',
                  'if (!only && state.quasi_got < state.quasi_total) line(T("의약외품 전체 "', 'if (!only && state.dmf_got < state.dmf_total) line(T("등록한 원료(DMF) 전체 "',
                  'state.dmf_got < state.dmf_total ? T("등록한 원료(DMF) 전체 "', 'var qact = typeof state.quasi_active === "number" ? state.quasi_active',
                  'quasiPart(qfound, draw, words.length > 0)'):
            self.assertIn(s, UI)

    def test_253_counts_never_draw_an_empty_link(self):
        """의약품이 모두 취하·만료이고 정상 의약외품도 0이면 머리는 의약외품으로 세지 않고(qon 이 거짓) 지금처럼, 세는 함수도 빈 줄 대신 '허가 품목'."""
        self.assertIn('if (!parts.length) return T("허가 품목", "Licensed products");', UI)
        self.assertEqual(_pure("console.log(JSON.stringify(GRM_MEMBER_DATA.countParts(0, 0, true)));"), [])

    def test_253_products_tab_only_with_drug_licences(self):
        """그릴 품목이 없으면(의약외품만 가진 회사·247 제조사) 제품 탭을 그리지 않고, #products 로 들어오면 첫 화면. 판단은 한 곳(tabless)."""
        got = _pure("""const D = GRM_MEMBER_DATA, F = (p, rx) => ({products: p, made: {rx: rx, otc: []}});
console.log(JSON.stringify([[null, {total: 0}, {total: 0, quasi: [1]}, {total: 3}, {total: 0, foreign: F([1], [])}, {total: 0, foreign: F([], [1])}, {total: 0, foreign: F([], [])}].map(D.productsTab),
  P.productsTab === D.productsTab]));""")
        self.assertEqual(got, [[True, False, False, True, True, True, False], True])   # 받기 전에는 정하지 않는다. 해외 품목·라벨 제조소 품목도 그릴 품목
        self.assertIn('function tabless() { return !!state && (maker() || !D.productsTab(state)); }', UI)
        self.assertIn('state.company === company && tabless()) return;', UI)
        self.assertIn('if (h.v === "products" && tabless()) { history.replaceState(history.state, "", "#signals");', UI)
        self.assertIn('on === "products" || tabless() ? el("span", null, t)', UI)   # 탭이 없으면 머리의 개수도 링크가 아니다
        self.assertEqual(UI.count("productsTab("), 1)                  # 화면에서 다시 따로 판단하지 않는다
        self.assertEqual(UI.count("tabless()"), 5)

    def test_244_gmp_notice_belongs_to_the_site(self):
        """GMP 고시는 제품이 아니라 제조소에 잇는다. 지난 시행일은 날짜 칸과 차례에만 쓰고 기한으로 세지 않는다."""
        r = subprocess.run([shutil.which("node"), "-"], input=DATA + """
const D = GRM_MEMBER_DATA, now = new Date().toISOString(), U = {url: 'https://example.com/x', title: 't', src: '식약처', ref: false, match: {}, kind_code: 'gmp_notice', published: '2023-12-28'};
globalThis.GRM_MEMBER_SOURCE = {listProducts: async () => ({total: 1, rows: [{item_seq: '300000001', item_name: '가상주', cancel_name: '정상'}]}), getNotes: async () => ({}), docPages: async () => null,
  listSignals: async () => ({sources: [{name: 'a', ok_at: now, kinds: ['own', 'regs', 'term']}], items: [
    {...U, id: 'gmp:1-1:a', in_force: '2026-12-29', sites: [{site: '가상제약(주), 가상시 1', scope: '무균-일반제제-주사제(주사제)'}]}, {...U, id: 'gmp:1-1:b', sites: []}]})};
(async () => { const s = await D.load({id: 'x'}), g = s.signals[0];
  console.log(JSON.stringify([s.signals.map(x => x.id), g.sites.length, g.hits.length, !!g.own, !!g.stages, g.due || null, g.plan.next_due, s.lost, [{published: '2026-06-01'}, g].sort(D.byRule).map(x => x.id || '')])); })().catch(e => { console.error(e); process.exit(1); });""",
                           capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(json.loads(r.stdout or "null"), [["gmp:1-1:a"], 1, 0, False, False, None, None, {"regs": 1}, ["gmp:1-1:a", ""]], r.stderr[-800:])
        for t in ("!x.cert && !x.sites", "g.sites ? siteCount(g)", "적합판정서 기재 범위", "Scope on the certificate"):
            self.assertIn(t, UI)
        body = (WEB_DIR / "migrations/244_member_signal_gmp_notice.sql").read_text(encoding="utf-8").split("begin;", 1)[1]
        rows = [json.loads(x) for x in re.findall(r"\$j\$(.*?)\$j\$", body, re.S)]
        self.assertEqual([len(x) for x in rows], [3, 2, 2, 2])
        fin, api = json.dumps(rows[0], ensure_ascii=False), json.dumps(rows[2], ensure_ascii=False)
        # 완제와 원료는 자기 부칙만, 별표 조항은 부칙이 따로 정한 완제에만
        self.assertIn("고시 후 2년이 경과한 날, 별표 1 제8.10호자목 및 제8.13호다목의 개정규정은 고시 후 3년이 경과한 날", fin)
        self.assertNotIn("무균 원료의약품", fin)
        self.assertIn("무균 원료의약품 : 고시 후 3년이 경과한 날", api)
        for t in ("무균 완제의약품", "제8.10호", "제8.13호"):
            self.assertNotIn(t, api)
        for t in ("조치 필요", "해당 여부", "준비하세요", "확인하세요"):
            self.assertNotIn(t, body)

    def test_ema_draft_guidance_has_no_deadline(self):
        """EMA 초안 지침의 의견 마감일은 회사의 기한이 아니다. 기한·남은 날수로 세지 않고 표에만 적는다."""
        r = subprocess.run([shutil.which("node"), "-"], input=DATA + """
const D = GRM_MEMBER_DATA, now = new Date().toISOString();
globalThis.GRM_MEMBER_SOURCE = {listProducts: async () => ({total: 1, rows: [{item_seq: '300000001', item_name: '가상정', cancel_name: '정상'}]}), getNotes: async () => ({}), docPages: async () => null,
  listSignals: async () => ({sources: [{name: 'a', ok_at: now, kinds: ['own', 'regs', 'term']}], items: [
    {url: 'https://example.com/x', title: 't', src: 'EMA', kind: '초안, 동등성 가이드라인', id: 'auto:ema1', kind_code: 'ingredient', ref: false, auto: true, via_role: 'active', published: '2026-10-26', match: {seqs: ['300000001']}, via: {'300000001': ['가상성분']},
     refs: [{org: 'EMA', text: 't', date: '2026-10-26', url: 'https://example.com/x', consult: {from: '2026-10-26', until: '2027-01-31'}}]}]})};
(async () => { const g = (await D.load({id: 'x'})).signals[0]; console.log(JSON.stringify([g.kind, !!g.own, !!g.stages, g.due || null, g.plan.next_due || null, g.refs[0].consult.until])); })().catch(e => { console.error(e); process.exit(1); });""",
                           capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(json.loads(r.stdout or "null"), ["초안, 동등성 가이드라인", False, False, None, None, "2027-01-31"], r.stderr[-800:])
        for t in ("asked ? consult(asked.consult) : null,", 'T("의견 마감일", "Comments close")', 'l[0].org === "EMA" ? T("초안", "Draft")'):
            self.assertIn(t, UI)

    def test_a_company_without_products_is_not_told_about_products(self):
        body = UI[UI.index("function coverage()"):UI.index("var open = {};")]
        self.assertIn("firm.concat(state.total ? mine : [])", body)
        self.assertIn('T("회사의 회수·처분"', UI)
        # 236: 마약류·임상시험 처분은 회사에 잇는다 — '확인하지 못한 항목'의 고정 줄은 없다
        self.assertNotIn("마약류·임상시험 처분", UI)

    def test_not_checked_lists_only_real_gaps(self):
        # 12-30: 늘 붙던 고정 줄을 뺐다. 실제로 밀렸거나 실패한 원천·갈래만 적고, 비면 칸째 감춘다.
        body = UI[UI.index("function coverage()"):UI.index("var open = {};")]
        for t in ("업체에 직접 온 공문", "첨가제 규격", "해외 허가 여부", "원료 제조소", "품목허가 갱신 기한", "그 밖의 재평가 공고", "Letters sent directly", "Licences outside Korea"):
            self.assertNotIn(t, UI, t)
        self.assertIn('miss.length ? el("div", null, el("h4", null, T("조회 실패", "Not loaded")), el("ul", null, miss)) : null', body)
        self.assertIn("off.map(", body)   # 밀린 원천은 마지막 확인 시각과 함께
        self.assertNotIn('row(T("0"', body)

    def test_a_very_long_title_is_clamped_but_kept_whole(self):
        self.assertIn('s.length > 120 ? el("span", { "class": "mc-t3"', UI)
        for used in ('g.id, name3(g), "open|"', 'h1(name3(g, tx(g, "title_short")))', '"mc-sl" }, name3(g)', '"mc-p", "signal", g.id, name3(g)'):
            self.assertIn(used, UI)
        css = (M / "member-company.css").read_text(encoding="utf-8")
        self.assertRegex(css, r"\.mc \.mc-t3\{[^}]*-webkit-line-clamp:3")
        self.assertIn("[{ text: g.title, text_en: g.title_en", UI)   # 전문은 근거에 그대로

    @unittest.skipUnless(shutil.which("node"), "node 없음")
    def test_no_english_title_shows_the_kind_then_the_korean_title(self):
        """영문 화면에서 영문 제목이 없으면 영문 종류 이름이 제목, 국문 원제목이 아래 줄. 목록·상세·제품 목록·제품 상세가 같다."""
        fns = "\n".join(re.search(rf"^  function {n}\(.*$", UI, re.M)[0] for n in ("tx", "ko", "kor", "name3", "clip", "ttl", "raw", "under", "koTitle"))
        code = DATA + "\nconst D = GRM_MEMBER_PURE;\n" + """
const el = (tag, a, ...c) => ({ tag, lang: a && a.lang || null, text: c.map(x => x.text || x).join("") , kids: c });
const see = (EN, g) => { %s
  const a = name3(g), b = koTitle(g); return [a.text || a, a.lang || null, b && b.tag, b && b.text, b && b.kids[0].lang]; };
const n = { kind_en: "Small-pack supply", title: "소량포장 공고" }, f = { kind_en: "Administrative action", title: "[행정처분] 전 제조업무정지 1개월 — 예시제약", brief: { name: "전 제조업무정지" } };
process.stdout.write(JSON.stringify([see(true, n), see(false, n), see(true, { ...n, title_en: "Official" }), see(true, f), see(false, f), see(true, { title: "소량포장 공고" }), see(true, { ...n, title: "가".repeat(130) })[1],
  see(true, { kind_en: "Reference", title: "유럽 EMA 안전성 신호 권고: 세파졸린", title_en: "EMA safety signal recommendation: Cefazolin" })]));""" % fns
        r = subprocess.run([shutil.which("node"), "-"], input=code, capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout), [
            ["Small-pack supply", None, "small", "소량포장 공고", "ko"], ["소량포장 공고", None, None, None, None], ["Official", None, None, None, None],
            ["Administrative action", None, "small", "전 제조업무정지", "ko"], ["전 제조업무정지", None, None, None, None], ["소량포장 공고", "ko", None, None, None], None,
            ["EMA safety signal recommendation: Cefazolin", None, None, None, None]])       # 242: 제 영문 제목이 있다
        for used in ('"open|" + g.id)), koTitle(g),', 'tx(g, "title_short"))), koTitle(g),', '"mc-sl" }, name3(g), koTitle(g),', 'g.id, name3(g)), koTitle(g),', "koTitle(has)"):
            self.assertIn(used, UI)
        self.assertIn('function rowKind(b) { return tx(b.g, "doc"); }', UI)   # 종류 칸은 기관과 문서 이름, 제목은 종류 이름

    def test_the_sign_in_button_uses_the_site_word(self):
        en = json.loads((WEB_DIR / "data" / "i18n" / "en.json").read_text(encoding="utf-8"))
        flat = json.dumps(en, ensure_ascii=False)
        self.assertIn('"로그인": "Sign in"', flat)
        self.assertIn('T("로그인", "Sign in")', UI)      # 머리와 로그인 창이 쓰는 말과 같다

    def test_a_failed_product_does_not_blame_the_signals(self):
        self.assertIn('failed(function () { show(); }, T("허가 품목 조회 실패"', UI)

    def test_an_inspection_of_the_company_is_its_own_record(self):
        got = _pure("""const v = x => { const s = P.signalView({kind_code: 'inspection', match: {}, ...x}, []); return [s.own, s.visit]; };
          console.log(JSON.stringify([v({inspected_on: '2026-10-13', site: '예시제약(주) 오창공장', observations: 0}), v({inspected_on: '2026.10', observations: null}), v({ref: true}), v({kind_code: 'recall'})]));""")
        self.assertEqual(got[0], [True, {"date": "2026-10-13", "site": "예시제약(주) 오창공장", "count": 0, "slug": ""}])
        self.assertEqual(got[1], [True, {"date": "", "site": "", "count": None, "slug": ""}])     # 모르는 지적 수를 0 으로 적지 않는다
        self.assertEqual((got[2], got[3]), ([False, None], [True, None]))             # 다른 회사 실사, 회수
        self.assertIn('return s[x[0]].length || x[0] === "own" && state.covered.own && !state.held;', UI)   # 실사 0 은 적지 않는다
        self.assertIn("v.firmwide || v.unlisted || v.unplaced || v.visit || v.cert || v.sites;", DATA)                   # 제품이 없어도 빠지지 않는다

    def test_only_the_known_title_shape_is_shortened(self):
        t = "전 제조업무정지 1개월(2027. 1. 11. ~ 2027. 2. 10.)"
        same = [f"[행정처분] {t} — 예시제약(주)", "[행정처분] ○ 전(全) 제조업무정지 1개월(2027.1.11.~2027.2.10.) — 주식회사 예시제약"]
        other = [f"[행정처분] {t} — 예시바이오", f"[행정처분] {t}", f"{t} — 예시제약(주)", "[행정처분] 의약품 제조업 허가취소(2027. 4. 20.자) — 예시제약(주)", f"[행정처분] {t} 및 경고 — 예시제약(주)",
                 "[행정처분] 해당품목 판매업무정지 1개월(2027. 1. 11. ~ 2027. 2. 10.): 예시정 — 예시제약(주)", "[회수·판매중지] 예시정 — 예시제약(주)", ""]
        got = _pure("console.log(JSON.stringify(%s.map(t => P.brief(t, {name: '예시제약(주)'}))));" % json.dumps(same + other))
        self.assertEqual(got[0], {"name": "전 제조업무정지 1개월", "from": "2027-01-11", "to": "2027-02-10"})
        self.assertEqual((got[1]["name"], got[1]["to"]), ("전(全) 제조업무정지 1개월", "2027-02-10"))
        self.assertEqual(got[2:], [None] * len(other))               # 꼴이 다르면 원문 제목 그대로
        self.assertIn("[{ text: g.title, text_en: g.title_en", UI)   # 근거에는 원문 제목

    def test_an_unlinked_signal_is_never_dropped_silently(self):
        for mode in ("home", "none"):
            lost = _state(mode)["lost"]
            self.assertEqual(lost[0], {})
            # 범위를 모르는 처분, 등록 제품에 없는 품목, 원문 없는 회사 단위 처분은 own, 제품 없는 공고는 term. 성분으로 견줘 걸리지 않은 u4 는 해당 없음.
            self.assertEqual((lost[1], lost[2], lost[3]), ({"own": 4, "term": 1}, ["cases", "regs"], [["u6", True], ["u7", True]]))
        self.assertIn("if (state.lost[k]) line(", UI)
        self.assertIn("return state.lost[x[0]] ||", UI)

    def test_plain_words_on_the_screen(self):
        for word in ("걸리는", "잇지 못한", "응답 오류"):
            self.assertNotIn(word, "\n".join(re.findall(r'"([^"\n]*)"', UI)), word)
        self.assertIn('T("검색 실패"', UI)                    # '검색 결과 없음'과 헷갈리지 않게

    def test_the_reason_is_read_with_the_title(self):
        self.assertEqual(UI.count('k === "own" && tx(g, "summary") ? el("small", { "class": "mc-cl" }, tx(g, "summary")) : null'), 2)   # 제품 목록, 제품 한 건
        self.assertIn("-webkit-line-clamp:3", (M / "member-company.css").read_text(encoding="utf-8"))   # 긴 글은 화면에서만 줄인다
        self.assertIn('(kind === "own" || g.kind_code === "case") && tx(g, "summary") ? kor(tx(g, "summary")) : tx(g, g.auto ? "doc" : "src")', UI)   # 첫 화면 — 다른 회사 회수도 사유

    def test_no_reviewed_mark_on_screen(self):
        # 12-30 '확인함'을 화면에서 뺐다(국문·영문 모두). member_note 표와 함수는 두고 화면이 부르지 않는다.
        DATA = (M / "member-company-data.js").read_text(encoding="utf-8")
        for word in ("확인함", "Reviewed", "reviewed", "D.check(", "saveNote(", "away(", '"seen"', "mc-okw", "aria-pressed"):
            self.assertNotIn(word, UI, word)
        self.assertNotIn("S.getNotes()", DATA)
        self.assertNotIn("check: function", DATA)
        self.assertIn('var k = kindOf(x);', UI)   # 목록 순서·지난 기한 처리는 그대로
        self.assertIn("v.plan = deadlines(sig, kstToday());", DATA)

    def test_numbers_agree_between_screens(self):
        # 후보의 제품 수는 등록 뒤 첫 화면과 같은 정상 허가 수, 제품 한 건의 시그널 수는 목록과 같은 최근 것.
        self.assertIn("act = c.active == null ? c.total : c.active;", UI)
        self.assertNotIn("N(c.total)", UI)
        self.assertIn("var hits = recent(p), mats", UI)   # 236: 사례를 나누지 않아 접힌 이전 사례가 없다

    def test_mail_rule_for_reviewed_signals_is_gone(self):
        self.assertNotIn("확인함을 누른 시그널", UI)
        self.assertIn('T("신규 규제 정보 확인일, 기한 90일·30일·7일 전", "New items; 90, 30 and 7 days before a deadline")', UI)
        self.assertNotIn("기한이 지난 날", UI)   # 12-30 지난 기한은 메일로 보내지 않는다

    def test_registration_has_one_mail_choice(self):
        # 12-30 티로: 알림 메일은 회원이 고른 때만 — 칸은 optIn 하나(등록·계정으로 옮기기가 함께 쓴다)
        self.assertEqual(UI.count('type: "checkbox"'), 1)
        self.assertNotIn("mc-mail", UI)

    def test_load_failure(self):
        self.assertEqual(_state("error"), {"failed": True})
        self.assertGreater(_state("home")["signals"], 0)

    def test_licence_changes_are_the_last_30_days_only(self):
        # 오래전에 끝난 허가, 앞날, 31일 전은 넣지 않는다. 한 제품은 한 줄이다.
        self.assertEqual(_state("home")["pure"], [["new", "2026-12-20"], ["ended", "2026-12-10"], ["changed", "2026-12-01"], ["changed", "2026-11-29"]])


def _node(host):
    r = subprocess.run([shutil.which("node"), "-"], input=f"const HOST={json.dumps(host)}, CASES={json.dumps(CASES)};" + NODE % (DATA, SAMPLE),
                       capture_output=True, text=True, encoding="utf-8", timeout=60)
    if r.returncode:
        raise AssertionError(r.stderr[-1500:])
    return json.loads(r.stdout)


@unittest.skipUnless(shutil.which("node"), "node 없음")
class LiveSourceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        r = subprocess.run([shutil.which("node"), "-"], input=LIVE % (DATA, LIVE_JS), capture_output=True, text=True, encoding="utf-8", timeout=60)
        if r.returncode:
            raise AssertionError(r.stderr[-1500:])
        cls.o = json.loads(r.stdout)

    def test_only_the_agreed_functions_and_never_in_the_address(self):
        # member_note_set·member_note_list 는 원천에 남아 있지만 화면이 부르지 않는다(12-30 '확인함' 뺌)
        known = {"member_item_add", "member_item_remove", "member_item_list", "member_data_clear", "member_signal_list", "member_alert_status", "member_alert_set",
                 "member_firm_search", "mfds_permit_items_for_firm", "mfds_permit_item_detail", "foreign_counts_for_entp",
                 "mfds_quasi_items_for_firm", "mfds_dmf_for_firm"}   # 253 의약외품·DMF(올리기 전에는 실패하고 화면은 그대로)
        self.assertEqual(set(self.o["fns"]), known)
        self.assertTrue(self.o["post"])            # rpc 에 셋째 인자({get: true})를 주지 않는다
        code = re.sub(r"/\*.*?\*/|//[^\n]*", "", LIVE_JS, flags=re.S)
        for word in (".from(", "fetch(", "/rest/", "console.", "location", "localStorage"):
            self.assertNotIn(word, code)
        sql = "".join(p.read_text(encoding="utf-8") for n in ("221", "222", "224", "225", "227", "253") for p in (WEB_DIR / "migrations").glob(n + "_*.sql"))
        for fn in known - {"foreign_counts_for_entp"}:
            self.assertIn(f"function public.{fn}(", sql)
        self.assertIn('call("member_alert_set", { p_enabled: on, p_lang: lang })', code)
        for key in ("held", "permits", "recalls", "actions", "unlisted_items"):     # 227 이 주는 칸 이름
            self.assertIn(f"'{key}'", sql)
        # 246·247 함수의 인자 이름
        sql += "".join(p.read_text(encoding="utf-8") for n in ("246", "247") for p in (WEB_DIR / "migrations").glob(n + "_*.sql"))
        for arg in set(set(re.findall(r"\bp_[a-z_]+(?=:)", code)) - {"p_enabled", "p_lang"}) - {"p_group", "p_country", "p_holder_key", "p_status", "p_rx_otc"}:     # 해외 함수의 인자는 아래 249 시험에서 본다
            self.assertRegex(sql, rf"\b{arg}\b")

    def test_session_is_told_after_the_auth_callback(self):
        self.assertEqual((self.o["sync"], self.o["who"]), (0, ["u1", None]))

    def test_alert_mail_is_on_only_when_it_can_arrive(self):
        # 수신 거부했거나 확인하지 못하면 켜지 않는다. 끌 때는 묻지 않는다. 서버 답이 고른 것과 다르면 저장된 것으로 치지 않는다.
        self.assertEqual(self.o["mail"], [False, "blocked", False, "failed", False, True, True, "en", False, False, 0, "failed"])
        self.assertEqual(self.o["asked"], ['["newsletter-optin",{"action":"status"}]'])

    def test_registration(self):
        self.assertIsNone(self.o["before"])
        self.assertEqual(self.o["found"], [["가상제약", "Gasang", 2], ["둘째", "", 1], ["번호없음", "", 1]])
        self.assertEqual(self.o["permits"], [[True, 0, 0], [True, 0, 0], [False, 1, 0]])   # 칸이 없으면 허가가 있는 회사로 본다
        self.assertEqual(self.o["items"], [["company", "가상제약|1", "가상제약(주)"], ["company", "가상제약|2", "가상제약(주)"]])
        self.assertEqual(self.o["company"], ["가상제약", "가상제약(주)", ["1", "2"]])
        self.assertEqual(self.o["after"], [{"items": [], "notes": []}, None])

    def test_candidate_is_previewed_and_the_registered_one_is_not_named(self):
        # 등록 전, 다른 회사를 등록한 채 새 후보를 고를 때, 등록한 뒤
        self.assertEqual(self.o["seen"], ["가상제약", "가상제약", None])

    def test_all_pages_and_the_check_mark(self):
        self.assertEqual(self.o["load"], [1203, 1203, False, "2026-12-28T09:40:00Z", [1]])
        self.assertEqual(self.o["detail"], {"ee": "https://nedrug.mfds.go.kr/x/EE"})

    def test_a_blank_permit_number_is_stored_as_a_dash(self):
        self.assertEqual(self.o["dash"], [["번호없음|-"], ["-"]])

    def test_errors_carry_no_member_values(self):
        self.assertEqual(self.o["error"], "member: mfds_permit_items_for_firm")



WORLD = r"""
const calls = [];
const FIRM = {entp_key: '가상제약', entp_name: '가상제약(주)', total: 1, active: 1, numbers: [{entp_no: '1', entp_name: '가상제약(주)'}], sample_items: []};
const US = (no, name, key) => ({permit_no: no, name, permit_holder: 'H', unmarked: false, products: [{source: 'us_ndc', product_key: key, form: 'TABLET', ingredients: ['A'], strengths: ['5 mg/1'], url: 'https://dailymed.nlm.nih.gov/x'}, {source: 'us_drugsfda', product_key: no + '-001', ingredients: ['A HYDROCHLORIDE'], strengths: ['5MG']}]});
const all = Array.from({length: 620}, (_, i) => US('ANDA' + (100000 + i), 'P' + i, '1-' + i));
const SIG = [
  {id: 'r1', kind: 'fda_recall', level: 'product', by: 'permit', title: 't', firm: 'Other', url: 'https://www.fda.gov/r', permits: ['ANDA100003', 'ANDA999999'], ndcs: []},
  {id: 'r2', kind: 'fda_recall', level: 'product', by: 'ndc', title: 't', url: 'https://www.fda.gov/r', permits: [], ndcs: ['1-7']},
  {id: 'f1', kind: 'fda_483', level: 'company', by: 'firm_name', title: null, firm: 'H', url: 'https://www.fda.gov/f', permits: ['ANDA100003'], public_findings: 2, cfr_refs: ['21 CFR 211.192'], site: {fei: '1'}},
  {id: 'ia', kind: 'fda_import_alert', level: 'site', by: 'site', title: null, alert_no: '66-40', url: null},
  {id: 'n', kind: 'fda_recall', title: 't', url: null}, {id: 'z', kind: 'unknown', title: 't', url: 'https://x'}];
const FN = {
  member_firm_search: () => ({items: [MODE === 'maker' ? {...FIRM, permits: false, certs: 2, total: 0, active: 0} : FIRM]}),
  mfds_permit_items_for_firm: () => MODE === 'maker' ? {total: 0, items: []} : {total: 1, items: [{item_seq: '1', item_name: '가상정', cancel_name: '정상'}]},
  member_signal_list: () => ({sources: [], items: []}),
  member_firm_sites: () => ({certs: {listed: 1}, sites: [{name: 'x', certs: []}], maker: null}),
  foreign_counts_for_entp: () => ({domestic: 1, us: {own: {n_permits: 620, n_other: 0, n_unmarked: 0, n_discontinued: 0, n_tentative: 0}, affiliates: {n_permits: 1, n_other: 0, n_unmarked: 0, n_discontinued: 0, n_tentative: 0}}, eu: {own: {n_permits: 0}, affiliates: {n_permits: 0}}, made: {rx: 1, otc: 0}}),
  // 한 번에 200줄까지만 준다(249)
  foreign_items_for_entp: a => a.p_group === 'affiliates' ? {total: 1, as_of: '2026-12-30', items: [US('ANDA100000', 'P0', '9-9')]} : {total: MODE === 'short' ? 900 : 620, as_of: '2026-12-30', items: all.slice(a.p_offset, a.p_offset + Math.min(a.p_limit, 200))},
  foreign_permit_items: a => a.p_status === 'active' ? {total: 620, as_of: '2026-12-30', items: all.slice(a.p_offset, a.p_offset + Math.min(a.p_limit, 500))} : {total: 0, items: []},
  foreign_made_items: () => ({total: 1, items: [{name: 'M', roles: ['pack'], label_date: '2026-01-01', labels: []}]}),
  foreign_signals_for_entp: a => ({total: SIG.length, recall_from: '2026-05-20', checked: {fda_483: {at: '2026-12-31T22:00:00+00:00', late: false}}, items: SIG.slice(a.p_offset, a.p_offset + 3)}),
  foreign_signals_for_firm: a => FN.foreign_signals_for_entp(a)
};
globalThis.document = {getElementById: () => ({getAttribute: k => k})};
globalThis.supabase = {createClient: () => ({auth: {onAuthStateChange() {}}, rpc: (fn, a) => { calls.push(fn);
  if (MODE === 'before' && /^foreign_/.test(fn)) return Promise.resolve({error: {message: 'no'}});
  if (MODE === 'hang' && fn === 'foreign_counts_for_entp') return new Promise(() => {});
  if (MODE === 'late' && fn === 'foreign_counts_for_entp') return new Promise(ok => setTimeout(() => ok({data: FN[fn](a)}), 200));
  return FN[fn] && MODE !== 'fail:' + fn ? Promise.resolve({data: JSON.parse(JSON.stringify(FN[fn](a)))}) : Promise.resolve({error: {message: 'no'}}); }})};
%s
%s
(async () => {
  const co = MODE === 'abroad' ? {id: 'US:H', country: 'US', name: 'H'} : {id: '가상제약', name: '가상제약(주)'};
  if (MODE === 'none') Object.assign(FN, {foreign_counts_for_entp: () => ({us: {}, eu: {}, made: {}}), foreign_signals_for_entp: () => ({total: 0, items: []})});
  const s = await GRM_MEMBER_DATA.load(co).catch(e => null), f = s && s.foreign, at = () => (s && s.missing || []).map(x => [x.key, x.at]);
  const steps = [at()];
  if (MODE === 'late') {
    await new Promise(ok => { s.told = ok; });
    steps.push(at(), !!s.foreign);                       // 왔다고 적기만 한다. 보던 자료는 그대로다
    const t = await GRM_MEMBER_DATA.load(co); steps.push((t.missing || []).length, t.foreign.products.length);
  }
  console.log(JSON.stringify({steps, calls: calls.filter(c => /foreign|sites/.test(c)), recall_from: f && f.recall_from, checks: f && f.checks, titles: s && s.signals.map(x => x.title), url: s && (s.signals.filter(x => x.id === 'ia')[0] || {}).url, failed: !s, sites: !!(s && s.sites), n: f ? f.products.length : null, rows: f && f.by['US|ANDA100000'] ? f.by['US|ANDA100000'].products.map(p => p.product_key) : null, made: f ? f.made.rx.length : null,
    signals: s && s.signals.map(x => [x.id, x.hits.map(h => h.seq), !!x.fda]), lost: s && s.lost, stale: s && s.sources.filter(x => x.stale).length, act: f && f.products[1] && f.products[1].actives}));
  process.exit(0);
})();
"""


@unittest.skipUnless(shutil.which("node"), "node 없음")
class ForeignProductTest(unittest.TestCase):
    """해외 허가 제품(246·249)과 제조소(247). 함수가 없거나 실패하면 지금 화면 그대로여야 한다."""
    def _run(self, mode, data=DATA):
        r = subprocess.run([shutil.which("node"), "-"], input=f"const MODE={json.dumps(mode)};" + WORLD % (data, LIVE_JS), capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr[-1500:])
        return json.loads(r.stdout)

    def test_without_the_functions_the_screen_stays_as_it_is(self):
        o = self._run("before")
        self.assertEqual((o["n"], o["sites"], o["failed"], o["signals"], o["stale"]), (None, False, False, [], 0))

    def test_products_are_one_row_per_licence(self):
        o = self._run("on")
        self.assertEqual(o["n"], 620)                                  # 200줄씩 끝까지(다음 자리는 받은 줄 수), 같은 허가는 합친다
        self.assertEqual(o["rows"], ["1-0", "9-9"])                    # NDC 는 허가번호 아래
        self.assertEqual(o["act"], [{"name": "A", "codes": [], "unii": "", "strengths": ["5 mg"]}])
        self.assertEqual(o["made"], 1)
        self.assertEqual(o["calls"].count("foreign_items_for_entp"), 5)
        # 회수는 허가번호나 NDC 가 같은 제품에만. 483 은 회사, 수입경보는 시설 단위라 제품에 잇지 않는다. 모르는 종류는 보이지 않는다
        self.assertEqual(o["signals"], [["r1", ["US|ANDA100003"], False], ["r2", ["US|ANDA100007"], False], ["f1", [], True], ["ia", [], True]])
        self.assertEqual(o["calls"].count("foreign_signals_for_entp"), 2)
        self.assertEqual((o["lost"], o["stale"], o["recall_from"]), ({"own": 1}, 0, "2026-05-20"))
        self.assertIn({"kind": "fda_483", "at": "2026-12-31T22:00:00+00:00", "late": False, "none": False}, o["checks"])   # 쪽을 나눠 받아도 남는다
        self.assertEqual(o["titles"], ["t", "t", "H", "FDA 수입경보 66-40"])
        self.assertEqual(o["url"], "https://www.accessdata.fda.gov/cms_ia/importalert_189.html")

    def test_functions_and_columns_are_the_ones_in_249(self):
        # 249 는 다른 PR(2996)에 있다. 파일이 함께 있을 때 이름과 칸을 대조한다
        f = WEB_DIR / "migrations/249_foreign_member_read.sql"
        called = set(re.findall(r'"(foreign_[a-z_]+)"', LIVE_JS))
        self.assertEqual(called, {"foreign_counts_for_entp", "foreign_items_for_entp", "foreign_permit_items", "foreign_made_items", "foreign_signals_for_entp", "foreign_signals_for_firm", "foreign_firm_find"})
        if not f.exists():
            self.skipTest("249 가 아직 이 가지에 없다")
        sql = f.read_text(encoding="utf-8")
        for fn in called:
            self.assertRegex(sql, rf"grant execute on function public\.{fn}\([^)]*\) to authenticated", fn)
        for arg in ("p_entp_key", "p_group", "p_country", "p_holder_key", "p_limit", "p_offset", "p_status", "p_query"):
            self.assertIn(arg, LIVE_JS)
            self.assertRegex(sql, rf"\b{arg}\b")
        for col in ("permits", "ndcs", "products", "lots", "inspected_on", "public_findings", "cfr_refs", "alert_no", "listed_as_of", "recall_from", "samples", "entp_keys"):
            self.assertIn(f"'{col}'", sql, col)

    def test_import_alert_pages_match_the_collector(self):
        import collect_fda_import_alert as ia
        for no, a in ia.ALERTS.items():
            self.assertIn(f'"{no}": {a["page_id"]}', DATA)

    def test_a_failure_leaves_the_current_screen(self):
        for mode in ("fail:foreign_counts_for_entp", "fail:foreign_items_for_entp", "fail:foreign_made_items", "short"):
            o = self._run(mode)
            self.assertEqual((o["n"], o["failed"], o["steps"]), (None, False, [[["foreign", "fail"]]]), mode)
        o = self._run("hang", DATA.replace("EXTRA_MS = 6000", "EXTRA_MS = 50"))
        self.assertEqual((o["n"], o["steps"]), (None, [[["foreign", "wait"]]]))
        o = self._run("fail:foreign_signals_for_entp")                   # 제품은 보이고 시그널은 확인하지 못한 자료로 적는다
        self.assertEqual((o["n"], o["signals"], o["stale"]), (620, [], 1))

    def test_late_data_waits_until_the_member_asks(self):
        o = self._run("late", DATA.replace("EXTRA_MS = 6000", "EXTRA_MS = 50"))
        self.assertEqual(o["steps"], [[["foreign", "wait"]], [["foreign", "new"]], False, 0, 620])

    def test_no_function_is_declared_twice(self):
        # 같은 이름을 두 번 쓰면 뒤의 것이 말없이 이긴다(늦게 온 자료의 알림이 그렇게 사라졌었다)
        for name, js in (("화면", UI), ("자료", DATA)):
            names = re.findall(r"^  function (\w+)\(", js, re.M)
            self.assertEqual(sorted({n for n in names if names.count(n) > 1}), [], name)

    def test_none_is_not_a_failure(self):
        o = self._run("none")
        self.assertEqual((o["n"], o["steps"]), (None, [[]]))
        self.assertEqual(self._run("fail:member_firm_search")["steps"], [[]])         # 품목이 있는 회사는 제조소를 보이지 않는다
        got = _pure("""const go = (total, e) => (P.widen({ sources: [], covered: {}, lost: {}, signals: [], bySeq: {}, total }, e).missing || []).map(x => x.key);
          console.log(JSON.stringify([go(0, { missed: { sites: true, foreign: true } }), go(3, { missed: { sites: true } }), go(0, { sites: null, foreign: null }), go(3, { foreign: { lists: [], signals: null } })]));""")
        self.assertEqual(got, [["foreign", "sites"], [], [], ["fda"]])               # 시그널만 받지 못한 회사도 '없음'이 아니다

    def test_product_count_does_not_wait_for_signals(self):
        """2027-01-01 회사 이름과 품목 수는 규제 정보를 기다리지 않는다. 부르는 횟수는 늘지 않고, 실패는 한 번만 알린다."""
        got = _pure("""
          const D = GRM_MEMBER_DATA, log = []; let open, calls = 0, bad = false;
          const row = (n, st) => ({ item_seq: n, item_name: "예시" + n, cancel_name: st });
          globalThis.GRM_MEMBER_SOURCE = { listProducts: async () => { calls++; if (bad) throw new Error("x"); return { total: 3, as_of: "", rows: [row("1", "정상"), row("2", "정상"), row("2", "정상"), row("3", "취하")] }; },
            listSignals: () => new Promise(r => { open = () => r({ sources: [], items: [] }); }) };
          const tick = () => new Promise(r => setTimeout(r, 20));
          (async () => {
            const c = { id: "가", name: "예시" }, a = D.load(c, n => log.push("a" + n)).then(s => log.push("load" + s.products.length));
            await tick(); D.load(c, n => log.push("b" + n)); await tick(); log.push("signals"); open(); await a;
            D.clear(); bad = true; await D.load(c, n => log.push("no" + n)).catch(() => log.push("failed"));
            console.log(JSON.stringify([log, calls]));
          })();""")
        self.assertEqual(got, [["a2", "b2", "signals", "load3", "failed"], 2])
        show = UI[UI.index("  function show(moved)"):UI.index("  function settle(moved, box)")]
        self.assertIn('D.load(company, waiting(mine, h.v === "signals" || h.v === "products"))', show)

    def test_a_company_abroad_is_named_once_and_counted_as_products(self):
        """해외 회사는 영문 이름이 곧 이름이라 두 번 적지 않는다. 허가 아닌 품목이 섞이면 '허가 품목'이라 하지 않는다."""
        self.assertIn('EN && c.name_en && c.name_en !== cname(c) ? el("small"', UI)
        self.assertIn('EN && c.name_en !== cname(c) && c.name_en]', UI)
        self.assertIn('[c.country && c.n_other ? T("품목", "Products") :', UI)

    def test_fda_sources_are_listed_once_the_site_is_linked(self):
        """251 허가가 없어도 FDA 시설번호로 이어진 회사는 FDA 자료를 조회한 회사다. 이어지지 않았으면 0 으로 적지 않는다."""
        got = _pure("""const go = sg => { const s = P.widen({ sources: [], covered: {}, lost: {}, signals: [], bySeq: {}, total: 0 }, { foreign: { lists: [], made: {}, signals: sg } }); return [!!s.foreign, !!(s.foreign || {}).linked, !!s.covered.us_firm]; };
          const ok = { at: "2026-12-31", late: false }, checked = { fda_483: ok, fda_warning_letter: ok, fda_recall: ok, fda_import_alert: ok };
          console.log(JSON.stringify([go({ items: [], checked, fda_linked: true }), go({ items: [], checked, fda_linked: false }), go({ items: [], checked })]));""")
        self.assertEqual(got, [[True, True, True], [False, False, False], [False, False, False]])
        self.assertIn("fda_linked: r.fda_linked === true", (M / "member-company-source.js").read_text(encoding="utf-8"))
        self.assertEqual(UI.count('lands().indexOf("US") >= 0'), 1)                    # fdaOn 한 곳에서만 정한다

    def test_missing_late_and_none_read_differently(self):
        """(가) 실패 (나) 늦음, 뒤늦게 옴 (다) 없음 — 화면의 글을 실제 함수로 그려 견준다."""
        cut = lambda a, b: UI[UI.index(a):UI.index(b, UI.index(a))]
        code = cut("  function gaps(", "  function fold(") + cut("  function home()", "  // 묶음 한 건") + cut("  function since()", "  var open = {};")
        got = _pure("""
          const flat = c => c == null || c === false ? "" : Array.isArray(c) ? c.map(flat).filter(Boolean).join(" | ") : typeof c === "object" ? c.text : String(c);
          const el = (t, a, ...c) => ({ text: a && a["class"] === "mc-off" ? "" : c.map(flat).filter(Boolean).join(" "), style: {} }), ko = el, ic = () => null;
          const button = (cls, text) => { const o = { style: {}, get text() { return this.style.visibility === "hidden" ? "" : "[" + text + "]"; } }; return o; };
          const link = (cls, v, id, t) => ({ text: flat(t) }), sec = (t, b) => ({ text: "## " + flat(t) + " " + flat(b) });
          const EN = false, T = (k, e) => k, N = String, cnt = String, tx = (o, k) => o[k], stamp = String, D = { local: () => true }, company = { id: "k", name: "예시" }, cname = c => c.name;
          const KIND = { cases: "동일 성분 회수", fda: "FDA", regs: "고시" }, SORTS = [], FEW = 5, LAND = { KR: "한국", US: "미국", EU: "EU" }, STATUS = {}, on = "home", MADE = "", lost = null, bell = null, NOLIC = "";
          const sortName = k => k, ownT = () => "회수·처분", groups = () => ({ rest: [] }), sets = () => ({}), here = () => ({ f: "" }), staleBox = () => null, drawMail = () => {}, plain = () => null, base = () => null, madeSec = () => null, consigned = () => null, open = {}, hasMade = () => false, maker = () => false, byName = () => 0, ftable = () => null;
          const farAll = () => state.foreign ? state.foreign.products : [], listed = k => farAll().filter(p => p.country === k && p.status === "active" && !p.unmarked), lands = () => ["US", "EU"].filter(k => farAll().some(p => p.country === k)), tabless = () => false;   // 253: 제품 탭이 있는 회사
          let out, state; const put = l => { out = flat(l); }, view = null, document = null, live = {};
          """ + code + """
          const draw = (more, products) => { state = Object.assign({ company, products: products || [{ status: "active" }], total: 1, sources: [{ name: "식약처", ok_at: "2026" }], covered: { own: 1, inspection: 1, term: 1, regs: 1, cases: 1 }, lost: {}, changes: [], signals: [] }, more); home(); return out; };
          const at = a => ({ missing: [{ key: "foreign", name: "미국·EU 품목과 FDA 자료", at: a }] });
          const label = P.widen({ sources: [], covered: {}, lost: {}, signals: [], bySeq: {}, total: 1 }, { foreign: { lists: [{ country: "US", own: true, status: "active", items: [{ permit_no: "ANDA1", name: "Y", unmarked: true, products: [] }] }], signals: { items: [] } } }).foreign;
          console.log(JSON.stringify([draw(at("fail")), draw(at("wait")), draw(at("new")), draw({}), draw({ foreign: label }, [{ status: "expired" }]), draw({}, [{ status: "expired" }]),
            (() => { company.country = "US"; const st = P.widen({ sources: [], covered: {}, lost: {}, signals: [], bySeq: {}, total: 0 }, { foreign: { lists: [{ country: "US", own: true, status: "active", items: [{ permit_no: "ANDA1", name: "Y", products: [] }] }], signals: null } }); return draw(Object.assign(st, { total: 0 }), []); })()]));""")
        fail, wait, new, none, label, ended, nofda = got
        # 미국 회사인데 FDA 자료를 하나도 받지 못했다 — 조회한 것이 없으니 '해당 사항 없음'도 '조회한 자료 없음'도 적지 않는다
        self.assertIn("FDA 회수·실사 자료 조회 실패 [재조회]", nofda)
        self.assertIn("## 규제 정보 조회 실패", nofda)
        for word in ("해당 사항 없음", "조회한 자료", " 0"):
            self.assertNotIn(word, nofda)
        self.assertEqual(len({fail, wait, new, none}), 4)
        what = "미국·EU 품목과 FDA 자료"
        self.assertIn(what + " 조회 실패 [재조회]", fail)
        self.assertIn("조회 실패 " + what, fail)                                       # 조회 범위에도
        self.assertIn(what + " 조회 중", wait)
        self.assertNotIn("조회 실패", wait)
        self.assertIn(what + " 조회 완료 [표시]", new)
        for text in (fail, wait, new):
            self.assertIn("## 조회한 자료에 해당 사항 없음", text)
        self.assertIn("## 해당 사항 없음", none)
        self.assertNotIn(what, none)
        self.assertIn("미국 라벨 품목 1개", label)                                      # 원 포장 표시 없는 라벨뿐인 회사
        for text in (label, ended):
            self.assertNotIn("0개", text)

    def test_a_manufacturer_without_licences(self):
        self.assertTrue(self._run("maker")["sites"])
        self.assertEqual(self._run("fail:member_firm_sites")["steps"], [[]])
        self.assertNotIn("member_firm_sites", self._run("on")["calls"])
        self.assertFalse(self._run("fail:member_firm_sites")["failed"])

    def test_a_company_abroad(self):
        o = self._run("abroad")
        self.assertEqual((o["n"], o["failed"]), (620, False))
        self.assertEqual(set(o["calls"]), {"foreign_permit_items", "foreign_signals_for_firm"})

    def test_wording(self):
        for word in ("허가 제품 0개", "우리 회사", "우리 제품", "의약외품 제품", "DMF 제품"):
            self.assertNotIn(word, UI)
        self.assertIn('MADE = T("라벨에 제조소로 기재된 미국 품목"', UI)
        # 회수는 모으기 시작한 날 뒤에 공개된 것만 있다. 0 옆에 그 날을 적는다
        self.assertIn('T(d + " 이후 공개분", "Published since " + d)', UI)
        self.assertIn('T("더 보기", "Show more")', UI)                  # 제조소 제품은 남은 수를 적지 않는다
        self.assertIn('mixed ? T("규제 정보가 있는 품목", "Products with regulatory items")', UI)   # 나라가 섞이면 더한 수를 적지 않는다


LOCAL = r"""
const calls = [], seen = [], store = {};
globalThis.localStorage = {getItem: k => k in store ? store[k] : null, setItem: (k, v) => { store[k] = String(v); }, removeItem: k => { delete store[k]; }};
const FN = {
  member_firm_search: a => ({items: [
    {entp_key: '가상제약', entp_name: '가상제약(주)', total: 2, active: 2, sample_items: ['가상정'], numbers: [{entp_no: '1', entp_name: '가상제약(주)'}, {entp_no: '2', entp_name: '가상제약'}]},
    {entp_key: '허가없음', entp_name: '허가없음', total: 0, active: 0, permits: false, recalls: 1, actions: 1, sample_items: [], numbers: [{entp_no: null, entp_name: '허가없음'}]}]}),
  mfds_permit_items_for_firm: a => ({total: 1, items: [{item_seq: '200000001', item_name: '가상정', entp_name: '가상제약', entp_no: '1', cancel_name: '정상'}], synced: {at: '2026-12-29T09:40:00Z'}}),
  mfds_permit_item_detail: a => ({item_seq: a.p_item_seq, item_name: '가상정'}),
  member_signal_list: a => (seen.push(a.p_entp_key === undefined ? null : a.p_entp_key), {sources: [{name: 'p', ok_at: new Date().toISOString()}], items: [{id: 'n:1', title: 't', url: 'https://example.com/n', match: {seqs: ['200000001']}}]})
};
let auth;
globalThis.document = {getElementById: () => ({getAttribute: k => k})};
globalThis.supabase = {createClient: () => ({
  auth: {onAuthStateChange: f => { auth = f; }},
  functions: {invoke: (fn) => { calls.push(['fn:' + fn]); return Promise.resolve({data: {ok: true, status: 'none'}}); }},
  rpc: (fn, args) => { calls.push([fn, args]); return FN[fn] ? Promise.resolve({data: JSON.parse(JSON.stringify(FN[fn](args)))}) : Promise.resolve({error: {message: 'no'}}); }
})};
%s
%s
%s
(async () => {
  const D = GRM_MEMBER_DATA, out = {}, tick = () => new Promise(r => setTimeout(r, 5));
  const as = async id => { auth(id ? 'SIGNED_IN' : 'SIGNED_OUT', id ? {user: {id, email: 'x'}} : null); await tick(); };
  D.onSession(() => {});
  out.local = D.local();
  await as('u1');
  out.before = await D.registration();
  const f = await D.searchCompanies('가상');
  await D.register('가상제약');
  const r = await D.registration(); out.reg = [r.company.id, r.company.entps.map(e => e.no)];
  const s = await D.load(r.company); out.signals = s.signals.length;
  await D.register('허가없음');
  out.noPermits = (await D.load((await D.registration()).company)).signals.length;
  out.alerts = await D.alerts().then(() => 'ok', () => 'off');
  out.setAlerts = await D.setAlerts(true, 'ko').then(() => 'ok', () => 'off');
  await as(null); out.out = await D.registration();     // 로그아웃: 앞사람 것을 읽지 않는다
  await as('u2'); out.other = await D.registration();   // 같은 PC 의 다른 계정
  await D.searchCompanies('가상'); await D.register('가상제약');
  await as('u1'); out.back = (await D.registration()).company.id;
  out.keys = Object.keys(store).sort();
  await D.unregister(); out.after = [await D.registration(), Object.keys(store).sort()];
  out.fns = [...new Set(calls.map(x => x[0]))].sort(); out.seen = seen;
  console.log(JSON.stringify(out));
})();
"""


@unittest.skipUnless(shutil.which("node"), "node 없음")
class LocalSourceTest(unittest.TestCase):
    """GRM_MEMBER_COMPANY=local — 처리방침에 '등록한 회사·확인함'이 적히기 전에 열 수 있게, 회원이 고른 것은 서버에 가지 않는다."""

    @classmethod
    def setUpClass(cls):
        r = subprocess.run([shutil.which("node"), "-"], input=LOCAL % (DATA, LIVE_JS, LOCAL_JS), capture_output=True, text=True, encoding="utf-8", timeout=60)
        if r.returncode:
            raise AssertionError(r.stderr[-1500:])
        cls.o = json.loads(r.stdout)

    def test_member_store_functions_are_never_called(self):
        self.assertTrue(self.o["local"])
        self.assertEqual(self.o["fns"], ["foreign_counts_for_entp", "member_firm_search", "member_signal_list", "mfds_dmf_for_firm", "mfds_permit_items_for_firm", "mfds_quasi_items_for_firm"])
        code = re.sub(r"/\*.*?\*/|//[^\n]*", "", LOCAL_JS, flags=re.S)
        for word in ("member_item", "member_note", "member_alert", "member_data_clear", ".rpc(", "fetch(", "functions.invoke", "console."):
            self.assertNotIn(word, code, word)

    def test_signals_are_read_by_company_key_only(self):
        # 등록한 회사도 미리 보기와 같은 길(member_signal_list(p_entp_key)) — 회원 표를 읽지 않는다.
        self.assertTrue(self.o["seen"])
        self.assertNotIn(None, self.o["seen"])
        self.assertEqual(set(self.o["seen"]), {"가상제약", "허가없음"})

    def test_choice_stays_in_this_browser(self):
        self.assertIsNone(self.o["before"])
        self.assertEqual(self.o["reg"], ["가상제약", ["1", "2"]])
        self.assertEqual(self.o["signals"], 1)

    def test_a_company_without_licensed_products_shows_its_recalls(self):
        self.assertEqual(self.o["noPermits"], 1)

    def test_no_alert_mail(self):
        self.assertEqual((self.o["alerts"], self.o["setAlerts"]), ("off", "off"))
        self.assertIn("if (D.local()) return;", UI)
        # 알림 메일 칸을 화면에 넣는 자리는 모두 local 을 본다(불러오기 실패 화면 포함 — 12-30 점검팀이 찾은 '불러오는 중' 칸)
        places = re.findall(r"[^\n;]*(?:push\(bell\)|\? bell :)[^\n;]*", UI)
        self.assertGreaterEqual(len(places), 2)
        for p in places:
            self.assertIn("!D.local()", p, p)

    def test_each_account_has_its_own_slot(self):
        self.assertIsNone(self.o["out"])
        self.assertIsNone(self.o["other"])
        self.assertEqual(self.o["back"], "허가없음")   # u1 이 마지막에 고른 회사, u2 의 선택과 섞이지 않는다
        self.assertEqual([k for k in self.o["keys"] if k != "grm-mc-home"], ["grm-mc-local:u1", "grm-mc-local:u2"])   # grm-mc-home 은 줄 수뿐
        self.assertEqual(self.o["after"], [None, ["grm-mc-local:u2"]])

    def test_account_deletion_clears_the_slot(self):
        js = (WEB_DIR / "assets" / "reactions.js").read_text(encoding="utf-8")
        ok = js[js.index('fetch(SUPA_URL + "/functions/v1/account-delete"'):]
        ok = ok[ok.index("if (r.ok) {"):ok.index("signOut")]
        self.assertIn('window.localStorage.removeItem("grm-mc-local:" + session.user.id)', ok)
        self.assertIn('PREFIX = "grm-mc-local:"', LOCAL_JS)

    def test_one_short_line_says_where_it_is_kept(self):
        self.assertEqual(UI.count('T("이 브라우저에만 저장", "Saved in this browser only")'), 1)


@unittest.skipUnless(shutil.which("node"), "node 없음")
class DataTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.o = _node("localhost")

    def test_sample_is_dead_on_the_public_domain(self):
        self.assertEqual(_node("grm-solutions.com"), {"stopped": True})
        self.assertEqual(_node("www.grm-solutions.com"), {"stopped": True})

    def test_company_search(self):
        f = self.o["find"]
        self.assertEqual(f["예시"], ["s1", "s2", "s3", "s4"])
        for q in ("(주) 예시 제약", "주식회사 예시제약", "yesi pharm", "예시약품공업", "90002"):
            self.assertEqual(f[q], ["s1"], q)
        self.assertEqual(f["가상약품(주)"], ["a1"])
        self.assertEqual(f["gasang medi"], ["a2"])
        self.assertEqual(f["없는회사"] + f["예"], [])

    def test_two_permit_numbers_become_one_company(self):
        self.assertEqual(self.o["entps"], 2)
        self.assertEqual(self.o["kinds"], ["90001", "90002"])
        self.assertEqual(self.o["count"][0], self.o["count"][1])

    def test_only_what_the_licence_says(self):
        n = self.o["grades"]
        self.assertEqual((n["예시나프록센현탁액"], n["예시케토프로펜겔"], n["예시트로메타몰점안겔"]), ("blank", "listed", ""))
        self.assertEqual(list(n.values())[:2], ["listed"] * 2)    # 공지에 적힌 등급을 먼저 보인다
        self.assertEqual(self.o["count"][3], 1)                   # 첨가제 칸이 빈 제품은 따로 센다

    def test_the_member_is_asked_nothing(self):
        # 대표 결정: 회원이 하는 일은 회사 등록이다(12-30 '확인함'도 뺐다).
        for word in ("answer", "report", "asks", "radio", "textarea", '"date"', "제출함", "미제출", "해당 아님", "맞지 않음"):
            self.assertNotIn(word, UI, word)
        self.assertNotIn("member_answer", LIVE_JS)
        self.assertEqual(UI.count("D.check("), 0)

    def test_matching_is_by_whole_name_and_active_products(self):
        self.assertEqual(self.o["dex"], [])
        self.assertEqual(self.o["ibForms"], [])      # 정제 회수를 시럽에 잇지 않는다
        self.assertGreater(self.o["ibN"], 0)
        self.assertEqual(self.o["ended"], 0)
        self.assertTrue(self.o["own"])
        self.assertEqual(self.o["due"], "2026-08-01")

    def test_other_companies_cases_get_no_verdict(self):
        self.assertEqual(self.o["cases3"], [[True, False]] * 3)

    def test_carbomer_names_on_permits(self):
        n = self.o["names"]
        for name in ("카보머934", "카보머941", "카보머1342", "카르보머934P", "카르복시비닐폴리머940", "카보머(940)"):
            self.assertEqual(n[name], "listed", name)
        for name in ("카보머호모폴리머", "카보머호머폴리머", "카르보머스", "카보머 인터폴리머"):
            self.assertEqual(n[name], "blank", name)
        for name in ("카보머971G", "카보머980"):
            self.assertEqual(n[name], "", name)
        self.assertIsNone(n["카보머나트륨혼합물"])
        self.assertIsNone(n["정제수"])
        # 둘이 함께 있으면 순서와 무관하게 대상 등급이 이긴다
        self.assertEqual(self.o["two"], ["listed", "listed"])

    def test_why_a_product_is_linked(self):
        self.assertEqual(self.o["check"], [["name", "x"], ["product", "x"], ["excipient", "정제수"], None])

    def test_history_splits_after_dates_only(self):
        self.assertEqual(self.o["hist"], [{"what": "제조원/수입원 변경", "date": "2020-01-02"}, {"what": "성상변경", "date": "2019-03-04"}])

    def test_blank_excipients_reach_excipient_signals_only(self):
        self.assertEqual(self.o["blankOn"], [1, 1, 0])

    def test_deadline_rule_is_the_mail_rule(self):
        # 같은 파일을 파이썬 시험(mfds_reeval.deadlines)도 읽는다 — 화면과 메일이 다른 날을 말하지 않게.
        self.assertGreaterEqual(len(self.o["cases"]), 13)
        for name, got, want in self.o["cases"]:
            self.assertEqual(got, want, name)
        one, nothing = self.o["single"]
        self.assertEqual((one["next_due"], one["tracks"][0]["track"], one["tracks"][0]["stages"][0]["passed"]), ("2026-01-02", None, False))
        self.assertEqual(nothing, {"next_due": None, "next": [], "tracks": []})

    def test_every_deadline_is_shown_without_asking(self):
        d = lambda n: (datetime.now(timezone(timedelta(hours=9))) + timedelta(days=n)).date().isoformat()
        self.assertEqual(self.o["term"], [[["product"] * 3, d(3), [[True, False], [True], [True]]], [["name"], d(16), [[False], [False, None]]]])

    def test_notes_are_not_read(self):
        self.assertEqual(self.o["notes"], [0, 0])

    def test_a_source_without_a_check_time_is_not_an_outage(self):
        self.assertEqual(self.o["fixed"], [False, "2999"])
        self.assertTrue(self.o["untimed"])

    def test_notice_targets(self):
        # 공고 목록에 있어도 취하된 제품(997000007)은 제출 대상으로 세지 않는다
        self.assertEqual(self.o["notice"], [["997000005", "997000006"], 0, ["997000007"]])
        # 가상 제품을 실제 공고의 대상으로 보이지 않는다
        self.assertEqual(self.o["fictional"], 0)

    def test_permit_rows_parse(self):
        syrup, oint, mgo, cap = self.o["real"][:4]
        self.assertEqual((syrup["act"], len(syrup["mat"]), len(syrup["ex"]), syrup["hist"]), (4, 4, 15, 5))
        self.assertEqual(syrup["permit"], "1969-01-09")
        self.assertEqual(syrup["mat"][0], {"name": "염산노스카핀", "amount": "120밀리그램", "per": "100밀리리터", "spec": "KP"})
        self.assertEqual(oint["mat"][0]["spec"], "영국약전80")
        # 같은 이름은 코드가 달라도(M223556·M244534) 한 번만
        self.assertEqual(cap["act"], 1)
        self.assertEqual(len(cap["ex"]), len(set(cap["ex"])))
        self.assertEqual(cap["codes"][cap["ex"].index("스테아르산마그네슘")], 2)
        self.assertEqual(mgo["st"], "active")
        self.assertEqual([p["exp"] for p in self.o["real"][:4]], [True, False, False, True])
        self.assertEqual((syrup["form"], syrup["kind"], oint["kind"]), ("완제의약품", "허가", "신고"))
        self.assertEqual((mgo["chart"], mgo["contract"], oint["contract"]), ("백색의 원형정제", "", "가상위탁주식회사"))
        self.assertEqual(syrup["docs"], ["ee"])                    # 식약처 주소가 아닌 것은 버린다

    def test_gaps_are_visible(self):
        self.assertEqual(self.o["partial"], [2, 342])
        self.assertEqual(self.o["empty"], [0, 0])
        self.assertEqual(self.o["status"], ["active", "expired", "withdrawn", "withdrawn", "unknown", "unknown"])
        self.assertEqual(self.o["stale"], [True, [True, False]])
        self.assertTrue(self.o["nosource"])
        self.assertEqual((self.o["fail"], self.o["retry"]), ("rejected", "ok"))



OFF_JS = (M / "member-alert-off.js").read_text(encoding="utf-8")
OFF_RUN = r"""
const calls = [], nodes = [];
function node(tag) { const n = { tag, children: [], attrs: {}, className: "", textContent: "", disabled: false, ev: {},
  setAttribute(k, v) { this.attrs[k] = v; }, appendChild(c) { this.children.push(c); }, removeChild(c) { this.children = this.children.filter(x => x !== c); },
  insertBefore(c) { this.children.unshift(c); }, addEventListener(k, f) { this.ev[k] = f; }, focus() {} }; nodes.push(n); return n; }
const main = node("main"), cfg = { getAttribute: k => ({ "data-url": "https://db.test/", "data-key": "anon" })[k] };
globalThis.document = { documentElement: { lang: LANG }, readyState: "complete", body: main, createElement: node,
  getElementById: id => id === "grm-reactions-cfg" ? cfg : null, querySelector: () => main };
globalThis.location = { hash: HASH, pathname: "/me/", search: "" };
let replaced = null;
globalThis.history = { state: null, replaceState(s, t, u) { replaced = u; } };
globalThis.fetch = (u, o) => { calls.push([u, o]); return Promise.resolve({ ok: OK, json: () => Promise.resolve({ ok: true }) }); };
%s
(async () => {
  const box = main.children[0], btn = box && box.children.find(c => c.tag === "button");
  const before = calls.length;
  if (btn) { btn.ev.click(); await new Promise(r => setTimeout(r, 0)); await new Promise(r => setTimeout(r, 0)); }
  const say = box && box.children.find(c => c.tag === "p");
  console.log(JSON.stringify({ replaced, before, calls: calls.map(c => [c[0], JSON.parse(c[1].body), c[1].method]), say: say && say.textContent,
    btnLeft: !!(box && box.children.find(c => c.tag === "button")), shown: !!box }));
})();
"""


class MailOffTest(unittest.TestCase):
    TOKEN = "bW6HKzTDZrhXZTMm_D1sdZlDN7SznFdgFPp677Pemo4"   # 서명뿐 — 회원 번호가 주소에 없다

    def run_off(self, hash_, lang="ko", ok=True):
        code = f"const LANG={json.dumps(lang)}, HASH={json.dumps(hash_)}, OK={json.dumps(ok)};" + OFF_RUN % OFF_JS
        r = subprocess.run([shutil.which("node"), "-"], input=code, capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def test_button_turns_off_and_token_leaves_the_address(self):
        out = self.run_off("#off=" + self.TOKEN)
        self.assertEqual(out["replaced"], "/me/#alerts")
        self.assertEqual(out["before"], 0)          # 열기만 해서는 끄지 않는다(미리 열기·검사기)
        self.assertEqual(out["calls"], [["https://db.test/functions/v1/member-alert-off", {"t": self.TOKEN}, "POST"]])
        self.assertTrue(out["say"].startswith("알림 메일 수신이 해제되었습니다"))
        self.assertFalse(out["btnLeft"])

    def test_failure_keeps_the_button(self):
        out = self.run_off("#off=" + self.TOKEN, lang="en", ok=False)
        self.assertTrue(out["say"].startswith("Could not turn them off"))
        self.assertTrue(out["btnLeft"])

    def test_other_addresses_do_nothing(self):
        for h in ("", "#alerts", "#off=", "#off=abc.def", "#signals", "#off=00000000-0000-4000-8000-000000000001.bW6HKzTDZrhXZTMm_D1sdZlDN7SznFdgFPp677Pemo4"):
            out = self.run_off(h)
            self.assertEqual((out["shown"], out["replaced"], out["calls"]), (False, None, []), h)

    def test_no_explainer_and_one_call(self):
        self.assertEqual(OFF_JS.count("fetch("), 1)
        self.assertNotIn("localStorage", OFF_JS)
        self.assertNotIn("console.", OFF_JS)



class IngredientMatchParityTest(unittest.TestCase):
    """원료 규제의 해당 제품 — 화면 judge 의 답이 공용 시험 자료(tests/member_ingr_match_cases.json)와 같다.
    알림 메일 쪽(235 member_ingr_hit)은 tests/sql/member_alert_items.sql 이 같은 자료로 본다."""

    def test_screen_agrees_with_the_shared_cases(self):
        data = json.loads((M.parents[1] / "tests" / "member_ingr_match_cases.json").read_text(encoding="utf-8"))
        cases = [dict(c, match=data[c["match"]] if isinstance(c["match"], str) else c["match"]) for c in data["cases"]]
        got = _pure("""const C = %s; console.log(JSON.stringify(C.map(c => {
          const h = P.judge({match: c.match}, P.product({item_seq: '1', item_name: '가상정', cancel_name: '정상', main_ingr_raw: c.main, ingr_raw: c.ingr}));
          return !!h && h.field !== 'blank'; })));""" % json.dumps(cases, ensure_ascii=False))
        self.assertEqual(got, [c["hit"] for c in cases], [c["why"] for c, g in zip(cases, got) if g != c["hit"]])


MOVE = r"""
const calls = [], store = {}, items = {};
globalThis.localStorage = {getItem: k => k in store ? store[k] : null, setItem: (k, v) => { store[k] = String(v); }, removeItem: k => { delete store[k]; }};
let uidNow = '';
const FN = {
  member_firm_search: a => ({items: [{entp_key: '가상제약', entp_name: '가상제약(주)', total: 2, active: 2, sample_items: ['가상정'], numbers: [{entp_no: '1', entp_name: '가상제약(주)'}]}]}),
  member_item_list: () => (items[uidNow] || []),
  member_item_add: a => { items[uidNow] = (items[uidNow] || []).concat(a.p_items.map(x => ({...x, created_at: new Date().toISOString()}))); return a.p_items.length; },
  member_item_remove: a => 0
};
let auth, fail = '';
globalThis.document = {getElementById: () => ({getAttribute: k => k})};
globalThis.supabase = {createClient: () => ({
  auth: {onAuthStateChange: f => { auth = f; }},
  functions: {invoke: () => Promise.resolve({data: {ok: true}})},
  rpc: (fn, args) => { calls.push(fn); return fn === fail || !FN[fn] ? Promise.resolve({error: {message: 'no'}}) : Promise.resolve({data: JSON.parse(JSON.stringify(FN[fn](args)))}); }
})};
%s
%s
%s
(async () => {
  const D = GRM_MEMBER_DATA, out = {}, tick = () => new Promise(r => setTimeout(r, 5));
  const as = async id => { uidNow = id || ''; auth(id ? 'SIGNED_IN' : 'SIGNED_OUT', id ? {user: {id, email: 'x'}} : null); await tick(); };
  D.onSession(() => {});
  store['grm-mc-local:u1'] = JSON.stringify({company: {id: '가상제약', name: '가상제약(주)', entps: [{no: '9'}]}, notes: {'n:1': {status: 'done'}}});
  store['grm-mc-local:u2'] = JSON.stringify({company: {id: '없는회사', name: '없는회사'}});
  out.local = D.local();
  await as(null); out.signedOut = D.pending();
  await as('u1');
  out.pending = D.pending(); out.untouched = [Object.keys(store).sort(), calls.slice()];   // 보이기만 하고 부르지도 옮기지도 않는다
  fail = 'member_item_add'; out.failed = await D.moveLocal().then(() => 'ok', () => 'rejected'); out.keptAfterFail = 'grm-mc-local:u1' in store; fail = '';
  const r = await D.moveLocal(); out.moved = [r.company.id, (await D.registration()).company.entps.map(e => e.no), 'grm-mc-local:u1' in store, D.pending()];
  out.u2kept = 'grm-mc-local:u2' in store;   // 다른 계정의 칸은 건드리지 않는다
  await as('u2'); out.u2 = D.pending(); out.u2move = await D.moveLocal().then(() => 'ok', e => e.message); out.u2still = 'grm-mc-local:u2' in store;
  await D.dropLocal(); out.dropped = ['grm-mc-local:u2' in store, D.pending()];
  out.fns = [...new Set(calls)].sort();
  console.log(JSON.stringify(out));
})();
"""


@unittest.skipUnless(shutil.which("node"), "node 없음")
class MoveToAccountTest(unittest.TestCase):
    """서버 저장(=1) 첫 로그인 — 브라우저 칸의 회사는 회원이 '계정에 저장'을 눌러야만 옮기고, 그 뒤 칸을 비운다."""

    @classmethod
    def setUpClass(cls):
        r = subprocess.run([shutil.which("node"), "-"], input=MOVE % (DATA, LIVE_JS, MOVE_JS), capture_output=True, text=True, encoding="utf-8", timeout=60)
        if r.returncode:
            raise AssertionError(r.stderr[-1500:])
        cls.o = json.loads(r.stdout)

    def test_nothing_moves_until_the_member_presses(self):
        o = self.o
        self.assertFalse(o["local"])
        self.assertIsNone(o["signedOut"])
        self.assertEqual(o["pending"], {"id": "가상제약", "name": "가상제약(주)", "name_en": ""})
        self.assertEqual(o["untouched"], [["grm-mc-local:u1", "grm-mc-local:u2"], []])

    def test_move_saves_then_empties_the_slot(self):
        self.assertEqual((self.o["failed"], self.o["keptAfterFail"]), ("rejected", True))   # 실패하면 칸을 지우지 않는다
        self.assertEqual(self.o["moved"], ["가상제약", ["1"], False, None])   # 칸의 허가번호(9)가 아니라 다시 찾은 줄로 등록
        self.assertTrue(self.o["u2kept"])

    def test_a_company_not_found_again_is_not_moved(self):
        self.assertEqual(self.o["u2"]["id"], "없는회사")
        self.assertEqual((self.o["u2move"], self.o["u2still"]), ("member: company", True))
        self.assertEqual(self.o["dropped"], [False, None])

    def test_only_registration_functions_are_called(self):
        self.assertEqual(self.o["fns"], ["member_firm_search", "member_item_add", "member_item_list"])
        self.assertNotIn("notes", MOVE_JS.split("*/", 1)[1])   # 확인함 기록은 옮기지 않는다

    def test_account_with_a_company_only_offers_delete(self):
        # 다른 PC 에서 먼저 등록한 계정: 같은 회사면 말없이 비우고, 다른 회사면 '지우기'만(옮기지 않는다).
        reg = UI[UI.index("function loadRegistration()"):UI.index("adopt();")]
        self.assertIn("if (p && p.id === company.id) D.dropLocal()", reg)
        box = UI[UI.index("function staleBox()"):UI.index("function moveBox(mine)")]
        self.assertIn('T("이 브라우저에 저장한 회사: "', box)
        self.assertIn("D.dropLocal()", box)
        self.assertNotIn("moveLocal", box)
        self.assertIn("out.push(staleBox());", UI)

    def test_screen_asks_only_without_a_registration(self):
        self.assertIn("company ? staleBox() : moveBox(mine),", UI)
        self.assertIn('T("계정에 저장", "Save to my account")', UI)
        self.assertIn('T("저장 없이 삭제", "Delete without saving")', UI)
        body = UI[UI.index("function moveBox(mine)"):UI.index("function search(id")]
        self.assertNotIn("setTimeout", body)    # 저절로 옮기지 않는다
        self.assertEqual(body.count("D.moveLocal"), 1)



class OtherFirmCases236Test(unittest.TestCase):
    """236 다른 회사 회수(한 줄 = 성분 조합 + 제형)와 마약류·임상시험 회사 단위."""

    def test_case_links_only_the_products_the_server_chose(self):
        got = _pure("""const a = P.product({item_seq: '1', item_name: '가정', cancel_name: '정상', main_ingr_raw: '가'}),
          b = P.product({item_seq: '2', item_name: '가정2', cancel_name: '정상', main_ingr_raw: '가'}),
          s = P.signalView({kind_code: 'case', ref: true, match: {case_seqs: ['1'], actives: ['가']}, case_count: 3, case_firms: 2}, [a, b]);
          console.log(JSON.stringify([s.hits.map(h => h.seq), s.own, s.firmwide, s.ref, s.case_count, s.case_firms]));""")
        self.assertEqual(got, [["1"], False, False, True, 3, 2])

    def test_clinical_and_narcotic_actions_are_company_wide(self):
        got = _pure("""const v = r => { const s = P.signalView({kind_code: 'action', match: {}, reach: r}, []); return [s.own, s.firmwide, s.whole]; };
          console.log(JSON.stringify([v(['clinical']), v(['narcotic']), v(['firm', 'narcotic'])]));""")
        self.assertEqual(got, [[True, True, ["clinical"]], [True, True, ["narcotic"]], [True, True, ["firm", "narcotic"]]])
        self.assertIn('if (k === "clinical") return T("임상시험", "Clinical trials");', UI)
        self.assertIn('if (k === "narcotic") return T("마약류", "Narcotics");', UI)

    def test_cases_are_one_list_of_twelve_months(self):
        # 서버가 12개월로 자른다 — 화면은 30·90일로 나누지 않고, 정한 줄 수 뒤 '더 보기'(part)
        body = UI[UI.index("function groups(s)"):UI.index("function groups(s)") + 600]
        self.assertNotIn("older", body)
        self.assertIn('["cases", KIND.cases]', UI)
        self.assertNotIn("이전 사례 보기", UI)
        self.assertIn("function recent(p) { return sigs(p); }", UI)
        self.assertIn("few = open[k] ? list : list.slice(0, n)", UI)

    def test_case_card_shows_counts_products_and_sources(self):
        body = UI[UI.index("function caseCount(g)"):UI.index("// 실사 문서 화면")]
        self.assertIn('T("회수 " + N(n) + "건, 업체 " + N(f) + "곳"', body)
        self.assertIn('T("회수 " + N(l.length) + "건 조회"', body)
        self.assertIn('rel: "noopener noreferrer"', body)
        self.assertIn('/^https:\\/\\//.test(d.url || "")', body)
        self.assertIn('T("동일 성분·제형 품목 " + N(n) + "개"', UI)
        self.assertIn('else if (g.kind_code === "case") body =', UI)


class RegisterScreenTest(unittest.TestCase):
    """12-31 등록 화면 — 로그인 전에도 검색칸이 먼저 보이고, 로그인하면 친 이름으로 이어진다."""
    REG = UI[UI.index("  function register() {"):UI.index("  function staleBox()")]

    def test_name_typed_before_sign_in_is_kept_once_for_half_an_hour(self):
        body = UI[UI.index("  function ask(q)"):UI.index("  function sign(mode)")]
        got = subprocess.run([shutil.which("node"), "-"], input="""const m = new Map(), sessionStorage = {getItem: k => m.has(k) ? m.get(k) : null, setItem: (k, v) => m.set(k, v), removeItem: k => m.delete(k)}, ASK = "a";
          """ + body + """
          const o = []; ask("예시"); o.push(ask(), ask()); m.set("a", JSON.stringify({q: "예시", at: Date.now() - 31 * 6e4})); o.push(ask(), m.size); m.set("a", "{"); o.push(ask());
          process.stdout.write(JSON.stringify(o));""", capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(json.loads(got.stdout or "null"), ["예시", "", "", 0, ""], got.stderr[-600:])
        self.assertEqual(set(re.findall(r"sessionStorage\.\w+\((\w+)", UI)), {"ASK"})
        self.assertEqual(UI.count("sessionStorage."), 3)                       # ask 안에서만 쓴다
        self.assertIn("if (company) ask();", UI)                                # 이미 등록한 회원이면 버린다
        self.assertIn('if (user) { ask(); added = told1 = ""; }', UI)            # 로그아웃하면 지운다

    def test_visitors_are_not_searched(self):
        find = self.REG[self.REG.index("function find()"):self.REG.index("function listed(")]
        self.assertLess(find.index("if (!user) {"), find.index("D.searchCompanies(q)"))
        self.assertIn("return;", find[find.index("if (!user) {"):find.index("D.searchCompanies(q)")])

    def test_no_result_says_what_to_do_next(self):
        self.assertIn('T("검색 결과 없음", "No results")', self.REG)
        self.assertIn('T("이전 상호 또는 회사명 일부로 재검색"', self.REG)
        self.assertIn('T("회사명 또는 이전 상호", "Current or former name")', self.REG)

    def test_registered_is_told_once(self):
        self.assertIn('if (moved) { told1 = added; added = ""; }', UI)
        self.assertIn('on === "home" && told1 ?', UI)
        self.assertIn('out.push(head("home"));', UI)

    def test_tabs_are_hidden_until_a_company_is_added(self):
        self.assertIn("nav.hidden = !full && !panels[on];", UI)
        self.assertIn(".mc-tabs[hidden]", (M / "member-company.css").read_text(encoding="utf-8"))

    def test_newsletter_card_waits_while_registering(self):
        js = (WEB_DIR / "assets" / "reactions.js").read_text(encoding="utf-8")
        nudge = js[js.index("function maybeNudge(user)"):js.index("function showNudge(user)")]
        self.assertIn('hasAttribute("data-mc-reg")) return;', nudge)
        self.assertIn('toggleAttribute("data-mc-reg", !company || h.v === "register")', UI)

    @unittest.skipUnless(shutil.which("node"), "node 없음")
    def test_bottom_subscribe_bar_waits_while_registering(self):
        # base.html 의 아래 띠(#grm-cta)를 그대로 돌린다. 등록 중에는 뜨지 않고 기억도 남기지 않으며, 끝나면 다시 뜬다. 다른 화면은 전과 같다
        base = (WEB_DIR / "templates" / "base.html").read_text(encoding="utf-8").replace("\r\n", "\n")
        code = base[:base.index("var KEY='grm-cta-until'")]
        code = base[code.rindex("<script>") + 8:]
        code = re.sub(r"\{%.*?%\}|\{\{.*?\}\}", "", code[:code.index("</script>")], flags=re.S)
        js = """
          const run = reg => { const cls = new Set(), wrote = [], on = {}; let flag = reg, late;
            const store = {getItem: () => null, setItem: (k, v) => wrote.push(k)};
            const el = {hidden: true, classList: {add: x => cls.add(x), remove: x => cls.delete(x)}, hasAttribute: () => false, contains: () => false, addEventListener() {}, querySelector: () => null};
            const document = {getElementById: i => i === 'grm-cta' ? el : i === 'grm-cta-form' ? null : {addEventListener() {}}, querySelectorAll: () => [], querySelector: () => null, activeElement: null,
              documentElement: {hasAttribute: n => n === 'data-mc-reg' && flag, scrollTop: 900, scrollHeight: 1000}};
            const window = {localStorage: store};
            new Function('document', 'window', 'localStorage', 'sessionStorage', 'location', 'innerHeight', 'addEventListener', 'setTimeout', 'clearTimeout', CODE)(
              document, window, store, store, {search: ''}, 800, (t, f) => { on[t] = f; }, f => { late = f; return 1; }, () => {});
            const seen = []; late(); seen.push(cls.has('on')); on.scroll(); seen.push(cls.has('on')); flag = false; on.scroll(); seen.push(cls.has('on')); return [seen, wrote]; };
          console.log(JSON.stringify([run(true), run(false)]));"""
        r = subprocess.run([shutil.which("node"), "-"], input="const CODE = " + json.dumps(code) + ";\n" + js, capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout), [[[False, False, True], []], [[True, True, True], []]])
        # 등록을 마친 회원에게도 아래 띠는 보이지 않는다(2027-01-01). 오른쪽 위 상자(data-mc-reg)는 등록하는 동안만 쉰다
        self.assertIn("[data-mc-page] .grm-cta{display:none}", (M / "member-company.css").read_text(encoding="utf-8"))
        self.assertIn('document.documentElement.setAttribute("data-mc-page", "");', UI)
        # 휴대폰에서는 구르미가 회사 줄의 '선택' 단추를 덮는다 — 등록하는 동안 감춘다
        self.assertIn("[data-mc-reg] :is(.grm-pet,.grm-pet-docks){display:none}", (M / "member-company.css").read_text(encoding="utf-8"))


class RegisterMailOptInTest(unittest.TestCase):
    """12-30 알림 메일은 회원이 고른 때만 — 등록 단추 위 칸, 처음엔 고르지 않음, 고르지 않아도 등록."""

    def test_mail_goes_on_only_when_ticked(self):
        on = UI[UI.index("function mailOn(want)"):UI.index("function register()")]
        self.assertIn("if (!want || !want.box.checked || D.local() || (mail.d && mail.d.enabled)) return;", on)
        self.assertIn("setMail(true)", on)
        self.assertNotIn("setMail(false)", on)
        pick = UI[UI.index("function pick(c, b, want)"):UI.index("var off = null")]
        self.assertIn("if (first) mailOn(want);", pick)
        self.assertIn("D.register(c.id)", pick)                         # 등록은 칸과 상관없이
        self.assertEqual(UI.count("mailOn(want);"), 2)                   # 등록, 계정으로 옮기기
        self.assertNotIn("mailOn();", UI)

    def test_box_starts_unticked_above_the_add_buttons(self):
        opt = UI[UI.index("function optIn(id)"):UI.index("function mailOn(want)")]
        self.assertIn('el("input", { type: "checkbox", id: id })', opt)
        self.assertNotIn("checked", opt)
        self.assertIn('T("신규 규제 정보·기한 알림 메일 수신"', opt)
        self.assertIn('"for": id', opt)
        self.assertIn("D.local() || (mail.d && mail.d.enabled)", opt)    # 브라우저 저장·이미 켬은 칸 없음
        self.assertIn('want ? want.row : null, el("div", { "class": "mc-r-go" }, b,', UI)   # 확인 화면의 등록 단추 바로 위
        self.assertIn('want = company ? null : optIn("mc-opt-reg")', UI)  # 회사를 바꿀 때는 없음
        self.assertIn('want ? want.row : null, el("div", { "class": "mc-mvb" }, b1, b2)', UI)   # 계정으로 옮기기도 같음
        self.assertNotIn("mc-consent", UI)
        self.assertNotIn("등록하면 이 회사의 새 소식과 기한을 알림 메일로 받습니다", UI)

    def test_later_button_for_members_who_did_not_tick(self):
        self.assertIn('if (b && d && !d.enabled && !mail.busy) b.textContent = T("알림 메일 수신 설정", "Turn on email alerts");', UI)
        self.assertIn("if (!D.local()) out.push(bell);", UI)


if __name__ == "__main__":
    unittest.main()
