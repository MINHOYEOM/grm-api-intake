// Brevo 연락처 등록 재시도 — newsletter-optin·admin-brevo 가 함께 쓴다.
type Attrs = Record<string, string>;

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
