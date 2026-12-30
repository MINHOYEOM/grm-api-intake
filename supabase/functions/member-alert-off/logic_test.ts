// 알림 메일 끄기 열쇠 시험 — `deno test` 와 `node --test`(타입 제거) 양쪽에서 돈다.
import test from "node:test";
import assert from "node:assert/strict";
import { find, sign, tokenOf, wellFormed } from "./logic.ts";

const UID = "00000000-0000-4000-8000-000000000001";
const OTHER = "00000000-0000-4000-8000-000000000002";

test("the token finds only its own member", async () => {
  const t = await sign("s3cret", UID);
  assert.equal(await find("s3cret", t, [OTHER, UID]), UID);
  assert.equal(await find("s3cret", t, [OTHER]), "");
  assert.equal(await find("other", t, [UID]), "");
  assert.equal(await find("", t, [UID]), "");
});

test("the token carries no member number", async () => {
  const t = await sign("s3cret", UID);
  assert.equal(t.length, 43);
  assert.ok(!t.includes(UID) && !t.includes("0000"));
});

test("malformed tokens are refused", async () => {
  for (const t of ["", ".", UID, UID + "." + await sign("s3cret", UID), "a".repeat(300), 42, null]) {
    assert.equal(wellFormed(t), false);
    assert.equal(await find("s3cret", t, [UID]), "");
  }
});

// 발송 작업(member_alert_service.off_token)과 같은 값 — tests/test_member_alert_service.py 의 OFF_VECTOR 와 같다
test("same signature as the mail job", async () => {
  assert.equal(await sign("s3cret", UID), "bW6HKzTDZrhXZTMm_D1sdZlDN7SznFdgFPp677Pemo4");
});

test("token comes from the body or from the address", () => {
  assert.equal(tokenOf("https://x.test/f?t=abc", {}), "abc");
  assert.equal(tokenOf("https://x.test/f?t=abc", { t: "def" }), "def");
  assert.equal(tokenOf("not a url", {}), "");
});
