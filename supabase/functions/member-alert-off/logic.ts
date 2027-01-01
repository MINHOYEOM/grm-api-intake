// 회원 알림 메일 끄기의 열쇠(순수). 열쇠 = base64url(HMAC-SHA256(비밀값, "member-alert-off:" + 회원 번호)) — 서명뿐이다.
// 회원 번호·이메일은 열쇠에 들어 있지 않다(주소에 드러나지 않는다). 함수가 알림 설정 줄마다 서명을 다시 만들어 맞는 회원을 찾는다.
// 발송 작업(member_alert_service.off_token)이 같은 규칙으로 만든다. 기한이 없다 — 메일 하단의 끄기는 언제 눌러도 된다.
// 열쇠로 할 수 있는 일은 그 회원의 알림 메일을 끄는 것 하나뿐이다(켜기·읽기 없음).

const TOKEN = /^[A-Za-z0-9_-]{43}$/;

function b64url(bytes: ArrayBuffer): string {
  let s = "";
  for (const b of new Uint8Array(bytes)) s += String.fromCharCode(b);
  return btoa(s).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

async function keyOf(secret: string): Promise<CryptoKey> {
  return await crypto.subtle.importKey("raw", new TextEncoder().encode(secret), { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
}

async function signWith(key: CryptoKey, uid: string): Promise<string> {
  return b64url(await crypto.subtle.sign("HMAC", key, new TextEncoder().encode("member-alert-off:" + uid)));
}

export async function sign(secret: string, uid: string): Promise<string> {
  return await signWith(await keyOf(secret), uid);
}

function same(a: string, b: string): boolean {
  if (a.length !== b.length) return false;
  let d = 0;
  for (let i = 0; i < a.length; i++) d |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return d === 0;
}

export function wellFormed(token: unknown): token is string {
  return typeof token === "string" && TOKEN.test(token);
}

// 맞는 열쇠면 그 회원 번호, 아니면 "". uids = 알림 설정 줄이 있는 회원들.
export async function find(secret: string, token: unknown, uids: string[]): Promise<string> {
  if (!secret || !wellFormed(token)) return "";
  const key = await keyOf(secret);
  let hit = "";
  for (const uid of uids) {
    if (same(await signWith(key, String(uid).toLowerCase()), token) && !hit) hit = String(uid).toLowerCase();
  }
  return hit;
}

// 열쇠를 어디서 받는가: 화면은 JSON {t}, 메일 앱의 한 번 누르기(RFC 8058)는 주소의 ?t= 와 본문 List-Unsubscribe=One-Click.
export function tokenOf(url: string, body: Record<string, unknown>): string {
  const t = body && typeof body.t === "string" ? body.t : "";
  if (t) return t;
  try { return new URL(url).searchParams.get("t") || ""; } catch (_) { return ""; }
}
