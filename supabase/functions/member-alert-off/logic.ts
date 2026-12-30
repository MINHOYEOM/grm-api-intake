// 회원 알림 메일 끄기의 열쇠(순수). 열쇠 = "<회원 번호>.<서명>", 서명 = base64url(HMAC-SHA256(비밀값, "member-alert-off:" + 회원 번호)).
// 발송 작업(member_alert_service.off_token)이 같은 규칙으로 만든다. 기한이 없다 — 메일 하단의 끄기는 언제 눌러도 된다.
// 열쇠로 할 수 있는 일은 그 회원의 알림 메일을 끄는 것 하나뿐이다(켜기·읽기 없음).

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;

function b64url(bytes: ArrayBuffer): string {
  let s = "";
  for (const b of new Uint8Array(bytes)) s += String.fromCharCode(b);
  return btoa(s).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

export async function sign(secret: string, uid: string): Promise<string> {
  const key = await crypto.subtle.importKey("raw", new TextEncoder().encode(secret), { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  return b64url(await crypto.subtle.sign("HMAC", key, new TextEncoder().encode("member-alert-off:" + uid)));
}

function same(a: string, b: string): boolean {
  if (a.length !== b.length) return false;
  let d = 0;
  for (let i = 0; i < a.length; i++) d |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return d === 0;
}

// 맞는 열쇠면 회원 번호, 아니면 "".
export async function verify(secret: string, token: string): Promise<string> {
  if (!secret || typeof token !== "string" || token.length > 200) return "";
  const i = token.indexOf(".");
  const uid = token.slice(0, i).toLowerCase(), sig = token.slice(i + 1);
  if (i < 0 || !UUID.test(uid) || !sig) return "";
  return same(await sign(secret, uid), sig) ? uid : "";
}

// 열쇠를 어디서 받는가: 화면은 JSON {t}, 메일 앱의 한 번 누르기(RFC 8058)는 주소의 ?t= 와 본문 List-Unsubscribe=One-Click.
export function tokenOf(url: string, body: Record<string, unknown>): string {
  const t = body && typeof body.t === "string" ? body.t : "";
  if (t) return t;
  try { return new URL(url).searchParams.get("t") || ""; } catch (_) { return ""; }
}
