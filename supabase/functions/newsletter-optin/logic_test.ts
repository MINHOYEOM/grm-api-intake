// 회원 옵트인 속성 시험 — `deno test` 와 `node --test`(타입 제거) 양쪽에서 돈다.
import test from "node:test";
import assert from "node:assert/strict";
import { registerWithFallback } from "../_shared/brevo_register.ts";
import { attributeAttempts } from "./logic.ts";

const V = { source: "signup-optin", at: "2026-12-22T06:44:20.901Z", ver: "optin-v2", lang: "en" as const };

test("두 경로 모두 가입 경로·언어를 남긴다", () => {
  for (const source of ["signup-optin", "login-nudge"]) {
    const [full, base] = attributeAttempts(null, { ...V, source });
    assert.deepEqual(base, { SIGNUP_PATH: `/member/${source}/`, SIGNUP_LANG: "en" });
    assert.deepEqual(full, { ...base, SOURCE: source, CONSENT_AT: V.at, CONSENT_VER: V.ver });
  }
});

test("이미 있는 가입 페이지·언어는 덮어쓰지 않는다", () => {
  const [full, base] = attributeAttempts({ SIGNUP_PATH: "/glossary/capa/", SIGNUP_LANG: "ko" }, V);
  assert.deepEqual(base, {});
  assert.equal("SIGNUP_PATH" in full, false);
  assert.equal(attributeAttempts({ SIGNUP_PATH: " " }, V)[1].SIGNUP_PATH, "/member/signup-optin/");
});

test("400 이면 동의 근거만 빼고 다시 시도하며, 새 연락처를 경로 없이 등록하지 않는다", async () => {
  const seen: Record<string, string>[] = [];
  const run = (statuses: number[]) =>
    registerWithFallback(attributeAttempts(null, V), (a) => {
      seen.push(a);
      return Promise.resolve({ status: statuses[seen.length - 1] });
    });
  assert.deepEqual(await run([400, 201]), { res: { status: 201 }, attrs: false });
  assert.equal(seen.length, 2);
  seen.length = 0;
  assert.equal((await run([400, 400])).res.status, 400);
  assert.equal(seen.length, 2);
  assert.ok(seen.every((a) => a.SIGNUP_PATH));
  seen.length = 0;
  assert.deepEqual(await run([500]), { res: { status: 500 }, attrs: true });
  assert.equal(seen.length, 1);
});
