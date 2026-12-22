// 구독자 명단 합치기 시험 — `deno test` 와 `node --test`(타입 제거) 양쪽에서 돈다.
import test from "node:test";
import assert from "node:assert/strict";
import { adminAddAttempts, countPeople, isSuspect, mergePeople, PAGE, readAll, removeTargets } from "./logic.ts";

const c = (n: string, day: number, more = {}) => ({
  id: n, email: `${n}@example.com`, createdAt: `2026-12-${String(day).padStart(2, "0")}T00:00:00Z`, ...more,
});

test("두 리스트에 있는 사람은 한 줄, 받는 사람은 한 번만 센다", () => {
  const ko = [c("a", 1), c("Both", 2), c("fake", 3), c("gone", 4, { emailBlacklisted: true })];
  const en = [c("both", 2), c("new", 9)];
  const people = mergePeople(ko, en, new Set(["fake@example.com"]));
  assert.deepEqual(people.map((p) => p.email.split("@")[0]), ["new", "gone", "fake", "both", "a"]);
  assert.deepEqual(people.find((p) => p.email.startsWith("both"))?.lists, ["ko", "en"]);
  assert.deepEqual(countPeople(people), {
    receiving: 3, ko: 2, en: 2, both: 1, quarantined: 1, blacklisted: 1, people: 5,
  });
});

test("격리 리스트를 못 읽으면 격리 0명이 아니라 모름", () => {
  const people = mergePeople([c("a", 1)], [], null);
  assert.equal(people[0].quarantined, null);
  assert.equal(countPeople(people).quarantined, null);
});

test("100명·500명이 넘어도 끝까지 읽고, 중간에 실패하면 null", async () => {
  const all = Array.from({ length: PAGE * 2 + 7 }, (_, i) => c(`u${i}`, 1));
  assert.equal((await readAll((o) => Promise.resolve(all.slice(o, o + PAGE))))?.length, all.length);
  assert.equal(await readAll((o) => Promise.resolve(o ? null : all.slice(0, PAGE))), null);
  assert.equal(await readAll(() => Promise.resolve(all.slice(0, PAGE))), null); // 상한 초과
});

test("운영자가 추가한 사람은 격리되지 않고, 기존 기록은 덮어쓰지 않는다", () => {
  const at = "2026-12-22T12:00:00.000Z";
  const [full, base] = adminAddAttempts(undefined, at);
  assert.deepEqual(full, { SIGNUP_PATH: "/admin/", SIGNUP_LANG: "ko", SOURCE: "admin-add", CONSENT_AT: at });
  for (const attributes of [full, base]) assert.equal(isSuspect({ createdAt: at, attributes }), false);
  assert.equal(isSuspect({ createdAt: at, attributes: {} }), true);
  // SOURCE 만으로는 정상으로 보지 않는다(가입 경로가 근거).
  assert.equal(isSuspect({ createdAt: at, attributes: { SOURCE: "admin-add", CONSENT_AT: at } }), true);
  const old = { SIGNUP_PATH: "/glossary/", SIGNUP_LANG: "en", SOURCE: "signup-optin", CONSENT_AT: "2026-12-01T00:00:00.000Z" };
  assert.deepEqual(adminAddAttempts(old, at), [{}, {}]);
});

test("제거 대상은 요청한 리스트만", () => {
  assert.deepEqual(removeTargets(undefined), ["ko"]);
  assert.deepEqual(removeTargets(["en", "ko", "en"]), ["en", "ko"]);
  for (const bad of [[], "ko", ["ko", "7"], null]) assert.equal(removeTargets(bad), null);
});
