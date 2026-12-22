// 회원 옵트인 등록에 싣는 Brevo 속성 — 순수 규칙(logic_test.ts).
//
// 발송 가드(web/newsletter.py is_suspect_contact)는 SIGNUP_PATH 가 빈 신규 가입을 구독 폭탄으로 보고 격리한다.
// 그래서 회원 경로도 SIGNUP_PATH·SIGNUP_LANG 를 남기고, 이 값이 빠진 채로는 새 연락처를 등록하지 않는다.

type Attrs = Record<string, string>;

const filled = (v: unknown) => String(v ?? "").trim() !== "";

// 시도 순서: ① 전체(동의 근거 포함) → ② 가입 경로만. Brevo 는 없는 속성이 섞이면 전체를 400 으로 거절한다.
// 구독 폼으로 먼저 들어온 연락처의 실제 가입 페이지·언어는 덮어쓰지 않는다.
export function attributeAttempts(
  existing: Record<string, unknown> | null | undefined,
  v: { source: string; at: string; ver: string; lang: "ko" | "en" },
): Attrs[] {
  const base: Attrs = {};
  if (!filled(existing?.SIGNUP_PATH)) base.SIGNUP_PATH = `/member/${v.source}/`;
  if (!filled(existing?.SIGNUP_LANG)) base.SIGNUP_LANG = v.lang;
  return [{ ...base, SOURCE: v.source, CONSENT_AT: v.at, CONSENT_VER: v.ver }, base];
}

// 400 일 때만 다음 묶음으로 다시 시도한다. attrs = 동의 근거까지 남았는가.
export async function registerWithFallback<T extends { status: number }>(
  attempts: Attrs[],
  create: (attributes: Attrs) => Promise<T>,
): Promise<{ res: T; attrs: boolean }> {
  let res = await create(attempts[0]);
  let i = 0;
  while (res.status === 400 && i + 1 < attempts.length) res = await create(attempts[++i]);
  return { res, attrs: i === 0 };
}
