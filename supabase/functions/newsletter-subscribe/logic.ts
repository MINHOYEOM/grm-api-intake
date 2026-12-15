// 뉴스레터 구독 접수의 핵심 규칙 — 외부 의존(DB·Brevo·Turnstile)은 모두 주입받는다.
// 그래서 Deno 와 Node(타입 제거) 어느 쪽에서도 같은 시험이 돈다(logic_test.ts).
// 이 파일은 이메일 원문을 로그·응답에 남기지 않는다(상태 문자열만 돌려준다).

// 24시간 — 메일 앱에 다녀오거나 다음 날 메일을 여는 사람도 끝낼 수 있게(12-15 실측: 15분일 때 나흘 뒤 연 사람이 놓쳤다).
// 추측 방어는 시간이 아니라 시도 횟수(코드당 5회)·요청 횟수(같은 이메일 시간당 5회)가 맡는다.
export const CODE_TTL_MS = 24 * 60 * 60 * 1000;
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
  sendCode(email: string, lang: Lang, code: string, signupPath: string): Promise<boolean>;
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

// 코드 메일의 버튼 주소 — 신청한 페이지로 돌아가 코드 칸을 미리 채운다.
// 코드는 주소의 # 뒤(조각)에만 싣는다: 조각은 서버로 가지 않아 접속 기록에 남지 않는다. 이메일은 싣지 않는다.
// 이 주소를 열기만 해서는 구독되지 않는다 — 화면에서 사람이 '확인'을 눌러야 하고, 확인에는 이메일도 필요하다
// (같은 브라우저면 신청 때 저장해 둔 값, 아니면 직접 입력). 그래서 메일 보안 스캐너가 미리 열어도 확정되지 않는다.
export const SITE_DEFAULT = "https://grm-solutions.com";
export function confirmLink(site: string, signupPath: string, code: string): string {
  const s = String(site ?? "").replace(/\/+$/, "");
  const origin = /^https:\/\/[a-z0-9.-]+$/i.test(s) ? s : SITE_DEFAULT;
  const c = /^\d{6}$/.test(code) ? code : "";
  return `${origin}${sanitizePath(signupPath)}#grm-code=${c}`;
}

// 코드 메일 본문 — 이 함수의 거래 메일이다(Brevo 템플릿 아님). 코드와 버튼 둘 다 준다:
// 버튼은 화면을 열어 코드를 채우고, 버튼을 못 쓰는 사람은 코드를 직접 넣는다.
export function codeMail(lang: Lang, code: string, link: string): { subject: string; html: string; text: string } {
  const btn = (label: string) =>
    `<p style="margin:24px 0"><a href="${link}" style="display:inline-block;padding:13px 22px;border-radius:8px;background:#B9542F;color:#ffffff;font-weight:700;text-decoration:none">${label}</a></p>`;
  const big = `<p style="font-size:28px;font-weight:700;letter-spacing:4px">${code}</p>`;
  if (lang === "en") {
    return {
      subject: `Your GRM Solutions Brief confirmation code: ${code}`,
      text: `Your confirmation code is ${code}\n\nOpen this link to return to GRM with the code filled in, then press Verify:\n${link}\n\nOpening the link alone does not subscribe you. The code works for 24 hours.\nIf you did not request this, ignore this email — you will not be subscribed.`,
      html: `<p>Your confirmation code is</p>${big}${btn("Enter the code on GRM")}<p>Opening the link alone does not subscribe you — press Verify on the page. The code works for 24 hours.</p><p>If you did not request this, ignore this email — you will not be subscribed.</p>`,
    };
  }
  return {
    subject: `GRM Solutions Brief 구독 확인 코드: ${code}`,
    text: `구독 확인 코드는 ${code} 입니다.\n\n아래 주소를 열면 신청하신 화면에 코드가 채워집니다. '확인'을 누르면 구독이 끝납니다.\n${link}\n\n주소를 열기만 해서는 구독되지 않습니다. 코드는 24시간 동안 쓸 수 있습니다.\n본인이 요청하지 않았다면 이 메일을 무시해 주세요.`,
    html: `<p>구독 확인 코드는</p>${big}${btn("GRM 에서 코드 넣기")}<p>버튼을 눌러도 바로 구독되지는 않습니다. 열린 화면에서 '확인'을 눌러야 끝납니다. 코드는 24시간 동안 쓸 수 있습니다.</p><p>본인이 요청하지 않았다면 이 메일을 무시해 주세요.</p>`,
  };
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
  const signupPath = sanitizePath(input.path);
  const stored = await deps.store.insert({
    id,
    email_hash: emailHash,
    ip_hash: ipHash,
    code_hash: codeHash,
    lang,
    signup_path: signupPath,
    created_at: iso(now),
    expires_at: iso(now + CODE_TTL_MS),
  });
  if (!stored) return err(500, "store_failed");
  if (!(await deps.sendCode(email, lang, code, signupPath))) {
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
