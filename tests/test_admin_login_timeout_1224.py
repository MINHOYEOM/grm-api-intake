"""관리자 로그인이 '로그인 중'에서 끝나지 않던 것 — 답이 없으면 안내로 바뀌고, 정상일 때는 그대로 들어간다."""
import json
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
JS = ROOT / "web/assets/admin.js"
NODE = shutil.which("node")

HARNESS = r"""
const fs = require("fs"), vm = require("vm"), mode = process.argv[2];
const els = {}, seen = [];
function el(id) {
  if (els[id]) return els[id];
  const raw = { id, hidden: false, style: {}, dataset: {}, listeners: {}, elements: { email: { value: "a@b.c" }, password: { value: "x" } },
    classList: { add() {}, remove() {}, toggle(k, on) { if (k === "admin-hidden") raw.hidden = on; }, contains() { return false; } },
    addEventListener(k, f) { this.listeners[k] = f; }, querySelectorAll() { return []; }, querySelector() { return null; },
    getAttribute(k) { return k === "data-supabase-url" ? "https://x.supabase.co" : k === "data-supabase-anon-key" ? "k" : ""; },
    setAttribute() {}, removeAttribute() {}, appendChild() {}, closest() { return null; }, remove() {}, focus() {} };
  let text = "";
  Object.defineProperty(raw, "textContent", { get: () => text, set: v => { text = String(v); if (id === "grm-admin-login-status") seen.push(text); } });
  if (id === "grm-admin-dashboard") raw.hidden = true;
  return (els[id] = raw);
}
const never = new Promise(() => {}), session = { access_token: "t", user: { email: "a@b.c" } };
const auth = {
  getSession: () => mode === "stuck-start" ? never : Promise.resolve({ data: { session: mode === "saved" ? session : null } }),
  signInWithPassword: () => mode === "stuck-submit" ? never : Promise.resolve({ error: { message: "틀린 비밀번호" } }),
  onAuthStateChange() {}
};
const doc = { getElementById: el, querySelector: () => null, querySelectorAll: () => [], createElement: () => el("new" + Math.random()),
  addEventListener() {}, body: el("body"), documentElement: el("html"), readyState: "complete", visibilityState: "visible" };
const ok = { ok: true, status: 200, headers: { get: () => "" }, text: async () => "{}", json: async () => ({}) };
const win = { supabase: { createClient: () => ({ auth, from: () => never, rpc: () => never }) }, addEventListener() {}, location: { hash: "", search: "", href: "", pathname: "/admin/" },
  localStorage: { getItem: () => null, setItem() {} }, matchMedia: () => ({ matches: false, addEventListener() {} }) };
const box = Object.assign({ window: win, document: doc, console, URL, URLSearchParams, Intl, history: { replaceState() {} }, navigator: {},
  fetch: async () => ok, setInterval() {}, clearTimeout, setTimeout: (f, ms) => setTimeout(f, ms >= 5000 ? 60 : 0) }, win);
box.window = box;
process.on("unhandledRejection", () => {});
vm.runInNewContext(fs.readFileSync(process.argv[3], "utf8"), box);
setTimeout(() => {
  if (mode.includes("submit") || mode === "wrong") {
    const form = el("grm-admin-login-form");
    form.listeners.submit({ preventDefault() {}, currentTarget: form });
  }
  setTimeout(() => { console.log(JSON.stringify({ status: el("grm-admin-login-status").textContent, seen,
    login: !el("grm-admin-login").hidden, dashboard: !el("grm-admin-dashboard").hidden })); process.exit(0); }, 200);
}, 30);
"""


@unittest.skipIf(NODE is None, "node 없음")
class AdminLoginTimeoutTest(unittest.TestCase):
    def _run(self, mode: str) -> dict:
        r = subprocess.run([NODE, "-", mode, str(JS)], input=HARNESS, capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr[-800:])
        return json.loads(r.stdout.strip().splitlines()[-1])

    def test_no_answer_while_logging_in_ends_with_guidance(self) -> None:
        got = self._run("stuck-submit")
        self.assertIn("로그인 중", got["seen"])
        self.assertIn("새로고침", got["status"])
        self.assertTrue(got["login"])

    def test_no_answer_when_the_page_opens_ends_with_guidance(self) -> None:
        got = self._run("stuck-start")
        self.assertIn("새로고침", got["status"])
        self.assertTrue(got["login"])

    def test_saved_login_goes_straight_in_and_stays(self) -> None:
        """시험용 화면에서는 자료 칸이 오류를 낸다 — 그래도 관리 화면에 남아야 한다."""
        got = self._run("saved")
        self.assertEqual((got["login"], got["dashboard"], got["status"]), (False, True, ""))

    def test_a_real_error_is_shown_as_it_is(self) -> None:
        self.assertEqual(self._run("wrong")["status"], "틀린 비밀번호")


class BrevoOutageTest(unittest.TestCase):
    def test_every_brevo_call_has_a_time_limit_and_a_failure_is_not_zero(self) -> None:
        fn = (ROOT / "supabase/functions/admin-brevo/index.ts").read_text(encoding="utf-8")
        self.assertEqual(fn.count("fetch(`https://api.brevo.com"), 1)
        self.assertIn("AbortSignal.timeout(", fn)
        js = JS.read_text(encoding="utf-8")
        fail = js[js.index("function loadSubscribers"):][:900].split(".catch(")[1]
        self.assertIn('txt("grm-kpi-subscribers", "-")', fail)
        self.assertIn("불러오지 못함", fail)


if __name__ == "__main__":
    unittest.main()
