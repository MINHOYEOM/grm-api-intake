import {
  audit,
  clampNumber,
  envAny,
  jsonResponse,
  optionsResponse,
  readJsonBody,
  requireAdmin,
} from "../_shared/admin.ts";
import { registerWithFallback } from "../_shared/brevo_register.ts";
import { adminAddAttempts, cleanEmail, countPeople, isSuspect, mergePeople, PAGE, readAll, receives, removeTargets } from "./logic.ts";

function apiKey(): string {
  return envAny(["BREVO_API_KEY", "NEWSLETTER_API_KEY"]);
}

function listId(): string {
  return envAny(["BREVO_LIST_ID", "GRM_NEWSLETTER_LIST_ID"]);
}

// 영문 리스트(선택값). 비었거나 국문과 같으면 "" — 국문만 본다.
function listIdEn(): string {
  const id = envAny(["GRM_NEWSLETTER_LIST_ID_EN"]);
  return id === listId() ? "" : id;
}

function brevoHeaders(): HeadersInit {
  return {
    "Accept": "application/json",
    "Content-Type": "application/json",
    "api-key": apiKey(),
  };
}

async function brevo(path: string, init: RequestInit = {}) {
  if (!apiKey()) return { ok: false, status: 500, payload: { error: "brevo_not_configured" } };
  let res: Response;
  let text: string;
  try {
    res = await fetch(`https://api.brevo.com/v3${path}`, {
      ...init,
      // Brevo 가 멈춰 있으면 화면이 40초를 기다렸다. 조회는 8초, 바꾸는 요청은 20초까지만 기다린다.
      signal: AbortSignal.timeout(!init.method || init.method === "GET" ? 8000 : 20000),
      headers: {
        ...brevoHeaders(),
        ...(init.headers || {}),
      },
    });
    text = await res.text();
  } catch (_) {
    return { ok: false, status: 504, payload: { error: "brevo_request_failed" } };
  }
  let payload: unknown = {};
  if (text) {
    try {
      payload = JSON.parse(text);
    } catch (_) {
      payload = { raw: text.slice(0, 1600) };
    }
  }
  return { ok: res.ok, status: res.status, payload };
}

// ── 구독자 명단 ────────────────────────────────────────────────────────────
// 격리 리스트 이름은 web/newsletter.py QUARANTINE_LIST_NAME 과 같다(시험이 묶는다).
const QUARANTINE_LIST_NAME = "GRM 격리(가짜가입)";

function listContacts(id: string) {
  return readAll(async (offset) => {
    const res = await brevo(`/contacts/lists/${encodeURIComponent(id)}/contacts?limit=${PAGE}&offset=${offset}`);
    if (!res.ok) return null;
    return ((res.payload as Record<string, unknown>).contacts || []) as Array<Record<string, unknown>>;
  });
}

// 격리 리스트 id. 리스트가 없으면 "", 조회 실패는 null.
async function quarantineListId(): Promise<string | null> {
  for (let offset = 0; offset < 1000; offset += 50) {
    const res = await brevo(`/contacts/lists?limit=50&offset=${offset}`);
    if (!res.ok) return null;
    const lists = ((res.payload as Record<string, unknown>).lists || []) as Array<Record<string, unknown>>;
    const hit = lists.find((l) => l.name === QUARANTINE_LIST_NAME);
    if (hit) return String(hit.id);
    if (lists.length < 50) return "";
  }
  return null;
}

// 격리된 주소. 격리 리스트가 아예 없으면 빈 집합, 조회 실패는 null(0명으로 읽히지 않게).
async function quarantinedEmails(): Promise<Set<string> | null> {
  const id = await quarantineListId();
  if (!id) return id === null ? null : new Set();
  const rows = await listContacts(id);
  return rows && new Set(rows.map((r) => cleanEmail(r.email)));
}

// 국문·영문을 합친 명단. 국문을 못 읽으면 null, 영문·격리 실패는 상태로 알린다.
async function loadPeople() {
  const enId = listIdEn();
  const [ko, en, quarantined] = await Promise.all([
    listContacts(listId()),
    enId ? listContacts(enId) : Promise.resolve([]),
    quarantinedEmails(),
  ]);
  if (!ko) return null;
  return {
    people: mergePeople(ko, en || [], quarantined),
    en_status: !enId ? "not_configured" : en ? "ok" : "failed",
    quarantine_status: quarantined ? "ok" : "failed",
  };
}

// ── 회원 ∩ 구독자 대조(숫자만) ─────────────────────────────────────────────
// 두 명단(auth 회원·Brevo 리스트)을 서버에서만 대조하고 **개수만** 돌려준다 — 이메일은 응답·로그·감사
// 기록 어디에도 남기지 않는다. 버튼을 눌렀을 때만 호출되고(자동 폴링 없음), 결과는 10분간 인스턴스
// 메모리에 캐시해 Brevo API 호출을 아낀다. 상한(페이지 수)을 넘으면 truncated 로 알린다.
const OVERLAP_TTL_MS = 10 * 60 * 1000;
const OVERLAP_MAX_PAGES = 20; // 회원 1000건×20 = 2만 명
let overlapCache: { at: number; body: Record<string, unknown> } | null = null;

async function memberOverlap(ctx: { supabase: any }) {
  if (overlapCache && Date.now() - overlapCache.at < OVERLAP_TTL_MS) {
    return { ...overlapCache.body, cached: true };
  }
  let truncated = false;
  // 구독자 = 관리 화면 칸과 같은 '받는 사람'(격리·수신거부 제외, 국문·영문 중복 1회).
  const loaded = await loadPeople();
  if (!loaded || loaded.en_status === "failed" || loaded.quarantine_status === "failed") {
    return { error: "brevo_request_failed" };
  }
  const subs = new Set(loaded.people.filter(receives).map((p) => p.email));
  const { data: adminRows } = await ctx.supabase.from("admin_user").select("email").is("revoked_at", null);
  const admins = new Set(((adminRows || []) as Array<Record<string, unknown>>).map((a) => cleanEmail(a.email)));
  let members = 0;
  let overlap = 0;
  for (let page = 1; page <= OVERLAP_MAX_PAGES; page++) {
    const { data, error } = await ctx.supabase.auth.admin.listUsers({ page, perPage: 1000 });
    if (error) return { error: "auth_list_failed" };
    const users = (data?.users || []) as Array<Record<string, unknown>>;
    for (const u of users) {
      const e = cleanEmail(u.email);
      if (!e || admins.has(e)) continue;
      members++;
      if (subs.has(e)) overlap++;
    }
    if (users.length < 1000) break;
    if (page === OVERLAP_MAX_PAGES) truncated = true;
  }
  const body = {
    ok: true,
    members,
    subscribers: subs.size,
    overlap,
    member_only: members - overlap,
    truncated,
    computed_at: new Date().toISOString(),
  };
  overlapCache = { at: Date.now(), body };
  return { ...body, cached: false };
}

Deno.serve(async (req: Request) => {
  if (req.method === "OPTIONS") return optionsResponse();
  const ctx = await requireAdmin(req);
  if ("error" in ctx) return ctx.error;

  const url = new URL(req.url);
  const action = url.searchParams.get("action") || "subscribers";
  const limit = clampNumber(url.searchParams.get("limit"), 50, 1, 500);
  const offset = clampNumber(url.searchParams.get("offset"), 0, 0, 100000);

  if (req.method === "GET") {
    if (!apiKey()) return jsonResponse({ error: "brevo_not_configured" }, 500);
    if (action === "health") {
      if (!listId()) {
        return jsonResponse({
          ok: false,
          configured: true,
          list_configured: false,
          error: "brevo_list_not_configured",
        }, 500);
      }
      const [list, contacts, campaigns] = await Promise.all([
        brevo(`/contacts/lists/${encodeURIComponent(listId())}`),
        brevo(`/contacts/lists/${encodeURIComponent(listId())}/contacts?limit=1&offset=0`),
        brevo(`/emailCampaigns?type=classic&limit=5&offset=0&sort=desc`),
      ]);
      return jsonResponse({
        ok: list.ok && contacts.ok && campaigns.ok,
        configured: true,
        list_configured: true,
        list_id: listId(),
        list: list.payload,
        contacts: contacts.payload,
        campaigns: campaigns.payload,
        statuses: {
          list: list.status,
          contacts: contacts.status,
          campaigns: campaigns.status,
        },
      }, list.ok && contacts.ok && campaigns.ok ? 200 : 502);
    }
    if (action === "subscribers") {
      if (!listId()) return jsonResponse({ error: "brevo_list_not_configured" }, 500);
      const loaded = await loadPeople();
      if (!loaded) return jsonResponse({ error: "brevo_request_failed" }, 502);
      const { people, ...status } = loaded;
      return jsonResponse({ contacts: people, count: people.length, counts: countPeople(people), ...status });
    }
    if (action === "member_overlap") {
      if (!listId()) return jsonResponse({ error: "brevo_list_not_configured" }, 500);
      const out = await memberOverlap(ctx);
      if ("error" in out) return jsonResponse(out, 502);
      await audit(ctx, "brevo.member_overlap", { cached: out.cached }); // 숫자 조회 사실만(이메일 없음)
      return jsonResponse(out);
    }
    if (action === "campaigns") {
      const res = await brevo(`/emailCampaigns?type=classic&limit=${Math.min(limit, 100)}&offset=${offset}&sort=desc`);
      if (!res.ok) return jsonResponse({ error: "brevo_request_failed", status: res.status, details: res.payload }, 502);
      return jsonResponse(res.payload);
    }
    if (action === "summary") {
      if (!listId()) return jsonResponse({ error: "brevo_list_not_configured" }, 500);
      const [contacts, campaigns] = await Promise.all([
        brevo(`/contacts/lists/${encodeURIComponent(listId())}/contacts?limit=1&offset=0`),
        brevo(`/emailCampaigns?type=classic&limit=5&offset=0&sort=desc`),
      ]);
      return jsonResponse({ ok: contacts.ok && campaigns.ok, contacts: contacts.payload, campaigns: campaigns.payload });
    }
    return jsonResponse({ error: "unknown_action" }, 400);
  }

  if (req.method !== "POST") return jsonResponse({ error: "method_not_allowed" }, 405);
  if (!apiKey()) return jsonResponse({ error: "brevo_not_configured" }, 500);
  if (!listId()) return jsonResponse({ error: "brevo_list_not_configured" }, 500);

  const body = await readJsonBody(req);
  const postAction = String(body.action || "").trim();
  const email = cleanEmail(body.email);
  if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) {
    return jsonResponse({ error: "invalid_email" }, 400);
  }

  if (postAction === "subscribe") {
    const existing = await brevo(`/contacts/${encodeURIComponent(email)}`);
    if (!existing.ok && existing.status !== 404) return jsonResponse({ error: "brevo_request_failed" }, 502);
    const known = (existing.payload as Record<string, unknown>).attributes as Record<string, unknown> | undefined;
    const { res } = await registerWithFallback(adminAddAttempts(known, new Date().toISOString()), (attributes) =>
      brevo("/contacts", {
        method: "POST",
        body: JSON.stringify({ email, listIds: [Number(listId())], updateEnabled: true, attributes }),
      }));
    await audit(ctx, "brevo.subscribe", { status: res.status }, "brevo.contact", email);
    if (!res.ok) return jsonResponse({ error: "brevo_request_failed", status: res.status, details: res.payload }, 502);
    return jsonResponse({ ok: true, contact: res.payload });
  }

  // 격리 리스트에서만 뺀다(국문·영문 구독 리스트는 그대로). 판정에 걸리는 사람은 다음 스윕이 다시 격리하므로 거절한다.
  if (postAction === "release_quarantine") {
    const [qid, contact] = await Promise.all([quarantineListId(), brevo(`/contacts/${encodeURIComponent(email)}`)]);
    if (!qid || !contact.ok) return jsonResponse({ error: "brevo_request_failed" }, 502);
    if (isSuspect(contact.payload as Record<string, unknown>)) return jsonResponse({ error: "would_be_requarantined" }, 409);
    const res = await brevo(`/contacts/lists/${encodeURIComponent(qid)}/contacts/remove`, {
      method: "POST",
      body: JSON.stringify({ emails: [email] }),
    });
    await audit(ctx, "brevo.release_quarantine", { status: res.status }, "brevo.contact", email);
    if (!res.ok) return jsonResponse({ error: "brevo_request_failed", status: res.status, details: res.payload }, 502);
    return jsonResponse({ ok: true });
  }

  if (postAction === "remove_from_list") {
    const targets = removeTargets(body.lists);
    if (!targets || (targets.includes("en") && !listIdEn())) return jsonResponse({ error: "bad_request" }, 400);
    const removed: string[] = [];
    for (const lang of targets) {
      const id = lang === "en" ? listIdEn() : listId();
      const res = await brevo(`/contacts/lists/${encodeURIComponent(id)}/contacts/remove`, {
        method: "POST",
        body: JSON.stringify({ emails: [email] }),
      });
      await audit(ctx, "brevo.remove_from_list", { status: res.status, list: lang }, "brevo.contact", email);
      // 한쪽만 빠진 채 실패하면 어디까지 뺐는지 함께 돌려준다.
      if (!res.ok) return jsonResponse({ error: "brevo_request_failed", status: res.status, details: res.payload, removed }, 502);
      removed.push(lang);
    }
    return jsonResponse({ ok: true, removed });
  }

  return jsonResponse({ error: "unknown_action" }, 400);
});
