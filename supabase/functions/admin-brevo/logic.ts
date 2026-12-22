// 구독자 명단 합치기·세기 — 순수 규칙(logic_test.ts). Brevo 호출은 index.ts 가 한다.

export type Lang = "ko" | "en";
type Row = Record<string, unknown>;

export interface Person {
  id: unknown;
  email: string;
  createdAt: unknown;
  modifiedAt: unknown;
  emailBlacklisted: boolean;
  lists: Lang[];
  quarantined: boolean | null; // null = 격리 리스트를 읽지 못했다
  suspect: boolean; // 격리 판정에 걸린다 — 풀어도 다음 스윕이 다시 격리한다
}

export const PAGE = 500;
export const MAX_PAGES = 40; // 2만 명

export function cleanEmail(value: unknown): string {
  return String(value || "").trim().toLowerCase();
}

// 격리 판정 — web/newsletter.py is_suspect_contact 와 같은 규칙(시험이 두 구현을 같은 사례로 대조한다).
const SIGNUP_PATH_SINCE = Date.parse("2026-11-10T00:00:00Z");
const CONSENT_SKEW_MS = 10 * 60 * 1000;

export function isSuspect(r: Row): boolean {
  const a = (r.attributes || {}) as Row;
  const text = (k: string) => String(a[k] ?? "").trim();
  const created = Date.parse(String(r.createdAt || ""));
  if (text("SIGNUP_PATH") || !(created >= SIGNUP_PATH_SINCE)) return false;
  const at = text("CONSENT_AT");
  const member = ["signup-optin", "login-nudge"].includes(String(a.SOURCE)) &&
    /^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z$/.test(at) &&
    !text("DOUBLE_OPT-IN") && Date.parse(at) >= created - CONSENT_SKEW_MS;
  return !member;
}

// 리스트 하나를 끝까지 읽는다. 실패나 상한 초과는 null — 일부만 읽은 명단을 전체처럼 쓰지 않는다.
export async function readAll(page: (offset: number) => Promise<Row[] | null>): Promise<Row[] | null> {
  const out: Row[] = [];
  for (let i = 0; i < MAX_PAGES; i++) {
    const rows = await page(i * PAGE);
    if (!rows) return null;
    out.push(...rows);
    if (rows.length < PAGE) return out;
  }
  return null;
}

// 국문·영문 리스트를 사람 기준으로 합친다(두 리스트에 있으면 한 줄). 최근 가입 순.
export function mergePeople(ko: Row[], en: Row[], quarantined: Set<string> | null): Person[] {
  const by = new Map<string, Person>();
  for (const [lang, rows] of [["ko", ko], ["en", en]] as [Lang, Row[]][]) {
    for (const r of rows) {
      const email = cleanEmail(r.email);
      if (!email) continue;
      const p = by.get(email);
      if (p) {
        if (!p.lists.includes(lang)) p.lists.push(lang);
        continue;
      }
      by.set(email, {
        id: r.id,
        email,
        createdAt: r.createdAt,
        modifiedAt: r.modifiedAt,
        emailBlacklisted: r.emailBlacklisted === true,
        lists: [lang],
        quarantined: quarantined ? quarantined.has(email) : null,
        suspect: isSuspect(r),
      });
    }
  }
  const at = (p: Person) => Date.parse(String(p.createdAt || "")) || 0;
  return [...by.values()].sort((a, b) => at(b) - at(a));
}

export const receives = (p: Person) => !p.emailBlacklisted && !p.quarantined;

// 받는 사람 = 격리·수신거부를 뺀 사람. ko·en 은 언어별 받는 사람이라 both 만큼 겹친다(receiving = ko + en − both).
export function countPeople(people: Person[]) {
  const r = people.filter(receives);
  const ko = r.filter((p) => p.lists.includes("ko")).length;
  const en = r.filter((p) => p.lists.includes("en")).length;
  return {
    receiving: r.length,
    ko,
    en,
    both: ko + en - r.length,
    quarantined: people.some((p) => p.quarantined === null) ? null : people.filter((p) => p.quarantined).length,
    blacklisted: people.filter((p) => p.emailBlacklisted && !p.quarantined).length,
    people: people.length,
  };
}

// 운영자가 명단에 직접 추가한 사람의 속성(시도 순서: 전체 → 가입 경로만). SIGNUP_PATH 가 없으면 다음 스윕이 격리한다.
// 이미 있는 연락처의 가입 경로·언어·동의 기록은 덮어쓰지 않는다. CONSENT_AT 은 운영자가 추가한 시각이다.
export function adminAddAttempts(existing: Row | null | undefined, at: string): Record<string, string>[] {
  const missing = (k: string) => !String(existing?.[k] ?? "").trim();
  const base: Record<string, string> = {};
  if (missing("SIGNUP_PATH")) base.SIGNUP_PATH = "/admin/";
  if (missing("SIGNUP_LANG")) base.SIGNUP_LANG = "ko"; // 추가는 국문 리스트에 된다
  const record: Record<string, string> = missing("SOURCE") && missing("CONSENT_AT") ? { SOURCE: "admin-add", CONSENT_AT: at } : {};
  return [{ ...base, ...record }, base];
}

// 제거할 리스트. 요청에 없으면(옛 화면) 국문만, 모르는 값이 섞이면 null.
export function removeTargets(value: unknown): Lang[] | null {
  if (value === undefined) return ["ko"];
  if (!Array.isArray(value) || !value.length || value.some((v) => v !== "ko" && v !== "en")) return null;
  return [...new Set(value as Lang[])];
}
