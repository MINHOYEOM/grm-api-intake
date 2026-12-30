// 알림 메일 끄기 열쇠 시험 — `deno test` 와 `node --test`(타입 제거) 양쪽에서 돈다.
import test from "node:test";
import assert from "node:assert/strict";
import { sign, tokenOf, verify } from "./logic.ts";

const UID = "00000000-0000-4000-8000-000000000001";

test("a token made with the secret turns off only that member", async () => {
  const t = UID + "." + await sign("s3cret", UID);
  assert.equal(await verify("s3cret", t), UID);
  assert.equal(await verify("s3cret", t.toUpperCase().replace(UID.toUpperCase(), UID)), "");
  assert.equal(await verify("other", t), "");
  assert.equal(await verify("", t), "");
  const other = "00000000-0000-4000-8000-000000000002";
  assert.equal(await verify("s3cret", other + "." + t.split(".")[1]), "");
});

test("malformed tokens are refused", async () => {
  for (const t of ["", ".", UID, UID + ".", "x." + await sign("s3cret", "x"), "a".repeat(300)]) {
    assert.equal(await verify("s3cret", t), "");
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
