import { checkTarget, handle, isServiceRoleJwt } from "./logic.ts";

const env = { keys: ["test-service-key"], region: "ap-northeast-2" };

function eq(a: unknown, b: unknown) {
  if (a !== b) throw new Error(`${a} !== ${b}`);
}

function call(body: unknown, key = "test-service-key") {
  return new Request("http://local/kr-egress", {
    method: "POST",
    headers: { authorization: `Bearer ${key}` },
    body: JSON.stringify(body),
  });
}

Deno.test("정확히 네 호스트만", () => {
  for (const ok of [
    "https://www.mfds.go.kr/x",
    "http://www.law.go.kr/x",
    "https://nedrug.mfds.go.kr:443/x",
    "https://apis.data.go.kr/x?serviceKey=dummy",
  ]) eq(checkTarget(ok) !== null, true);
  for (const bad of [
    "https://mfds.go.kr/",
    "https://www.mfds.go.kr.example.com/",
    "https://evil.example/?https://www.mfds.go.kr",
    "https://user:pw@www.mfds.go.kr/",
    "https://211.34.216.1/",
    "https://127.0.0.1/",
    "https://[::1]/",
    "https://www.mfds.go.kr@evil.example/",
    "https://www.mfds.go.kr:8443/",
    "ftp://www.mfds.go.kr/",
    "file:///etc/passwd",
    "",
  ]) eq(checkTarget(bad), null);
});

Deno.test("열쇠가 없거나 다르면 원 서버를 부르지 않는다", async () => {
  const never = () => {
    throw new Error("called");
  };
  const res = await handle(call({ url: "https://www.mfds.go.kr/" }, "anon-key"), env, never);
  eq(res.status, 401);
  eq(res.headers.get("x-kr-relay-error"), "unauthorized");
  eq(res.headers.get("x-kr-relay"), null);
});

Deno.test("상태와 머리를 그대로, 다른 호스트 리디렉션은 거절", async () => {
  const pass = await handle(call({ url: "https://www.mfds.go.kr/a" }), env, () =>
    Promise.resolve(new Response("no", { status: 404, headers: { "content-type": "text/html", "set-cookie": "a=1" } })));
  eq(pass.status, 404);
  eq(pass.headers.get("x-kr-relay"), "1");
  eq(pass.headers.get("content-type"), "text/html");
  eq(pass.headers.get("set-cookie"), null);
  eq(await pass.text(), "no");

  let calls = 0;
  const out = await handle(call({ url: "https://www.mfds.go.kr/a" }), env, () => {
    calls++;
    return Promise.resolve(new Response(null, { status: 302, headers: { location: "https://evil.example/x" } }));
  });
  eq(calls, 1);
  eq(out.headers.get("x-kr-relay-error"), "redirect_blocked");
});

Deno.test("같은 목록 안의 리디렉션은 따라가고 최종 주소의 열쇠는 가린다", async () => {
  const seen: string[] = [];
  const res = await handle(call({ url: "http://www.law.go.kr/a" }), env, (url) => {
    seen.push(url);
    return Promise.resolve(
      seen.length === 1
        ? new Response(null, { status: 302, headers: { location: "https://www.law.go.kr/b?OC=dummy" } })
        : new Response("ok"),
    );
  });
  eq(res.status, 200);
  eq(res.headers.get("x-kr-final-url"), "https://www.law.go.kr/b?OC=***");
  await res.text();
});

Deno.test("원 서버 연결 실패 글에 주소가 없다", async () => {
  const res = await handle(call({ url: "https://apis.data.go.kr/a?serviceKey=dummy" }), env, () =>
    Promise.reject(new TypeError("error sending request for url (https://apis.data.go.kr/a?serviceKey=dummy)")));
  eq(res.headers.get("x-kr-relay-error"), "upstream_unreachable");
  eq((await res.text()).includes("dummy"), false);
});

Deno.test("예전 형식 열쇠는 service_role 이고 기한 안일 때만", () => {
  const jwt = (claims: unknown, sig = "sig") => `e30.${btoa(JSON.stringify(claims)).replace(/=+$/, "")}.${sig}`;
  eq(isServiceRoleJwt(jwt({ role: "service_role", exp: 2000 }), 1_000_000), true);
  eq(isServiceRoleJwt(jwt({ role: "service_role", exp: 2000 }), 3_000_000), false);
  eq(isServiceRoleJwt(jwt({ role: "service_role" }), 1_000_000), false);
  eq(isServiceRoleJwt(jwt({ role: "anon", exp: 2000 }), 1_000_000), false);
  eq(isServiceRoleJwt(jwt({ role: "authenticated", exp: 2000 }), 1_000_000), false);
  eq(isServiceRoleJwt(jwt({ role: "service_role", exp: 2000 }, ""), 1_000_000), false);
  for (const bad of ["", "a.b.c", "test", "sb_secret_x"]) eq(isServiceRoleJwt(bad), false);
});
