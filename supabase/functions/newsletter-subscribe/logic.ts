// 뉴스레터 구독 접수의 핵심 규칙 — 외부 의존(DB·Brevo·Turnstile)은 모두 주입받는다.
// 그래서 Deno 와 Node(타입 제거) 어느 쪽에서도 같은 시험이 돈다(logic_test.ts).
// 이 파일은 이메일 원문을 로그·응답에 남기지 않는다(상태 문자열만 돌려준다).

// [구독 확정 한 번에 2026-12-15] 15분 → 24시간. 12-08~12-14 확정 안 된 요청은 전부 코드 입력 0회였다 —
// 회사 메일 게이트웨이의 지연·검역, 탭을 닫은 뒤에 메일을 여는 경우를 15분이 받지 못했다.
// 코드 추측은 여전히 코드당 5회(MAX_ATTEMPTS)라 유효 시간을 늘려도 맞힐 확률은 그대로다.
export const CODE_TTL_MS = 24 * 3600 * 1000;
export const MAX_ATTEMPTS = 5;
export const COOLDOWN_MS = 45 * 1000;
export const PER_EMAIL_HOUR = 5;
export const PER_IP_HOUR = 20;
export const DAILY_CAP_DEFAULT = 150;
// [반송 안내 2026-12-22] 반송 여부는 신청 직후에만 묻는다 — 이 시간이 지난 요청 번호로는 Brevo 를 조회하지 않는다.
export const BOUNCE_WINDOW_MS = 15 * 60 * 1000;

export type Lang = "ko" | "en";
export type ConfirmVia = "code" | "link";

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
  // 190 마이그레이션 이후 열 — 적용 전 행(또는 적용 전 삽입 폴백)에서는 비어 있다.
  link_hash?: string | null; // 메일 확정 링크 토큰의 HMAC(토큰 원문은 저장하지 않는다)
  email_enc?: string | null; // 이메일 암호문(AES-GCM, pepper 파생 키) — 확정·만료 뒤 지운다
  slot?: string | null; // 어느 구독 칸에서 신청했나(band·cta·inline-top·home-band …)
  confirm_via?: ConfirmVia | null;
}

export type NewRow = Omit<Challenge, "attempts" | "consumed_at" | "confirm_via">;

export interface Store {
  countSince(col: "email_hash" | "ip_hash" | "all", value: string, sinceIso: string): Promise<number>;
  latestCreatedAt(emailHash: string): Promise<string | null>;
  // true = 새 열까지 저장 · "legacy" = 새 열 없이 저장(190 적용 전) · false = 실패
  insert(row: NewRow): Promise<boolean | "legacy">;
  remove(id: string): Promise<void>;
  latestPending(emailHash: string): Promise<Challenge | null>;
  pendingById(id: string): Promise<Challenge | null>;
  pendingByLinkHash(linkHash: string): Promise<Challenge | null>;
  // 이미 확정에 쓴 링크인가 — 같은 메일 버튼을 두 번 누른 사람에게 '만료'라고 답하지 않으려고 본다.
  linkUsed(linkHash: string): Promise<boolean>;
  bumpAttempt(id: string, max: number): Promise<number | null>;
  consume(id: string, via: ConfirmVia): Promise<boolean>;
}

export type Lookup = "none" | "exists" | "blacklisted" | "error";

export interface Deps {
  store: Store;
  // link 가 "" 이면 코드만 싣는다(링크 토큰을 저장하지 못한 경우).
  sendCode(email: string, lang: Lang, code: string, link: string): Promise<boolean>;
  lookupContact(email: string): Promise<Lookup>;
  // sinceIso 뒤에 이 주소로 보낸 메일이 되돌아왔나(없는 주소·차단). 조회 실패는 false — 멀쩡한 신청을 막지 않는다.
  mailBounced(email: string, sinceIso: string): Promise<boolean>;
  // clauseWatch — 조항 알림 시범 칸에서 확정했을 때만 조항 키(예: eu-gmp/annex1/9-30), 아니면 "".
  upsertContact(email: string, lang: Lang, signupPath: string, nowIso: string, clauseWatch: string): Promise<boolean>;
  hasList(lang: Lang): boolean;
  verifyHuman(token: string, ip: string): Promise<boolean>; // 키가 없으면 true(건너뜀)
  confirmUrl(lang: Lang, token: string): string; // 사이트 확정 화면 주소(토큰 포함)
  now(): number;
  pepper: string;
  dailyCap: number;
}

export interface Result {
  status: number;
  body: Record<string, unknown>;
}

const EMAIL_RE = /^[^\s@]{1,64}@[^\s@]{1,255}\.[^\s@]{2,}$/;
const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
export const LINK_TOKEN_RE = /^[A-Za-z0-9_-]{43}$/; // 32바이트 base64url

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

// [조항 알림 시범 2026-12-22] 조항 알림 칸(slot 'clause-watch')에서 확정한 신청이면, 가입 경로
// /clauses/<기관>/<문서>/<조항>/ (또는 /en/…)에서 조항 키를 뽑아 Brevo 속성 CLAUSE_WATCH 로 싣는다.
// 다른 칸·다른 경로면 "" — 속성을 건드리지 않는다(덮어쓰기라 다른 칸 신청이 앞 조항을 지우지 않게).
const CLAUSE_PATH = /^(?:\/en)?\/clauses\/([a-z0-9-]+\/[a-z0-9-]+\/[a-z0-9-]+)\/$/;
export function clauseWatchKey(slot: unknown, path: unknown): string {
  if (slot !== "clause-watch") return "";
  const m = CLAUSE_PATH.exec(String(path ?? ""));
  return m ? m[1] : "";
}

// 구독 칸 이름 — 짧은 소문자 키만. 아니면 null(모름).
export function sanitizeSlot(v: unknown): string | null {
  const s = String(v ?? "").trim().toLowerCase();
  return /^[a-z0-9-]{1,24}$/.test(s) ? s : null;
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

function b64url(bytes: Uint8Array): string {
  let s = "";
  for (const b of bytes) s += String.fromCharCode(b);
  return btoa(s).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

function fromB64url(s: string): Uint8Array {
  const b = atob(s.replace(/-/g, "+").replace(/_/g, "/") + "===".slice((s.length + 3) % 4));
  return Uint8Array.from(b, (c) => c.charCodeAt(0));
}

// 메일 확정 링크 토큰 — 32바이트 난수(추측 불가). 저장은 HMAC 뿐이다.
export function randomLinkToken(): string {
  const buf = new Uint8Array(32);
  crypto.getRandomValues(buf);
  return b64url(buf);
}

export function linkHash(pepper: string, token: string): Promise<string> {
  return hmacHex(pepper, "l:" + token);
}

// 이메일 암호화 — 링크 확정·다른 화면에서의 코드 확정은 요청자가 이메일을 다시 보내지 않으므로,
// Brevo 등록에 쓸 주소를 행에 암호문으로 둔다. 키는 pepper 에서 파생(DB 만 새어도 풀리지 않는다).
async function sealKey(pepper: string): Promise<CryptoKey> {
  const raw = new Uint8Array(await crypto.subtle.sign(
    "HMAC",
    await crypto.subtle.importKey("raw", new TextEncoder().encode(pepper), { name: "HMAC", hash: "SHA-256" }, false, ["sign"]),
    new TextEncoder().encode("grm-subscribe-email-seal-v1"),
  ));
  return crypto.subtle.importKey("raw", raw, { name: "AES-GCM" }, false, ["encrypt", "decrypt"]);
}

export async function sealEmail(pepper: string, email: string): Promise<string> {
  const iv = new Uint8Array(12);
  crypto.getRandomValues(iv);
  const ct = new Uint8Array(await crypto.subtle.encrypt({ name: "AES-GCM", iv }, await sealKey(pepper), new TextEncoder().encode(email)));
  const all = new Uint8Array(iv.length + ct.length);
  all.set(iv);
  all.set(ct, iv.length);
  return "v1." + b64url(all);
}

export async function openEmail(pepper: string, sealed: string | null | undefined): Promise<string | null> {
  if (!sealed || !sealed.startsWith("v1.")) return null;
  try {
    const all = fromB64url(sealed.slice(3));
    const pt = await crypto.subtle.decrypt({ name: "AES-GCM", iv: all.slice(0, 12) }, await sealKey(pepper), all.slice(12));
    return new TextDecoder().decode(pt);
  } catch (_) {
    return null;
  }
}

function escHtml(v: string): string {
  return v.replace(/&/g, "&amp;").replace(/"/g, "&quot;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}

// 확인 메일 — 링크가 있으면 '구독 확정' 버튼이 먼저, 코드는 그 아래(가입한 화면에 넣어도 된다). 24시간 유효.
// link 가 "" 이면 코드만 싣는다.
export function mailParts(lang: Lang, code: string, link: string): { subject: string; html: string; text: string } {
  const btn = (label: string) =>
    `<p style="margin:20px 0"><a href="${escHtml(link)}" style="display:inline-block;padding:12px 22px;background:#B9542F;color:#ffffff;border-radius:6px;font-weight:700;text-decoration:none">${label}</a></p>`;
  const codeHtml = `<p style="font-size:28px;font-weight:700;letter-spacing:4px">${code}</p>`;
  if (lang === "en") {
    const tail = "Valid for 24 hours. If you didn't ask for this, ignore this email — you will not be subscribed.";
    const what = "Every Monday: what changed in GMP and what inspectors cited.";
    return {
      subject: `Confirm your GRM subscription: GMP clauses and what inspectors cited — code ${code}`,
      text: (link
        ? `Open this link and press the button to confirm:\n${link}\n\n${what}\n\nOr enter this code on the page: ${code}\n\n`
        : `Enter this code on the page where you signed up: ${code}\n\n${what}\n\n`) + tail,
      html: (link
        ? `<p>Click the button to confirm.</p>${btn("Confirm subscription")}<p>${what}</p><p>Or enter this code on the page:</p>`
        : `<p>Enter this code on the page where you signed up:</p>`) + `${codeHtml}${link ? "" : `<p>${what}</p>`}<p>${tail}</p>`,
    };
  }
  const tail = "24시간 동안 유효합니다. 요청하지 않으셨다면 이 메일은 무시해 주세요. 확인하지 않으면 구독되지 않습니다.";
  return {
    subject: `GRM 주간 브리프 구독 확인 — 코드 ${code}`,
    text: (link
      ? `아래 링크를 열고 버튼을 누르면 구독이 확정됩니다.\n${link}\n\n가입한 화면에 코드를 입력해도 됩니다: ${code}\n\n`
      : `가입한 화면에 이 코드를 입력해 주세요: ${code}\n\n`) + tail,
    html: (link
      ? `<p>아래 버튼을 누르면 구독이 확정됩니다.</p>${btn("구독 확정")}<p>가입한 화면에 코드를 입력해도 됩니다.</p>`
      : `<p>가입한 화면에 이 코드를 입력해 주세요.</p>`) + `${codeHtml}<p>${tail}</p>`,
  };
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
  slot?: unknown;
  ip: string;
}

export async function handleRequest(deps: Deps, input: RequestInput): Promise<Result> {
  const email = normalizeEmail(input.email);
  if (!isValidEmail(email)) return err(400, "bad_email");
  // 함정 칸이 채워졌으면 봇이다 — 성공처럼 답하고 아무것도 하지 않는다(pid 도 진짜처럼 생긴 빈 값).
  if (String(input.hp ?? "").trim() !== "") return ok({ status: "sent", pid: crypto.randomUUID() });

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
  if (found === "blacklisted") return ok({ status: "sent", pid: crypto.randomUUID() });

  const code = randomCode();
  const token = randomLinkToken();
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
    link_hash: await linkHash(deps.pepper, token),
    email_enc: await sealEmail(deps.pepper, email),
    slot: sanitizeSlot(input.slot),
  });
  if (!stored) return err(500, "store_failed");
  // 새 열 없이 저장됐으면(190 적용 전) 링크는 확정할 수 없으니 메일에 싣지 않는다 — 코드만.
  const link = stored === true ? deps.confirmUrl(lang, token) : "";
  if (!(await deps.sendCode(email, lang, code, link))) {
    await deps.store.remove(id);
    return err(502, "mail_failed");
  }
  return ok({ status: "sent", pid: id });
}

// 확정의 마지막 단계(코드·링크 공통) — 수신거부 보존, 등록 먼저·소진 나중.
async function settle(deps: Deps, ch: Challenge, email: string, via: ConfirmVia): Promise<Result> {
  const found = await deps.lookupContact(email);
  if (found === "error") return err(502, "brevo_request_failed");
  // 되살리지 않는다 — 코드는 소진시키고 상태만 알린다.
  if (found === "blacklisted") {
    await deps.store.consume(ch.id, via);
    return ok({ status: "blocked_unsubscribed" });
  }
  // 등록을 먼저, 코드 소진은 나중 — 등록이 실패하면 같은 코드로 다시 시도할 수 있다(등록은 멱등).
  const watch = clauseWatchKey(ch.slot, ch.signup_path);
  if (!(await deps.upsertContact(email, ch.lang, ch.signup_path || "/", new Date(deps.now()).toISOString(), watch))) {
    return err(502, "brevo_request_failed");
  }
  await deps.store.consume(ch.id, via);
  return ok({ status: "subscribed" });
}

export interface ConfirmInput {
  email?: unknown;
  pid?: unknown; // 요청 응답의 pid — 다른 화면·재방문에서 이메일 없이 코드를 넣을 때
  code: unknown;
}

export async function handleConfirm(deps: Deps, input: ConfirmInput): Promise<Result> {
  const pid = String(input.pid ?? "").trim().toLowerCase();
  const rawEmail = normalizeEmail(input.email);
  const hasEmail = rawEmail !== "";
  if (!pid && !hasEmail) return err(400, "bad_email");
  if (hasEmail && !isValidEmail(rawEmail)) return err(400, "bad_email");
  if (pid && !UUID_RE.test(pid)) return err(400, "expired");
  const code = String(input.code ?? "").trim();
  if (!/^\d{6}$/.test(code)) return err(400, "invalid_code");

  const emailHash = hasEmail ? await hmacHex(deps.pepper, "e:" + rawEmail) : "";
  const ch = pid ? await deps.store.pendingById(pid) : await deps.store.latestPending(emailHash);
  if (!ch || Date.parse(ch.expires_at) <= deps.now()) return err(400, "expired");
  // pid 와 이메일이 함께 오면 같은 사람의 요청이어야 한다.
  if (pid && hasEmail && !timingSafeEqual(emailHash, ch.email_hash)) return err(400, "expired");

  const attempts = await deps.store.bumpAttempt(ch.id, MAX_ATTEMPTS);
  if (attempts === null) return err(429, "too_many_attempts");

  const given = await hmacHex(deps.pepper, `c:${ch.id}:${code}`);
  if (!timingSafeEqual(given, ch.code_hash)) {
    return err(400, "invalid_code", { remaining: Math.max(MAX_ATTEMPTS - attempts, 0) });
  }

  const email = (await openEmail(deps.pepper, ch.email_enc)) || (hasEmail ? rawEmail : null);
  if (!email) return err(400, "expired");
  return settle(deps, ch, email, "code");
}

// [반송 안내 2026-12-22] 없는 주소를 넣어도 화면은 "보냈습니다"로 끝나 신청자가 오타를 알 길이 없었다.
// 요청 번호(pid)로만 답한다 — 이메일을 받지 않으므로 남의 주소가 있는지 알아내는 데 쓸 수 없다.
// 모르는 pid·지난 pid·수신거부 주소에 준 빈 pid 는 모두 같은 답(false)이다.
export async function handleStatus(deps: Deps, input: { pid: unknown }): Promise<Result> {
  const no = ok({ bounced: false });
  const pid = String(input.pid ?? "").trim().toLowerCase();
  if (!UUID_RE.test(pid)) return no;
  const ch = await deps.store.pendingById(pid);
  if (!ch || deps.now() - Date.parse(ch.created_at) > BOUNCE_WINDOW_MS) return no;
  const email = await openEmail(deps.pepper, ch.email_enc);
  if (!email) return no;
  return ok({ bounced: await deps.mailBounced(email, ch.created_at) });
}

export interface ConfirmLinkInput {
  token: unknown;
}

// 메일의 '구독 확정' 링크 — 사이트 확정 화면에서 사람이 버튼을 눌러야 이 요청(POST)이 온다.
// 링크를 여는 것(GET)만으로는 아무 일도 없다(route 가 POST 외에는 405).
export async function handleConfirmLink(deps: Deps, input: ConfirmLinkInput): Promise<Result> {
  const token = String(input.token ?? "").trim();
  if (!LINK_TOKEN_RE.test(token)) return err(400, "expired");
  const h = await linkHash(deps.pepper, token);
  const ch = await deps.store.pendingByLinkHash(h);
  // [2026-12-25] 이미 쓴 링크는 만료와 다르게 답한다(다시 신청하라고 돌려보내지 않게). 32바이트 토큰을 가진 사람에게만
  // 알려 주는 답이고, 등록·메일 발송은 일어나지 않는다.
  if (!ch && (await deps.store.linkUsed(h))) return ok({ status: "already" });
  if (!ch || Date.parse(ch.expires_at) <= deps.now()) return err(400, "expired");
  const email = await openEmail(deps.pepper, ch.email_enc);
  if (!email) return err(400, "expired");
  return settle(deps, ch, email, "link");
}

// 요청 한 건의 갈래 — 메서드·동작 이름만 보고 나눈다(index.ts 는 CORS 사전 요청만 따로 받는다).
export async function route(deps: Deps, method: string, body: Record<string, unknown>, ip: string): Promise<Result> {
  if (method !== "POST") return err(405, "method_not_allowed");
  const action = String(body.action || "");
  if (action === "request") {
    return handleRequest(deps, {
      email: body.email,
      lang: body.lang,
      path: body.path,
      hp: body.hp,
      token: body.token,
      slot: body.slot,
      ip,
    });
  }
  if (action === "confirm") return handleConfirm(deps, { email: body.email, pid: body.pid, code: body.code });
  if (action === "confirm_link") return handleConfirmLink(deps, { token: body.token });
  if (action === "status") return handleStatus(deps, { pid: body.pid });
  return err(400, "bad_request");
}
