// 접수 창구 핵심 규칙 시험 — `deno test` 와 `node --test`(타입 제거) 양쪽에서 돈다.
import test from "node:test";
import assert from "node:assert/strict";
import {
  BOUNCE_WINDOW_MS,
  type Challenge,
  CODE_TTL_MS,
  COOLDOWN_MS,
  type Deps,
  handleConfirm,
  handleConfirmLink,
  handleRequest,
  hmacHex,
  type Lookup,
  mailParts,
  MAX_ATTEMPTS,
  openEmail,
  PER_EMAIL_HOUR,
  route,
  sanitizePath,
  sanitizeSlot,
  sealEmail,
  clauseWatchKey,
} from "./logic.ts";

function makeWorld(
  opts: { lookup?: Lookup; human?: boolean; listEn?: boolean; cap?: number; upsertOk?: boolean; legacy?: boolean; bounced?: boolean } = {},
) {
  const rows: Challenge[] = [];
  const sent: { lang: string; code: string; link: string; token: string }[] = [];
  const upserts: { lang: string; path: string }[] = [];
  const watches: string[] = [];
  const bounceAsks: { email: string; since: string }[] = [];
  let t = Date.parse("2026-12-08T00:00:00Z");
  const deps: Deps = {
    now: () => t,
    pepper: "pepper",
    dailyCap: opts.cap ?? 150,
    hasList: (lang) => lang === "ko" || opts.listEn !== false,
    verifyHuman: async () => opts.human !== false,
    lookupContact: async () => opts.lookup ?? "none",
    mailBounced: async (email, since) => {
      bounceAsks.push({ email, since });
      return opts.bounced === true;
    },
    confirmUrl: (lang, token) => `https://site.test/subscribe/confirm/?t=${token}${lang === "en" ? "&l=en" : ""}`,
    sendCode: async (_e, lang, code, link) => {
      const m = /[?&]t=([A-Za-z0-9_-]+)/.exec(link);
      sent.push({ lang, code, link, token: m ? m[1] : "" });
      return true;
    },
    upsertContact: async (_e, lang, path, _now, watch) => {
      upserts.push({ lang, path });
      watches.push(watch);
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
        if (opts.legacy) {
          // 190 적용 전 — 새 열 없이 저장된다
          const { link_hash: _l, email_enc: _e, slot: _s, ...old } = row;
          rows.push({ ...old, attempts: 0, consumed_at: null });
          return "legacy";
        }
        rows.push({ ...row, attempts: 0, consumed_at: null, confirm_via: null });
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
      async pendingById(id) {
        return rows.find((r) => r.id === id && !r.consumed_at) ?? null;
      },
      async pendingByLinkHash(h) {
        return rows.find((r) => r.link_hash === h && !r.consumed_at) ?? null;
      },
      async linkUsed(h) {
        return rows.some((r) => r.link_hash === h && !!r.consumed_at);
      },
      async bumpAttempt(id, max) {
        const r = rows.find((x) => x.id === id);
        if (!r || r.consumed_at || r.attempts >= max) return null;
        r.attempts += 1;
        return r.attempts;
      },
      async consume(id, via) {
        const r = rows.find((x) => x.id === id);
        if (!r || r.consumed_at) return false;
        r.consumed_at = new Date(t).toISOString();
        r.confirm_via = via;
        r.email_enc = null;
        return true;
      },
    },
  };
  return { deps, rows, sent, upserts, watches, bounceAsks, advance: (ms: number) => (t += ms) };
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

test("코드·링크 유효 시간은 24시간 — 23시간 59분에는 확정, 24시간이 지나면 만료", async () => {
  assert.equal(CODE_TTL_MS, 24 * 3600 * 1000);
  const w = makeWorld();
  await handleRequest(w.deps, req());
  assert.equal(Date.parse(w.rows[0].expires_at) - Date.parse(w.rows[0].created_at), 24 * 3600 * 1000);
  w.advance(24 * 3600 * 1000 - 60 * 1000);
  const c = await handleConfirm(w.deps, { email: "a@example.com", code: w.sent[0].code });
  assert.deepEqual(c.body, { ok: true, status: "subscribed" });
});

test("코드 만료(24시간 뒤)", async () => {
  const w = makeWorld();
  await handleRequest(w.deps, req());
  w.advance(24 * 3600 * 1000 + 1000);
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

test("메일 링크 확정 — 토큰은 해시로만, 한 번만 쓴다, 확정 경로(link)와 칸 이름을 남긴다", async () => {
  const w = makeWorld();
  const r = await handleRequest(w.deps, req({ slot: "inline-top" }));
  assert.equal(r.status, 200);
  const { token, link } = w.sent[0];
  assert.match(token, /^[A-Za-z0-9_-]{43}$/);
  assert.equal(link, `https://site.test/subscribe/confirm/?t=${token}`);
  const row = w.rows[0];
  assert.equal(row.slot, "inline-top");
  assert.equal(JSON.stringify(row).includes(token), false); // 토큰 원문은 저장하지 않는다
  assert.equal(JSON.stringify(row).toLowerCase().includes("example.com"), false); // 이메일 원문도 없다
  const c = await handleConfirmLink(w.deps, { token });
  assert.deepEqual(c.body, { ok: true, status: "subscribed" });
  assert.deepEqual(w.upserts, [{ lang: "ko", path: "/glossary/x/" }]);
  assert.equal(row.confirm_via, "link");
  assert.equal(row.email_enc, null); // 확정 뒤 암호문도 지운다
  // 같은 링크를 다시 눌러도 새로 등록하지 않는다 — '만료'가 아니라 이미 확정했다고 답한다.
  const again = await handleConfirmLink(w.deps, { token });
  assert.deepEqual(again.body, { ok: true, status: "already" });
  assert.equal(w.upserts.length, 1);
});

test("링크도 24시간 뒤에는 만료, 틀린 토큰은 거절", async () => {
  const w = makeWorld();
  await handleRequest(w.deps, req({ lang: "en" }));
  assert.match(w.sent[0].link, /&l=en$/);
  const bad = await handleConfirmLink(w.deps, { token: "x".repeat(43) });
  assert.equal(bad.body.error, "expired");
  assert.equal((await handleConfirmLink(w.deps, { token: "short" })).body.error, "expired");
  w.advance(24 * 3600 * 1000 + 1000);
  const late = await handleConfirmLink(w.deps, { token: w.sent[0].token });
  assert.equal(late.body.error, "expired");
  assert.equal(w.upserts.length, 0);
});

test("GET 은 아무것도 확정하지 않는다 — 스캐너가 링크를 미리 열어도 구독되지 않는다", async () => {
  const w = makeWorld();
  await handleRequest(w.deps, req());
  const token = w.sent[0].token;
  for (const m of ["GET", "HEAD", "PUT"]) {
    const r = await route(w.deps, m, { action: "confirm_link", token }, "1.2.3.4");
    assert.equal(r.status, 405);
  }
  assert.equal(w.upserts.length, 0);
  assert.equal(w.rows[0].consumed_at, null);
  const p = await route(w.deps, "POST", { action: "confirm_link", token }, "1.2.3.4");
  assert.deepEqual(p.body, { ok: true, status: "subscribed" });
});

test("pid 로 확정 — 이메일 없이 다른 화면에서 코드를 넣는다", async () => {
  const w = makeWorld();
  const r = await handleRequest(w.deps, req());
  const pid = String(r.body.pid);
  assert.equal(pid, w.rows[0].id);
  const wrongPid = await handleConfirm(w.deps, { pid: crypto.randomUUID(), code: w.sent[0].code });
  assert.equal(wrongPid.body.error, "expired");
  // pid 와 다른 이메일이 함께 오면 거절
  const mixed = await handleConfirm(w.deps, { pid, email: "b@example.com", code: w.sent[0].code });
  assert.equal(mixed.body.error, "expired");
  const c = await handleConfirm(w.deps, { pid, code: w.sent[0].code });
  assert.deepEqual(c.body, { ok: true, status: "subscribed" });
  assert.equal(w.rows[0].confirm_via, "code");
});

test("함정 칸·수신거부도 pid 를 같은 모양으로 돌려준다(존재 여부를 드러내지 않는다)", async () => {
  const w = makeWorld();
  const hp = await handleRequest(w.deps, req({ hp: "bot" }));
  assert.match(String(hp.body.pid), /^[0-9a-f-]{36}$/);
  const w2 = makeWorld({ lookup: "blacklisted" });
  const bl = await handleRequest(w2.deps, req());
  assert.match(String(bl.body.pid), /^[0-9a-f-]{36}$/);
  assert.equal((await handleConfirm(w2.deps, { pid: String(bl.body.pid), code: "123456" })).body.error, "expired");
});

test("190 적용 전(새 열 없음) — 코드만 보내고, 같은 화면(이메일)으로는 확정된다", async () => {
  const w = makeWorld({ legacy: true });
  const r = await handleRequest(w.deps, req());
  assert.equal(r.status, 200);
  assert.equal(w.sent[0].link, "");
  const byPid = await handleConfirm(w.deps, { pid: String(r.body.pid), code: w.sent[0].code });
  assert.equal(byPid.body.error, "expired");
  const c = await handleConfirm(w.deps, { pid: String(r.body.pid), email: "a@example.com", code: w.sent[0].code });
  assert.deepEqual(c.body, { ok: true, status: "subscribed" });
});

test("수신거부 연락처는 링크로도 되살리지 않는다", async () => {
  const w = makeWorld();
  await handleRequest(w.deps, req());
  const d = { ...w.deps, lookupContact: async () => "blacklisted" as Lookup };
  const c = await handleConfirmLink(d, { token: w.sent[0].token });
  assert.deepEqual(c.body, { ok: true, status: "blocked_unsubscribed" });
  assert.equal(w.upserts.length, 0);
});

test("반송 확인 — 요청 번호로만, 신청 직후에만 답한다", async () => {
  const w = makeWorld({ bounced: true });
  const r = await handleRequest(w.deps, req());
  const pid = String(r.body.pid);
  const s = await route(w.deps, "POST", { action: "status", pid }, "9.9.9.9");
  assert.deepEqual(s, { status: 200, body: { ok: true, bounced: true } });
  assert.deepEqual(w.bounceAsks, [{ email: "a@example.com", since: w.rows[0].created_at }]);
  // 모르는 번호·번호 아닌 값·이메일만 준 요청은 Brevo 를 조회하지 않고 똑같이 false
  for (const b of [{ pid: crypto.randomUUID() }, { pid: "x" }, { email: "a@example.com" }]) {
    assert.deepEqual((await route(w.deps, "POST", { action: "status", ...b }, "9.9.9.9")).body, { ok: true, bounced: false });
  }
  w.advance(BOUNCE_WINDOW_MS + 1);
  assert.deepEqual((await route(w.deps, "POST", { action: "status", pid }, "9.9.9.9")).body, { ok: true, bounced: false });
  assert.equal(w.bounceAsks.length, 1);
});

test("반송 확인 — 멀쩡히 도착했으면 false, 수신거부 주소의 빈 번호도 false", async () => {
  const w = makeWorld();
  const pid = String((await handleRequest(w.deps, req())).body.pid);
  assert.equal((await route(w.deps, "POST", { action: "status", pid }, "9.9.9.9")).body.bounced, false);
  const b = makeWorld({ lookup: "blacklisted", bounced: true });
  const fake = String((await handleRequest(b.deps, req())).body.pid);
  assert.equal((await route(b.deps, "POST", { action: "status", pid: fake }, "9.9.9.9")).body.bounced, false);
  assert.equal(b.bounceAsks.length, 0);
});

test("이메일 암호문·칸 이름·메일 본문", async () => {
  const s = await sealEmail("k", "a@example.com");
  assert.equal(s.includes("example"), false);
  assert.equal(await openEmail("k", s), "a@example.com");
  assert.equal(await openEmail("other", s), null);
  assert.equal(sanitizeSlot("Inline-Top"), "inline-top");
  assert.equal(sanitizeSlot("a b"), null);
  const ko = mailParts("ko", "123456", "https://site.test/subscribe/confirm/?t=abc");
  assert.match(ko.html, /구독 확정/);
  assert.match(ko.text, /24시간/);
  assert.match(ko.subject, /123456/);
  const en = mailParts("en", "123456", "https://site.test/x?t=a&l=en");
  assert.match(en.html, /Confirm subscription/);
  assert.match(en.html, /t=a&amp;l=en/);
  assert.equal(mailParts("en", "123456", "").html.includes("<a "), false);
  // 2026-12-23 영문 확인 메일 — 제목에 받을 내용을, 버튼 아래에 한 줄 소개를 싣는다(코드는 제목에 그대로).
  assert.equal(en.subject, "Confirm your GRM subscription: GMP clauses and what inspectors cited — code 123456");
  const line = "Every Monday: what changed in GMP and what inspectors cited.";
  for (const m of [en, mailParts("en", "123456", "")]) {
    for (const body of [m.html, m.text]) {
      assert.equal(body.split(line).length, 2);
      assert.doesNotMatch(body, /[가-힣]/);
    }
  }
  assert.ok(en.html.indexOf(line) > en.html.indexOf("Confirm subscription</a>"));
});

test("조항 알림 칸(slot clause-watch)에서 확정하면 조항 키를 CLAUSE_WATCH 로 싣는다", async () => {
  const w = makeWorld();
  await handleRequest(w.deps, req({ slot: "clause-watch", path: "/en/clauses/eu-gmp/annex1/9-30/" }));
  const c = await handleConfirm(w.deps, { email: "a@example.com", code: w.sent[0].code });
  assert.deepEqual(c.body, { ok: true, status: "subscribed" });
  assert.deepEqual(w.watches, ["eu-gmp/annex1/9-30"]);
});

test("다른 칸·조항이 아닌 경로면 CLAUSE_WATCH 를 건드리지 않는다", async () => {
  const w = makeWorld();
  await handleRequest(w.deps, req({ slot: "inline-after-findings", path: "/clauses/eu-gmp/annex1/9-30/" }));
  await handleConfirm(w.deps, { email: "a@example.com", code: w.sent[0].code });
  assert.deepEqual(w.watches, [""]);
  assert.equal(clauseWatchKey("clause-watch", "/clauses/eu-gmp/annex1/"), "");
  assert.equal(clauseWatchKey("clause-watch", "/glossary/x/"), "");
  assert.equal(clauseWatchKey("clause-watch", "/clauses/mfds-gmp/byl11/7-7/"), "mfds-gmp/byl11/7-7");
  assert.equal(clauseWatchKey(null, "/clauses/mfds-gmp/byl11/7-7/"), "");
});
