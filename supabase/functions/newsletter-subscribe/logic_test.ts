// 접수 창구 핵심 규칙 시험 — `deno test` 와 `node --test`(타입 제거) 양쪽에서 돈다.
import test from "node:test";
import assert from "node:assert/strict";
import {
  type Challenge,
  CODE_TTL_MS,
  codeMail,
  confirmLink,
  COOLDOWN_MS,
  type Deps,
  handleConfirm,
  handleRequest,
  hmacHex,
  type Lookup,
  MAX_ATTEMPTS,
  PER_EMAIL_HOUR,
  sanitizePath,
} from "./logic.ts";

function makeWorld(opts: { lookup?: Lookup; human?: boolean; listEn?: boolean; cap?: number; upsertOk?: boolean } = {}) {
  const rows: Challenge[] = [];
  const sent: { lang: string; code: string; path: string }[] = [];
  const upserts: { lang: string; path: string }[] = [];
  let t = Date.parse("2026-12-08T00:00:00Z");
  const deps: Deps = {
    now: () => t,
    pepper: "pepper",
    dailyCap: opts.cap ?? 150,
    hasList: (lang) => lang === "ko" || opts.listEn !== false,
    verifyHuman: async () => opts.human !== false,
    lookupContact: async () => opts.lookup ?? "none",
    sendCode: async (_e, lang, code, path) => {
      sent.push({ lang, code, path });
      return true;
    },
    upsertContact: async (_e, lang, path) => {
      upserts.push({ lang, path });
      return opts.upsertOk !== false;
    },
    store: {
      async countSince(col, value, since) {
        return rows.filter((r) => (col === "all" || r[col] === value) && Date.parse(r.created_at) >= Date.parse(since)).length;
      },
      async latestCreatedAt(h) {
        const m = rows.filter((r) => r.email_hash === h).map((r) => r.created_at).sort();
        return m.length ? m[m.length - 1] : null;
      },
      async insert(row) {
        rows.push({ ...row, attempts: 0, consumed_at: null });
        return true;
      },
      async remove(id) {
        const i = rows.findIndex((r) => r.id === id);
        if (i >= 0) rows.splice(i, 1);
      },
      async latestPending(h) {
        const m = rows.filter((r) => r.email_hash === h && !r.consumed_at);
        return m.length ? m[m.length - 1] : null;
      },
      async bumpAttempt(id, max) {
        const r = rows.find((x) => x.id === id);
        if (!r || r.consumed_at || r.attempts >= max) return null;
        r.attempts += 1;
        return r.attempts;
      },
      async consume(id) {
        const r = rows.find((x) => x.id === id);
        if (!r || r.consumed_at) return false;
        r.consumed_at = new Date(t).toISOString();
        return true;
      },
    },
  };
  return { deps, rows, sent, upserts, advance: (ms: number) => (t += ms) };
}

const req = (over: Record<string, unknown> = {}) => ({
  email: "A@Example.com",
  lang: "ko",
  path: "/glossary/x/",
  hp: "",
  token: "",
  ip: "1.2.3.4",
  ...over,
});

test("요청 → 코드 메일 → 확정이면 SIGNUP_PATH·언어로 등록한다", async () => {
  const w = makeWorld();
  const r = await handleRequest(w.deps, req());
  assert.equal(r.status, 200);
  assert.equal(w.sent.length, 1);
  assert.match(w.sent[0].code, /^\d{6}$/);
  assert.equal(w.rows[0].code_hash.includes(w.sent[0].code), false); // 코드는 해시로만
  assert.equal(JSON.stringify(r.body).includes("example.com"), false); // 응답에 이메일 없음
  const c = await handleConfirm(w.deps, { email: "a@example.com", code: w.sent[0].code });
  assert.deepEqual(c.body, { ok: true, status: "subscribed" });
  assert.deepEqual(w.upserts, [{ lang: "ko", path: "/glossary/x/" }]);
});

test("코드는 하루 동안 유효하다 — 23시간 뒤에도 확정된다", async () => {
  const w = makeWorld();
  await handleRequest(w.deps, req());
  w.advance(23 * 3600 * 1000);
  const c = await handleConfirm(w.deps, { email: "a@example.com", code: w.sent[0].code });
  assert.deepEqual(c.body, { ok: true, status: "subscribed" });
  assert.equal(CODE_TTL_MS, 24 * 3600 * 1000);
});

test("메일 버튼 주소 — 신청 페이지 + # 뒤 코드만, 이메일 없음", async () => {
  const w = makeWorld();
  await handleRequest(w.deps, req({ path: "/en/clauses/eu-gmp/annex1/" }));
  const code = w.sent[0].code;
  assert.equal(w.sent[0].path, "/en/clauses/eu-gmp/annex1/");
  const link = confirmLink("https://grm-solutions.com/", w.sent[0].path, code);
  assert.equal(link, `https://grm-solutions.com/en/clauses/eu-gmp/annex1/#grm-code=${code}`);
  assert.equal(link.includes("example"), false);
  assert.equal(link.includes("?"), false); // 서버로 가는 질의 문자열 없음
  // 이상한 사이트 값·코드는 받지 않는다.
  assert.equal(confirmLink("javascript:alert(1)", "/", "123456"), "https://grm-solutions.com/#grm-code=123456");
  assert.equal(confirmLink("https://grm-solutions.com", "/", "12ab"), "https://grm-solutions.com/#grm-code=");
  for (const lang of ["ko", "en"] as const) {
    const m = codeMail(lang, code, link);
    assert.ok(m.html.includes(`href="${link}"`), lang);
    assert.ok(m.text.includes(link), lang);
    assert.ok(m.html.includes(code) && m.subject.includes(code), lang);
    assert.ok(/24/.test(m.text), lang);
    assert.equal(/15분|15 minutes/.test(m.text + m.html), false, lang);
  }
});

test("링크를 연 것만으로는 확정되지 않는다 — 확정은 이메일+코드 확인 요청뿐", async () => {
  const w = makeWorld();
  await handleRequest(w.deps, req());
  // 이메일 없이 코드만으로는 확인되지 않는다(링크에 이메일이 없으므로 스캐너가 확정할 길이 없다).
  const c = await handleConfirm(w.deps, { email: "", code: w.sent[0].code });
  assert.equal(c.body.error, "bad_email");
  assert.equal(w.upserts.length, 0);
});

test("코드 만료", async () => {
  const w = makeWorld();
  await handleRequest(w.deps, req());
  w.advance(24 * 3600 * 1000 + 60 * 1000);
  const c = await handleConfirm(w.deps, { email: "a@example.com", code: w.sent[0].code });
  assert.equal(c.body.error, "expired");
  assert.equal(w.upserts.length, 0);
});

test("틀린 코드는 5회까지, 그 뒤에는 맞는 코드도 거절", async () => {
  const w = makeWorld();
  await handleRequest(w.deps, req());
  const good = w.sent[0].code;
  const wrong = good === "000000" ? "111111" : "000000";
  for (let i = 0; i < MAX_ATTEMPTS; i++) {
    const c = await handleConfirm(w.deps, { email: "a@example.com", code: wrong });
    assert.equal(c.body.error, "invalid_code");
  }
  const locked = await handleConfirm(w.deps, { email: "a@example.com", code: good });
  assert.equal(locked.body.error, "too_many_attempts");
  assert.equal(w.upserts.length, 0);
});

test("쓴 코드는 다시 쓸 수 없다", async () => {
  const w = makeWorld();
  await handleRequest(w.deps, req());
  await handleConfirm(w.deps, { email: "a@example.com", code: w.sent[0].code });
  const again = await handleConfirm(w.deps, { email: "a@example.com", code: w.sent[0].code });
  assert.equal(again.body.error, "expired");
  assert.equal(w.upserts.length, 1);
});

test("Turnstile 키 없음 경로 — verifyHuman 이 건너뛰면(true) 나머지 단계는 그대로 동작", async () => {
  const w = makeWorld({ human: true });
  const r = await handleRequest(w.deps, req({ token: "" }));
  assert.equal(r.status, 200);
  assert.equal(w.sent.length, 1);
});

test("Turnstile 실패는 거절하고 메일을 보내지 않는다", async () => {
  const w = makeWorld({ human: false });
  const r = await handleRequest(w.deps, req());
  assert.equal(r.body.error, "human_check_failed");
  assert.equal(w.sent.length, 0);
});

test("함정 칸이 차 있으면 성공처럼 답하고 아무것도 보내지 않는다", async () => {
  const w = makeWorld();
  const r = await handleRequest(w.deps, req({ hp: "bot" }));
  assert.equal(r.status, 200);
  assert.equal(w.sent.length, 0);
  assert.equal(w.rows.length, 0);
});

test("수신거부 연락처 — 코드를 보내지 않고, 확정 때도 되살리지 않는다", async () => {
  const w = makeWorld({ lookup: "blacklisted" });
  const r = await handleRequest(w.deps, req());
  assert.equal(r.status, 200);
  assert.equal(w.sent.length, 0);
  // 요청 뒤 수신거부가 된 경우(코드는 이미 발급) — 확정 단계도 막는다.
  const w2 = makeWorld();
  await handleRequest(w2.deps, req());
  const w2b = { ...w2.deps, lookupContact: async () => "blacklisted" as Lookup };
  const c = await handleConfirm(w2b, { email: "a@example.com", code: w2.sent[0].code });
  assert.deepEqual(c.body, { ok: true, status: "blocked_unsubscribed" });
  assert.equal(w2.upserts.length, 0);
});

test("같은 이메일 재요청 — 45초 쿨다운, 시간당 횟수 제한", async () => {
  const w = makeWorld();
  assert.equal((await handleRequest(w.deps, req())).status, 200);
  assert.equal((await handleRequest(w.deps, req())).body.error, "rate_limited");
  for (let i = 1; i < PER_EMAIL_HOUR; i++) {
    w.advance(COOLDOWN_MS + 1000);
    assert.equal((await handleRequest(w.deps, req())).status, 200);
  }
  w.advance(COOLDOWN_MS + 1000);
  assert.equal((await handleRequest(w.deps, req())).body.error, "rate_limited");
});

test("같은 접속지 제한과 하루 총량", async () => {
  const w = makeWorld({ cap: 3 });
  for (let i = 0; i < 3; i++) assert.equal((await handleRequest(w.deps, req({ email: `u${i}@example.com` }))).status, 200);
  assert.equal((await handleRequest(w.deps, req({ email: "u9@example.com" }))).body.error, "rate_limited");
});

test("영문 리스트가 없으면 영어 신청은 거절", async () => {
  const w = makeWorld({ listEn: false });
  const r = await handleRequest(w.deps, req({ lang: "en" }));
  assert.equal(r.body.error, "lang_unavailable");
  assert.equal(w.sent.length, 0);
});

test("Brevo 등록 실패면 코드를 소진하지 않아 다시 시도할 수 있다", async () => {
  const w = makeWorld({ upsertOk: false });
  await handleRequest(w.deps, req());
  const c = await handleConfirm(w.deps, { email: "a@example.com", code: w.sent[0].code });
  assert.equal(c.status, 502);
  assert.equal(w.rows[0].consumed_at, null);
});

test("경로 정리·해시", async () => {
  assert.equal(sanitizePath("/EN/findings/index.html"), "/en/findings/");
  assert.equal(sanitizePath("/a b"), "/");
  assert.equal(sanitizePath(""), "/");
  assert.equal((await hmacHex("k", "m")).length, 64);
});
