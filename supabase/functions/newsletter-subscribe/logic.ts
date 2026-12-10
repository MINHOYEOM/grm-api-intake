// 뉴스레터 구독 접수의 핵심 규칙 — 외부 의존(DB·Brevo·Turnstile)은 모두 주입받는다.
// 그래서 Deno 와 Node(타입 제거) 어느 쪽에서도 같은 시험이 돈다(logic_test.ts).
// 이 파일은 이메일 원문을 로그·응답에 남기지 않는다(상태 문자열만 돌려준다).

export const CODE_TTL_MS = 15 * 60 * 1000;
export const MAX_ATTEMPTS = 5;
export const COOLDOWN_MS = 45 * 1000;
export const PER_EMAIL_HOUR = 5;
export const PER_IP_HOUR = 20;
export const DAILY_CAP_DEFAULT = 150;

export type Lang = "ko" | "en";

export interface Challenge {
  id: string;
  email_hash: string;
  ip_hash: string;
  code_hash: string;
  lang: Lang;
  signup_path: string;
  attempts: number;
  created_at: string;
  expires_at: string;
  consumed_at: string | null;
}

export interface Store {
  countSince(col: "email_hash" | "ip_hash" | "all", value: string, sinceIso: string): Promise<number>;
  latestCreatedAt(emailHash: string): Promise<string | null>;
  insert(row: Omit<Challenge, "attempts" | "consumed_at">): Promise<boolean>;
  remove(id: string): Promise<void>;
  latestPending(emailHash: string): Promise<Challenge | null>;
  bumpAttempt(id: string, max: number): Promise<number | null>;
  consume(id: string): Promise<boolean>;
}

export type Lookup = "none" | "exists" | "blacklisted" | "error";

export interface Deps {
  store: Store;
  sendCode(email: string, lang: Lang, code: string): Promise<boolean>;
  lookupContact(email: string): Promise<Lookup>;
  upsertContact(email: string, lang: Lang, signupPath: string, nowIso: string): Promise<boolean>;
  hasList(lang: Lang): boolean;
  verifyHuman(token: string, ip: string): Promise<boolean>; // 키가 없으면 true(건너뜀)
  now(): number;
  pepper: string;
  dailyCap: number;
}

export interface Result {
  status: number;
  body: Record<string, unknown>;
}

const EMAIL_RE = /^[^\s@]{1,64}@[^\s@]{1,255}\.[^\s@]{2,}$/;

export function normalizeEmail(v: unknown): string {
  return String(v ?? "").trim().toLowerCase();
}

export function isValidEmail(email: string): boolean {
  return email.length <= 254 && EMAIL_RE.test(email);
}

// 가입 페이지 경로 — 사이트 스크립트와 같은 허용 문자. 위반이면 "/"(SIGNUP_PATH 가 비면 발송 가드가 의심으로 본다).
export function sanitizePath(v: unknown): string {
  let p = String(v ?? "").toLowerCase().replace(/index\.html?$/, "");
  if (!p.startsWith("/")) p = "/" + p;
  p = p.slice(0, 80);
  return /^\/[a-z0-9\-_./]*$/.test(p) ? p : "/";
}

export function normalizeLang(v: unknown): Lang {
  return String(v ?? "") === "en" ? "en" : "ko";
}

export async function hmacHex(pepper: string, msg: string): Promise<string> {
  const enc = new TextEncoder();
  const key = await crypto.subtle.importKey("raw", enc.encode(pepper), { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  const sig = new Uint8Array(await crypto.subtle.sign("HMAC", key, enc.encode(msg)));
  return Array.from(sig, (b) => b.toString(16).padStart(2, "0")).join("");
}

export function timingSafeEqual(a: string, b: string): boolean {
  if (a.length !== b.length) return false;
  let d = 0;
  for (let i = 0; i < a.length; i++) d |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return d === 0;
}

export function randomCode(): string {
  const buf = new Uint32Array(1);
  const limit = Math.floor(0x100000000 / 1000000) * 1000000; // 편향 없는 6자리
  do {
    crypto.getRandomValues(buf);
  } while (buf[0] >= limit);
  return String(buf[0] % 1000000).padStart(6, "0");
}

const ok = (body: Record<string, unknown>): Result => ({ status: 200, body: { ok: true, ...body } });
const err = (status: number, error: string, extra: Record<string, unknown> = {}): Result => ({
  status,
  body: { error, ...extra },
});

export interface RequestInput {
  email: unknown;
  lang: unknown;
  path: unknown;
  hp: unknown;
  token: unknown;
  ip: string;
}

export async function handleRequest(deps: Deps, input: RequestInput): Promise<Result> {
  const email = normalizeEmail(input.email);
  if (!isValidEmail(email)) return err(400, "bad_email");
  // 함정 칸이 채워졌으면 봇이다 — 성공처럼 답하고 아무것도 하지 않는다.
  if (String(input.hp ?? "").trim() !== "") return ok({ status: "sent" });

  if (!(await deps.verifyHuman(String(input.token ?? ""), input.ip))) return err(400, "human_check_failed");

  const lang = normalizeLang(input.lang);
  if (!deps.hasList(lang)) return err(400, "lang_unavailable");

  const now = deps.now();
  const emailHash = await hmacHex(deps.pepper, "e:" + email);
  const ipHash = await hmacHex(deps.pepper, "i:" + (input.ip || "-"));
  const iso = (ms: number) => new Date(ms).toISOString();

  const last = await deps.store.latestCreatedAt(emailHash);
  if (last && now - Date.parse(last) < COOLDOWN_MS) return err(429, "rate_limited");
  const hourAgo = iso(now - 3600 * 1000);
  if ((await deps.store.countSince("email_hash", emailHash, hourAgo)) >= PER_EMAIL_HOUR) return err(429, "rate_limited");
  if ((await deps.store.countSince("ip_hash", ipHash, hourAgo)) >= PER_IP_HOUR) return err(429, "rate_limited");
  // 하루 총량 — Brevo 거래 메일 무료 한도를 지킨다.
  if ((await deps.store.countSince("all", "", iso(now - 24 * 3600 * 1000))) >= deps.dailyCap) {
    return err(429, "rate_limited");
  }

  const found = await deps.lookupContact(email);
  if (found === "error") return err(502, "brevo_request_failed");
  // 수신거부한 주소에는 코드를 보내지 않는다(존재 여부를 드러내지 않도록 응답은 같다).
  if (found === "blacklisted") return ok({ status: "sent" });

  const code = randomCode();
  const id = crypto.randomUUID();
  const codeHash = await hmacHex(deps.pepper, `c:${id}:${code}`);
  const stored = await deps.store.insert({
    id,
    email_hash: emailHash,
    ip_hash: ipHash,
    code_hash: codeHash,
    lang,
    signup_path: sanitizePath(input.path),
    created_at: iso(now),
    expires_at: iso(now + CODE_TTL_MS),
  });
  if (!stored) return err(500, "store_failed");
  if (!(await deps.sendCode(email, lang, code))) {
    await deps.store.remove(id);
    return err(502, "mail_failed");
  }
  return ok({ status: "sent" });
}

export interface ConfirmInput {
  email: unknown;
  code: unknown;
}

export async function handleConfirm(deps: Deps, input: ConfirmInput): Promise<Result> {
  const email = normalizeEmail(input.email);
  if (!isValidEmail(email)) return err(400, "bad_email");
  const code = String(input.code ?? "").trim();
  if (!/^\d{6}$/.test(code)) return err(400, "invalid_code");

  const emailHash = await hmacHex(deps.pepper, "e:" + email);
  const ch = await deps.store.latestPending(emailHash);
  if (!ch || Date.parse(ch.expires_at) <= deps.now()) return err(400, "expired");

  const attempts = await deps.store.bumpAttempt(ch.id, MAX_ATTEMPTS);
  if (attempts === null) return err(429, "too_many_attempts");

  const given = await hmacHex(deps.pepper, `c:${ch.id}:${code}`);
  if (!timingSafeEqual(given, ch.code_hash)) {
    return err(400, "invalid_code", { remaining: Math.max(MAX_ATTEMPTS - attempts, 0) });
  }

  const found = await deps.lookupContact(email);
  if (found === "error") return err(502, "brevo_request_failed");
  // 되살리지 않는다 — 코드는 소진시키고 상태만 알린다.
  if (found === "blacklisted") {
    await deps.store.consume(ch.id);
    return ok({ status: "blocked_unsubscribed" });
  }
  // 등록을 먼저, 코드 소진은 나중 — 등록이 실패하면 같은 코드로 다시 시도할 수 있다(등록은 멱등).
  if (!(await deps.upsertContact(email, ch.lang, ch.signup_path || "/", new Date(deps.now()).toISOString()))) {
    return err(502, "brevo_request_failed");
  }
  await deps.store.consume(ch.id);
  return ok({ status: "subscribed" });
}
