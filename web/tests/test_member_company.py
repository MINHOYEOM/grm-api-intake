"""[회원 마이페이지 2026-12-28] 회사 등록·제품·시그널 화면 가드.

막는 것: 스위치가 꺼졌는데 화면이나 표본이 공개되는 것, 표본이 실제 자료인 척 회원에게 나가는 것,
모르는 것을 '해당 아님'으로 보이는 것, 회사·원료 이름이 주소에 남는 것, 식약처 글이 HTML 로 들어가는 것.
"""
import contextlib
import io
import json
import pathlib
import re
import shutil
import subprocess
import sys
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

WEB_DIR = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(WEB_DIR))
sys.path.insert(0, str(WEB_DIR.parent))
import grm_i18n  # noqa: E402
import render  # noqa: E402

M = WEB_DIR / "member"
UI = (M / "member-company.js").read_text(encoding="utf-8")
DATA = (M / "member-company-data.js").read_text(encoding="utf-8")
SAMPLE = (M / "member-company-sample.js").read_text(encoding="utf-8")
LIVE_JS = (M / "member-company-source.js").read_text(encoding="utf-8")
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

    def test_reexamination_has_no_place(self):
        # 표본에서 모두 빈 칸이라 자리를 만들지 않는다.
        self.assertIsNone(re.search("reexam|재심사", UI + DATA + SAMPLE, re.I))

    def test_old_safari_can_read_the_scripts(self):
        # 정규식 뒤돌아보기는 사파리 16.4 전에서 문법 오류라 파일 전체가 멈춘다.
        for p in M.glob("*.js"):
            self.assertIsNone(re.search(r"\(\?<[=!]", p.read_text(encoding="utf-8")), p.name)

    def test_products_without_excipients_are_told_next_to_the_numbers(self):
        self.assertIn("첨가제 자료가 없는 제품", UI[UI.index("function gaps("):UI.index("function head(")])
        self.assertIn("gaps()];", UI)
        self.assertIn("gaps(g),", UI)

    def test_no_html_injection_or_logging(self):
        for word in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "console."):
            self.assertNotIn(word, UI, word)

    def test_screen_calls_data_only_through_one_file(self):
        for word in ("fetch(", "createClient", "XMLHttpRequest", "GRM_MEMBER_SOURCE", "GRM_MEMBER_SAMPLE"):
            self.assertNotIn(word, UI, word)

    def test_address_carries_only_the_screen_kind(self):
        self.assertEqual(re.findall(r"history\.\w+State\([^\n]*", UI), ['history.pushState({ mc: { id: id } }, "", "#" + v);'])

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
  for (const q of ['새봄', '(주) 새봄 제약', '주식회사 새봄제약', 'saebom pharm', '새봄약품공업', '안국약품(주)', 'Ahngook', '90002', '없는회사', '새'])
    out.find[q] = await names(q);
  const co = GRM_MEMBER_SAMPLE.db[0].info, s = await D.load(co);
  out.entps = co.entps.length;
  out.count = [s.products.length, s.total, s.products.filter(p => p.status === 'active').length, s.blank];
  out.kinds = [...new Set(s.products.map(p => p.entp_no))].sort();
  const g = id => s.signals.find(x => x.id === id);
  const need = id => Object.fromEntries(g(id).hits.map(h => [h.product.name, h.need || '']));
  out.need = need('carbomer');
  const st = id => Object.fromEntries(g(id).hits.map(h => [h.product.name, h.status]));
  out.before = st('carbomer');
  const seq = n => s.products.find(p => p.name === n).seq;
  await D.answer(s, 'carbomer', [seq('새봄나프록센현탁액')], 'grade', '980');
  await D.answer(s, 'carbomer', [seq('새봄디클로페낙겔')], 'grade', '940');
  await D.answer(s, 'carbomer', [seq('새봄케토프로펜겔')], 'maker', 'benzene');
  await D.answer(s, 'carbomer', [seq('새봄트로메타몰점안겔')], 'grade', '974P');
  await D.answer(s, 'carbomer', [seq('새봄트로메타몰점안겔')], 'maker', 'free');
  out.after = st('carbomer'); out.need2 = need('carbomer');
  await D.answer(s, 'carbomer', [seq('새봄나프록센현탁액')], 'grade', '');
  out.undone = st('carbomer')['새봄나프록센현탁액'];
  const ib = g('ibuprofen').hits.map(h => h.product.name);
  out.dex = ib.filter(n => n.includes('덱시'));
  const c0 = g('ibuprofen').count.ref;
  await D.report(s, 'ibuprofen', g('ibuprofen').hits[0].seq, 'wrong'); out.reported = c0 - g('ibuprofen').count.ref;
  out.refs = ['glycerin', 'ibuprofen', 'carbomer-kr'].map(id => [...new Set(g(id).hits.map(h => h.status))]);
  out.own = g('recall-own').own; out.due = g('carbomer').due;
  out.ended = s.signals.flatMap(x => x.hits).filter(h => P.ended(h.product)).length;
  const cb = GRM_MEMBER_SAMPLE.signals.find(x => x.id === 'carbomer');
  const one = (names, ans) => { const h = P.judge(cb, P.product({item_seq: '1', item_name: 'x', cancel_name: '정상', ingr_raw: names}), ans); return h && [h.status, h.need || '']; };
  out.names = Object.fromEntries(['카보머934', '카보머941', '카보머1342', '카르보머934P', '카르복시비닐폴리머940', '카보머호모폴리머', '카보머호머폴리머', '카르보머스', '카보머 인터폴리머', '카보머971G', '카보머980', '카보머(940)', '카보머나트륨혼합물', '정제수'].map(n => [n, one(n)]));
  out.hist = P.parseHistory('제조원/수입원 변경, 2020-01-02/성상변경, 2019-03-04');
  out.blankOn = ['carbomer', 'glycerin', 'ibuprofen'].map(id => g(id).blank.length);
  out.soft = one('카보머', {grade: '974P', maker: 'benzene'});
  out.two = [one('카보머974P|카보머940'), one('카보머940|카보머974P'), one('카보머974P|카보머940', {grade: '974P', maker: 'benzene'})];
  const day = P.deadline;
  out.cases = CASES.map(c => { const r = day(c.signal, c.answers, c.today); delete r.stages; delete r.all; return [c.name, r, c.expect]; });
  out.unknown = day(CASES[0].signal, {track: 'renamed'}, '2026-01-01').state;
  const nd = () => s.signals.find(x => x.id === 'sample-notice'), two = () => s.signals.find(x => x.id === 'sample-notice-2');
  const see = g => [g.hits.map(h => h.status + '/' + (h.deadline ? h.deadline.state : '-')), g.due, g.choose];
  out.term = [see(nd()), see(two())];
  await D.answer(s, 'sample-notice', [nd().hits[0].seq], 'track', 'bioequivalence');
  await D.answer(s, 'sample-notice', [nd().hits[1].seq], 'track', 'in_vitro');
  await D.answer(s, 'sample-notice-2', [two().hits[0].seq], 'target', 'yes');
  out.term.push(see(nd()), see(two()));
  await D.answer(s, 'sample-notice', [nd().hits[1].seq], 'submitted_in_vitro', 'yes');
  await D.answer(s, 'sample-notice-2', [two().hits[0].seq], 'target', 'no');
  out.term.push(see(nd()), see(two()));
  const ck = {id: 'n', match: {check_seqs: ['1']}, asks: [{id: 'target', label: '대상', need: '제품명과 업체명 일치, 확인 필요', options: [{v: 'yes', ko: '대상', hit: true}, {v: 'no', ko: '대상 아님', hit: false}]}]};
  const p1 = P.product({item_seq: '1', item_name: 'x', cancel_name: '정상', ingr_raw: '정제수'}), jj = (x, a) => { const h = P.judge(x, p1, a); return [h.status, h.need || '', h.field]; };
  out.check = [jj(ck), jj(ck, {target: 'yes'}), jj(ck, {target: 'no'}), jj({match: {excipients: ['정제수']}})];
  const sc = await D.load(GRM_MEMBER_SAMPLE.db[4].info), sg = id => sc.signals.find(x => x.id === id);
  out.notice = [sg('mfds-notice:ntc0004:16397').hits.map(h => h.seq).sort(), sg('mfds-notice:ntc0004:16255').hits.length, sg('mfds-notice:ntc0004:16255').ended.map(h => h.seq)];
  // 저장이 실패하면 숫자도 판정도 그대로다
  const all = () => JSON.stringify([s.answers, s.reports, s.notes, s.signals.map(g => [g.count, g.choose, g.late, g.due, g.due_items, g.hits.map(h => [h.status, h.deadline])])]);
  const was = all(), src = GRM_MEMBER_SOURCE, real3 = [src.saveAnswers, src.saveReport, src.saveNote], no = async () => { throw new Error('x'); };
  src.saveAnswers = src.saveReport = src.saveNote = no; out.unsaved = [];
  for (const f of [() => D.answer(s, 'sample-notice', [nd().hits[0].seq], 'submitted_application', 'yes'), () => D.report(s, 'carbomer', seq('새봄디클로페낙겔'), 'wrong'), () => D.note(s, 'carbomer', {status: 'done'})])
    out.unsaved.push(await f().then(() => 'ok', () => 'rejected'), all() === was);
  [src.saveAnswers, src.saveReport, src.saveNote] = real3;
  out.fictional = s.signals.filter(x => /^mfds-notice/.test(x.id)).length;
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
const calls = [], seen = [], S = {items: [], ans: [], notes: [], mail: false}; let fail = '', at = 0;
const row = i => ({item_seq: String(200000000 + i), item_name: '가상정' + i, entp_name: '가상제약', entp_no: '1', cancel_name: '정상', main_ingr_raw: '[M1]가상성분', ingr_raw: '[M2]가상첨가제'});
const rows = Array.from({length: 1203}, (_, i) => row(i));
const FN = {
  mfds_permit_firm_search: a => ({items: [
    {entp_key: '가상제약', entp_name: '가상제약(주)', entp_eng_name: 'Gasang', total: 1203, active: 1203, sample_items: ['가상정0'], numbers: [{entp_no: '1', entp_name: '가상제약(주)'}, {entp_no: '2', entp_name: '가상제약'}]},
    {entp_key: '둘째', entp_name: '둘째', total: 1, active: 1, numbers: [{entp_no: '9', entp_name: '둘째'}]},
    {entp_key: '번호없음', entp_name: '번호없음', total: 1, active: 1, numbers: [{entp_no: null, entp_name: '번호없음'}]}]}),
  mfds_permit_items_for_firm: a => ({total: rows.length, items: rows.slice(a.p_offset, a.p_offset + a.p_limit), synced: {at: '2026-12-28T09:40:00Z'}}),
  mfds_permit_item_detail: a => ({...row(0), item_seq: a.p_item_seq, doc_links: {ee: 'https://nedrug.mfds.go.kr/x/EE'}}),
  member_signal_list: a => (seen.push(a.p_entp_key || null), {sources: [{name: 'p', ok_at: new Date().toISOString()}, {name: 'n', ok_at: null}], items: [{id: 'n:1', title: 't', match: {seqs: ['200000001']}}]}),
  member_item_list: () => S.items,
  member_item_add: a => { a.p_items.forEach(x => { S.items = S.items.filter(y => y.key !== x.key).concat({...x, mark: null, created_at: new Date(1e12 + 1000 * at++).toISOString()}); }); return 1; },
  member_item_remove: a => { S.items = S.items.filter(y => !a.p_keys.includes(y.key)); return 1; },
  member_answer_set: a => { a.p_items.forEach(i => { S.ans = S.ans.filter(y => !(y.signal === a.p_signal && y.item === i && y.question === a.p_question)).concat({signal: a.p_signal, item: i, question: a.p_question, answer: a.p_answer}); }); return 1; },
  member_answer_remove: a => { S.ans = S.ans.filter(y => !(y.signal === a.p_signal && a.p_items.includes(y.item) && y.question === a.p_question)); return 1; },
  member_answer_list: () => S.ans,
  member_note_set: a => { S.notes = [{signal: a.p_signal, status: a.p_status, memo: a.p_memo, updated_at: 'x'}]; return null; },
  member_note_list: () => S.notes,
  member_alert_status: () => ({enabled: S.mail, lang: 'ko', last_ok: null, lost_since: null, lost_count: 0, reason: null, lost: []}),
  member_alert_set: a => { S.mail = a.p_enabled; S.lang = a.p_lang; return {enabled: stuck ? !S.mail : S.mail, reason: null}; },
  member_data_clear: () => { S.mail = false; S.items = []; S.ans = []; S.notes = []; return 3; }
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
  const f = await D.searchCompanies('가상'); out.found = f.map(c => [c.id, c.name_en, c.entps.length]);
  await D.load(f[0]); await D.register('둘째'); await D.load(f[0]); await D.register('가상제약');
  out.items = S.items.map(x => [x.kind, x.key, x.label]);
  const c = (await D.registration()).company; out.company = [c.id, c.name, c.entps.map(e => e.no)];
  const s = await D.load(c); out.seen = seen.slice(); out.load = [s.products.length, s.total, s.stale, s.as_of, s.signals.map(x => x.hits.length)];
  await D.answer(s, 'n:1', ['200000001'], 'submitted_plan', 'yes'); await D.report(s, 'n:1', '200000001', 'wrong');
  await D.note(s, 'n:1', {status: 'doing', memo: 'm'});
  D.clear(); let t = await D.load(c); out.saved = JSON.parse(JSON.stringify([t.answers, t.reports, t.notes]));
  const n = calls.filter(x => x[0] === 'member_answer_list').length; D.clear(); await D.load(c); out.lists = calls.filter(x => x[0] === 'member_answer_list').length - n;
  await D.answer(t, 'n:1', ['200000001'], 'submitted_plan', ''); await D.report(t, 'n:1', '200000001', ''); out.undone = S.ans.length;
  const k = calls.length; await GRM_MEMBER_SOURCE.saveAnswers('n:1', Array.from({length: 4500}, (_, i) => String(200000000 + i)), 'track', 'data'); out.chunks = calls.length - k;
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
        known = {"member_item_add", "member_item_remove", "member_item_list", "member_note_set", "member_note_list", "member_answer_set",
                 "member_answer_remove", "member_answer_list", "member_data_clear", "member_signal_list", "member_alert_status", "member_alert_set",
                 "mfds_permit_firm_search", "mfds_permit_items_for_firm", "mfds_permit_item_detail"}
        self.assertEqual(set(self.o["fns"]), known)
        self.assertTrue(self.o["post"])            # rpc 에 셋째 인자({get: true})를 주지 않는다
        code = re.sub(r"/\*.*?\*/|//[^\n]*", "", LIVE_JS, flags=re.S)
        for word in (".from(", "fetch(", "/rest/", "console.", "location", "localStorage"):
            self.assertNotIn(word, code)
        sql = "".join(p.read_text(encoding="utf-8") for n in ("221", "222") for p in (WEB_DIR / "migrations").glob(n + "_*.sql"))
        for fn in known - {"member_signal_list", "member_alert_status", "member_alert_set"}:   # 224 와 알림 함수는 아직 main 에 없다
            self.assertIn(f"function public.{fn}(", sql)
        self.assertIn('call("member_alert_set", { p_enabled: on, p_lang: lang })', code)
        for arg in set(re.findall(r"\bp_[a-z_]+(?=:)", code)) - {"p_enabled", "p_lang"}:
            self.assertRegex(sql, rf"\b{arg}\b")

    def test_session_is_told_after_the_auth_callback(self):
        self.assertEqual((self.o["sync"], self.o["who"]), (0, ["u1", None]))

    def test_alert_mail_is_on_only_when_it_can_arrive(self):
        # 수신 거부했거나 확인하지 못하면 켜지 않는다. 끌 때는 묻지 않는다. 서버 답이 고른 것과 다르면 저장된 것으로 치지 않는다.
        self.assertEqual(self.o["mail"], [False, "blocked", False, "failed", False, True, True, "en", False, False, 0, "failed"])
        self.assertEqual(self.o["asked"], ['["newsletter-optin",{"action":"status"}]'])

    def test_registration(self):
        self.assertIsNone(self.o["before"])
        self.assertEqual(self.o["found"], [["가상제약", "Gasang", 2], ["둘째", "", 1]])
        self.assertEqual(self.o["items"], [["company", "가상제약|1", "가상제약(주)"], ["company", "가상제약|2", "가상제약(주)"]])
        self.assertEqual(self.o["company"], ["가상제약", "가상제약(주)", ["1", "2"]])
        self.assertEqual(self.o["after"], [{"items": [], "ans": [], "notes": []}, None])

    def test_candidate_is_previewed_and_the_registered_one_is_not_named(self):
        # 등록 전, 다른 회사를 등록한 채 새 후보를 고를 때, 등록한 뒤
        self.assertEqual(self.o["seen"], ["가상제약", "가상제약", None])

    def test_all_pages_and_saved_answers(self):
        self.assertEqual(self.o["load"], [1203, 1203, False, "2026-12-28T09:40:00Z", [1]])
        ans, rep, notes = self.o["saved"]
        self.assertEqual((ans, rep), ({"n:1|200000001": {"submitted_plan": "yes"}}, {"n:1|200000001": "wrong"}))
        self.assertEqual((notes["n:1"]["status"], notes["n:1"]["memo"]), ("doing", "m"))
        self.assertEqual((self.o["undone"], self.o["chunks"], self.o["lists"]), (0, 3, 1))
        self.assertEqual(self.o["detail"], {"ee": "https://nedrug.mfds.go.kr/x/EE"})

    def test_errors_carry_no_member_values(self):
        self.assertEqual(self.o["error"], "member: mfds_permit_items_for_firm")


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
        self.assertEqual(f["새봄"], ["s1", "s2", "s3"])
        for q in ("(주) 새봄 제약", "주식회사 새봄제약", "saebom pharm", "새봄약품공업", "90002"):
            self.assertEqual(f[q], ["s1"], q)
        self.assertEqual(f["안국약품(주)"], ["a1"])
        self.assertEqual(f["Ahngook"], ["a1"])
        self.assertEqual(f["없는회사"] + f["새"], [])

    def test_two_permit_numbers_become_one_company(self):
        self.assertEqual(self.o["entps"], 2)
        self.assertEqual(self.o["kinds"], ["90001", "90002"])
        self.assertEqual(self.o["count"][0], self.o["count"][1])

    def test_unknown_stays_to_confirm(self):
        b, a = self.o["before"], self.o["after"]
        self.assertEqual(b["새봄나프록센현탁액"], "ask")          # 등급 모름
        self.assertEqual(set(b.values()), {"ask"})                # 허가 표기만으로는 아무것도 확정하지 않는다
        self.assertEqual(self.o["need"]["새봄나프록센현탁액"], "사용 등급 확인 필요")
        self.assertEqual(self.o["need"]["새봄케토프로펜겔"], "USP 수재 삭제 대상 등급 사용, 제조원 확인 필요")
        self.assertEqual(self.o["need2"]["새봄디클로페낙겔"], "USP 수재 삭제 대상 등급 사용, 제조원 확인 필요")
        self.assertEqual(a["새봄트로메타몰점안겔"], "no")
        self.assertEqual((a["새봄나프록센현탁액"], a["새봄디클로페낙겔"], a["새봄케토프로펜겔"]), ("ask", "ask", "yes"))
        # 대상 목록에 없는 등급을 골라도 그것만으로 해당 아님이 되지 않는다
        self.assertEqual(self.o["need2"]["새봄나프록센현탁액"], "제조원 확인 필요")
        self.assertEqual(self.o["soft"], ["ask", ""])
        self.assertEqual(self.o["undone"], "ask")
        self.assertEqual(self.o["count"][3], 1)                   # 첨가제 칸이 빈 제품은 따로 센다

    def test_matching_is_by_whole_name_and_active_products(self):
        self.assertEqual(self.o["dex"], [])
        self.assertEqual(self.o["ended"], 0)
        self.assertEqual(self.o["reported"], 1)
        self.assertTrue(self.o["own"])
        self.assertEqual(self.o["due"], "2026-08-01")

    def test_other_companies_cases_get_no_verdict(self):
        self.assertEqual(self.o["refs"], [["ref"]] * 3)

    def test_carbomer_names_on_real_permits(self):
        maker, grade = ["ask", "USP 수재 삭제 대상 등급 사용, 제조원 확인 필요"], ["ask", "사용 등급 확인 필요"]
        n = self.o["names"]
        for name in ("카보머934", "카보머941", "카보머1342", "카르보머934P", "카르복시비닐폴리머940", "카보머(940)"):
            self.assertEqual(n[name], maker, name)
        for name in ("카보머호모폴리머", "카보머호머폴리머", "카르보머스", "카보머 인터폴리머", "카보머971G", "카보머980"):
            self.assertEqual(n[name], grade, name)
        self.assertIsNone(n["카보머나트륨혼합물"])
        self.assertIsNone(n["정제수"])
        # 둘이 함께 있으면 순서와 무관하게 대상 등급이 이긴다
        self.assertEqual(self.o["two"], [maker, maker, ["yes", ""]])

    def test_name_match_waits_for_the_member(self):
        self.assertEqual(self.o["check"], [["ask", "제품명과 업체명 일치, 확인 필요", "name"], ["yes", "", "name"], ["no", "", "name"],
                                           ["ask", "", "excipient"]])   # 물을 것이 없는 이름 일치도 해당이 되지 않는다

    def test_history_splits_after_dates_only(self):
        self.assertEqual(self.o["hist"], [{"what": "제조원/수입원 변경", "date": "2020-01-02"}, {"what": "성상변경", "date": "2019-03-04"}])

    def test_blank_excipients_reach_excipient_signals_only(self):
        self.assertEqual(self.o["blankOn"], [1, 1, 0])

    def test_deadline_rule_is_the_mail_rule(self):
        # 같은 파일을 파이썬 시험(mfds_reeval.item_deadline_state)도 읽는다 — 화면과 메일이 다른 날을 말하지 않게.
        self.assertGreaterEqual(len(self.o["cases"]), 36)
        self.assertEqual({c[1]["state"] for c in self.o["cases"]}, {"confirm_target", "not_target", "choose_track", "open", "waiting_notice", "overdue", "submitted"})
        for name, got, want in self.o["cases"]:
            self.assertEqual(got, want, name)
        self.assertEqual(self.o["unknown"], "choose_track")       # 모르는 갈래를 '지남'으로 말하지 않는다

    def test_no_single_date_until_the_member_chooses(self):
        t, d = self.o["term"], lambda n: (datetime.now(timezone(timedelta(hours=9))) + timedelta(days=n)).date().isoformat()
        self.assertEqual(t[0], [["yes/choose_track"] * 3, "", 3])
        self.assertEqual(t[1], [["ask/confirm_target"], d(16), 0])   # 갈래마다 첫 기한이 같으면 답하기 전에도 보인다
        self.assertEqual(sorted(t[2][0]), ["yes/choose_track", "yes/open", "yes/overdue"])
        self.assertEqual(t[2][1:], [d(3), 1])
        self.assertEqual(t[3], [["yes/choose_track"], d(16), 1])
        self.assertEqual((sorted(t[4][0])[-1], t[4][1]), ("yes/submitted", d(3)))
        self.assertEqual(t[5], [["no/-"], "", 0])

    def test_a_failed_save_changes_nothing(self):
        self.assertEqual(self.o["unsaved"], ["rejected", True] * 3)

    def test_the_screen_saves_through_one_place(self):
        # 저장 결과를 보이지 않는 길이 생기지 않게 — 답은 save() 를 거치는 칸의 run 에서만 보낸다.
        self.assertEqual(len(re.findall(r"D\.answer\(", UI)), len(re.findall(r"run: function \(\w\) \{ return D\.answer\(|put1 = function \(q, v\) \{ return D\.answer\(", UI)))
        self.assertIn("저장하지 못함, 저장된 상태: ", UI)
        self.assertIn("다시 저장", UI)

    def test_a_source_without_a_check_time_is_not_an_outage(self):
        self.assertEqual(self.o["fixed"], [False, "2999"])
        self.assertTrue(self.o["untimed"])

    def test_notice_targets(self):
        # 공고 목록에 있어도 취하된 제품(200100903)은 제출 대상으로 세지 않는다
        self.assertEqual(self.o["notice"], [["199200930", "200711399"], 0, ["200100903"]])
        # 가상 제품을 실제 공고의 대상으로 보이지 않는다
        self.assertEqual(self.o["fictional"], 0)

    def test_real_permit_rows_parse(self):
        syrup, oint, mgo, cap = self.o["real"][:4]
        self.assertEqual((syrup["act"], len(syrup["mat"]), len(syrup["ex"]), syrup["hist"]), (4, 4, 15, 5))
        self.assertEqual(syrup["permit"], "1970-01-28")
        self.assertEqual(syrup["mat"][0], {"name": "염산노스카핀", "amount": "150밀리그램", "per": "100밀리리터", "spec": "KP"})
        self.assertEqual(oint["mat"][0]["spec"], "영국약전80")
        # 같은 이름은 코드가 달라도(M223556·M244534) 한 번만
        self.assertEqual(cap["act"], 1)
        self.assertEqual(len(cap["ex"]), len(set(cap["ex"])))
        self.assertEqual(cap["codes"][cap["ex"].index("스테아르산마그네슘")], 2)
        self.assertEqual(mgo["st"], "active")
        self.assertEqual([p["exp"] for p in self.o["real"][:4]], [True, False, False, True])
        self.assertEqual((syrup["form"], syrup["kind"], oint["kind"]), ("완제의약품", "허가", "신고"))
        self.assertEqual((mgo["chart"], mgo["contract"], oint["contract"]), ("백색의 원형정제", "", "시믹씨엠오코리아주식회사"))
        self.assertEqual(syrup["docs"], ["ee"])                    # 식약처 주소가 아닌 것은 버린다

    def test_gaps_are_visible(self):
        self.assertEqual(self.o["partial"], [2, 342])
        self.assertEqual(self.o["empty"], [0, 0])
        self.assertEqual(self.o["status"], ["active", "expired", "withdrawn", "withdrawn", "unknown", "unknown"])
        self.assertEqual(self.o["stale"], [True, [True, False]])
        self.assertTrue(self.o["nosource"])
        self.assertEqual((self.o["fail"], self.o["retry"]), ("rejected", "ok"))


if __name__ == "__main__":
    unittest.main()
