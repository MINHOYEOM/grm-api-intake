// 국내 기관 4곳만 대신 받아 주는 중계. 수집기(GitHub 러너)가 서울 리전으로 부른다.
// 주소에는 공공데이터 인증키가 실리므로 요청 본문으로만 받고, 로그와 오류 글에 남기지 않는다.

export const ALLOWED_HOSTS = new Set([
  "www.mfds.go.kr",
  "nedrug.mfds.go.kr",
  "www.law.go.kr",
  "apis.data.go.kr",
]);

const REQUEST_HEADERS = ["user-agent", "accept", "accept-language", "range", "referer"];
const RESPONSE_HEADERS = [
  "content-type",
  "content-disposition",
  "last-modified",
  "retry-after",
  "content-range",
  "accept-ranges",
];
const MAX_REDIRECTS = 5;
const MAX_HEADER_WAIT_S = 140; // 150초 안에 응답 머리를 못 보내면 게이트웨이가 504 를 낸다

export type Env = { keys: string[]; region: string };
export type Fetcher = (url: string, init: RequestInit) => Promise<Response>;

export function timingSafeEqual(a: string, b: string): boolean {
  if (a.length !== b.length) return false;
  let d = 0;
  for (let i = 0; i < a.length; i++) d |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return d === 0;
}

export function checkTarget(raw: unknown, base?: URL): URL | null {
  if (typeof raw !== "string" || !raw) return null;
  let url: URL;
  try {
    url = new URL(raw, base);
  } catch (_) {
    return null;
  }
  if (url.protocol !== "https:" && url.protocol !== "http:") return null;
  if (url.username || url.password || url.port) return null; // 기본 포트는 URL 이 비워 둔다
  return ALLOWED_HOSTS.has(url.hostname) ? url : null;
}

function relayError(code: string, status: number): Response {
  return new Response(JSON.stringify({ error: code }), {
    status,
    headers: { "content-type": "application/json", "x-kr-relay-error": code },
  });
}

function authorized(req: Request, env: Env): boolean {
  const bearer = (req.headers.get("authorization") || "").replace(/^Bearer\s+/i, "").trim();
  let ok = isServiceRoleJwt(bearer);
  for (const key of env.keys) {
    if (key && timingSafeEqual(bearer, key)) ok = true;
  }
  return ok;
}

// 깃허브의 service_role 은 예전 형식(JWT)이고 함수 환경에는 새 형식 열쇠가 들어 있어 글자로는 비교할 수 없다.
// 서명은 게이트웨이(config.toml verify_jwt = true)가 이미 확인했다. 그 설정을 끄면 이 검사는 뜻이 없다.
export function isServiceRoleJwt(token: string, now = Date.now()): boolean {
  const parts = token.split(".");
  if (parts.length !== 3 || !parts[2]) return false;
  try {
    const claims = JSON.parse(atob(parts[1].replace(/-/g, "+").replace(/_/g, "/")));
    return claims.role === "service_role" && Number(claims.exp) * 1000 > now;
  } catch (_) {
    return false;
  }
}

function maskKeys(url: string): string {
  return url.replace(/([?&](?:servicekey|oc)=)[^&#]*/gi, "$1***");
}

// 원 서버 연결이 도중에 끊기면 주소가 실린 오류 글이 기록되지 않게 바꿔 던진다.
function quietBody(body: ReadableStream<Uint8Array>): ReadableStream<Uint8Array> {
  const reader = body.getReader();
  return new ReadableStream({
    async pull(controller) {
      try {
        const { done, value } = await reader.read();
        if (done) controller.close();
        else controller.enqueue(value);
      } catch (_) {
        controller.error(new Error("upstream_body"));
      }
    },
    cancel() {
      reader.cancel().catch(() => {});
    },
  });
}

export async function handle(req: Request, env: Env, fetcher: Fetcher = fetch): Promise<Response> {
  if (req.method !== "POST") return relayError("method_not_allowed", 405);
  if (!env.keys.some(Boolean)) return relayError("not_configured", 500);
  if (!authorized(req, env)) return relayError("unauthorized", 401);

  let body: Record<string, unknown>;
  try {
    body = await req.json();
  } catch (_) {
    return relayError("bad_request", 400);
  }
  if (!body || typeof body !== "object") return relayError("bad_request", 400);
  if (body.ping === true) {
    return new Response(JSON.stringify({ region: env.region }), {
      headers: { "content-type": "application/json", "x-kr-relay": "1" },
    });
  }

  const method = String(body.method || "GET").toUpperCase();
  if (method !== "GET" && method !== "HEAD") return relayError("bad_request", 400);
  let url = checkTarget(body.url);
  if (!url) return relayError("target_not_allowed", 403);

  const headers = new Headers();
  const given = (body.headers && typeof body.headers === "object" ? body.headers : {}) as Record<string, unknown>;
  for (const [name, value] of Object.entries(given)) {
    if (REQUEST_HEADERS.includes(name.toLowerCase()) && typeof value === "string") headers.set(name, value);
  }

  const wait = Math.min(Math.max(Number(body.timeout) || 60, 1), MAX_HEADER_WAIT_S);
  const abort = new AbortController();
  const timer = setTimeout(() => abort.abort(), wait * 1000);
  const cookies = new Map<string, Map<string, string>>(); // 한 요청 안의 리디렉션에만, 호스트별
  let redirected = false;
  try {
    for (let hop = 0; hop <= MAX_REDIRECTS; hop++) {
      const jar = cookies.get(url.hostname);
      if (jar?.size) headers.set("cookie", [...jar].map(([k, v]) => `${k}=${v}`).join("; "));
      else headers.delete("cookie");

      const upstream = await fetcher(url.href, { method, headers, redirect: "manual", signal: abort.signal });
      const location = upstream.headers.get("location");
      const isRedirect = [301, 302, 303, 307, 308].includes(upstream.status) && !!location;

      if (isRedirect && body.redirect !== false) {
        const next = checkTarget(location, url);
        await upstream.body?.cancel();
        if (!next) return relayError("redirect_blocked", 502);
        const own = cookies.get(url.hostname) ?? new Map<string, string>();
        for (const line of upstream.headers.getSetCookie()) {
          const pair = line.split(";", 1)[0];
          const eq = pair.indexOf("=");
          if (eq > 0) own.set(pair.slice(0, eq).trim(), pair.slice(eq + 1).trim());
        }
        cookies.set(url.hostname, own);
        url = next;
        redirected = true;
        continue;
      }

      const out = new Headers({ "x-kr-relay": "1" });
      for (const name of RESPONSE_HEADERS) {
        const value = upstream.headers.get(name);
        if (value !== null) out.set(name, value);
      }
      if (isRedirect) out.set("location", maskKeys(location!));
      if (redirected) out.set("x-kr-final-url", maskKeys(url.href));
      // 덜 받은 본문을 성공으로 읽지 않게 원 길이를 따로 알린다(압축을 풀어 받은 경우는 길이가 달라 뺀다).
      const length = upstream.headers.get("content-length");
      if (method === "GET" && length && !upstream.headers.get("content-encoding")) out.set("x-kr-content-length", length);
      const empty = method === "HEAD" || [204, 205, 304].includes(upstream.status) || !upstream.body;
      if (empty) await upstream.body?.cancel();
      return new Response(empty ? null : quietBody(upstream.body!), { status: upstream.status, headers: out });
    }
    return relayError("too_many_redirects", 502);
  } catch (_) {
    return relayError(abort.signal.aborted ? "upstream_timeout" : "upstream_unreachable", 502);
  } finally {
    clearTimeout(timer); // 머리를 받은 뒤의 본문 전송은 끊지 않는다
  }
}
