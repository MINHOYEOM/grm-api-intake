import { createClient } from "https://esm.sh/@supabase/supabase-js@2";
import { envAny, jsonResponse, optionsResponse, readJsonBody } from "../_shared/admin.ts";
import {
  type Challenge,
  DAILY_CAP_DEFAULT,
  type Deps,
  type Lookup,
  mailParts,
  route,
  type Store,
} from "./logic.ts";

// 뉴스레터 구독 접수 창구 — 사이트의 구독 칸이 보내는 신청을 여기서만 받는다.
//
// 왜: 구독을 Brevo 호스팅 공개 가입 주소(sibforms)로 직접 받으면 ① 누구나 그 주소로 남의 이메일을
// 직접 보낼 수 있고(사이트 허니팟은 화면을 거칠 때만 작동) ② Brevo 확인 메일은 "링크를 열면 확인"이라
// 기업·대학 메일 보안 스캐너가 링크를 자동으로 열어 남의 주소가 확인 완료 상태로 구독됐다.
//
// 원칙
//  - 확인은 사람이 해야 끝난다. 두 길 중 하나:
//    ① 메일에 적힌 6자리 숫자 코드를 사이트에 입력(스캐너는 코드를 입력하지 못한다)
//    ② 메일의 '구독 확정' 링크 → 사이트 확정 화면 → 화면의 버튼을 눌러야 POST(confirm_link)가 간다.
//       스캐너가 링크를 미리 여는 것(GET)으로는 확정되지 않는다 — 이 함수는 POST 만 받고,
//       확정 화면은 버튼을 누르기 전에는 아무것도 보내지 않는다.
//    코드·링크 토큰은 해시(HMAC)로만 저장, 24시간 만료, 코드당 5회 시도, 링크 토큰은 32바이트 난수·한 번만.
//    이메일은 확정 때 Brevo 에 넣을 주소로만 암호문(email_enc)으로 두고, 확정되면 지운다.
//  - Cloudflare Turnstile 서버측 검증(TURNSTILE_SECRET_KEY). 키가 없으면 이 단계만 건너뛰고 나머지
//    (코드 확인·횟수 제한·함정 칸)는 그대로 동작한다.
//  - 같은 이메일·같은 접속지(둘 다 해시로만 저장) 요청 횟수 제한 + 하루 총량 제한(Brevo 거래 메일 무료 한도).
//  - 확정 시 Brevo 연락처를 KO/EN 리스트에 upsert 하며 SIGNUP_PATH·SIGNUP_LANG 를 채운다(발송 가드가
//    SIGNUP_PATH 빈칸을 의심 연락처로 본다). 수신거부(emailBlacklisted) 연락처는 되살리지 않고, 코드도 보내지 않는다.
//  - 코드 메일은 Brevo 거래 메일 API(무료 한도 안)로 보낸다. 응답·로그에 이메일을 남기지 않는다.
//  - 영어 리스트(GRM_NEWSLETTER_LIST_ID_EN)가 없으면 영어 신청은 거절한다(한국어 메일을 영어 독자에게 보내지 않는다).
//
// 요청(JSON POST): {action:"request", email, lang, path, hp, token, slot} → 코드+링크 메일 발송, 응답 {pid}
//                  {action:"confirm", pid|email, code}                    → 코드 확인 + Brevo 등록
//                  {action:"status", pid}                                 → 확인 메일이 반송됐나 {bounced}
//                  {action:"confirm_link", token}                         → 확정 화면 버튼 → Brevo 등록
//
// 필요한 환경변수(Supabase Edge Function 시크릿)
//   SUPABASE_URL · SUPABASE_SERVICE_ROLE_KEY · BREVO_API_KEY(또는 NEWSLETTER_API_KEY)
//   BREVO_LIST_ID(또는 GRM_NEWSLETTER_LIST_ID) · GRM_NEWSLETTER_LIST_ID_EN · GRM_NEWSLETTER_SENDER_EMAIL
//   선택: GRM_NEWSLETTER_SENDER_NAME · TURNSTILE_SECRET_KEY · GRM_SUBSCRIBE_PEPPER · GRM_SUBSCRIBE_DAILY_CAP
//         GRM_SITE_BASE_URL(확정 화면이 있는 사이트, 기본 https://grm-solutions.com)
//
// 전환 순서: docs/ops_newsletter_subscribe_gate.md

const TABLE = "newsletter_signup_challenge";

function apiKey(): string {
  return envAny(["BREVO_API_KEY", "NEWSLETTER_API_KEY"]);
}

async function brevo(path: string, init: RequestInit = {}) {
  const res = await fetch(`https://api.brevo.com/v3${path}`, {
    ...init,
    headers: {
      "Accept": "application/json",
      "Content-Type": "application/json",
      "api-key": apiKey(),
      ...(init.headers || {}),
    },
  });
  const text = await res.text();
  let payload: Record<string, unknown> = {};
  if (text) {
    try {
      payload = JSON.parse(text);
    } catch (_) {
      payload = {};
    }
  }
  return { ok: res.ok, status: res.status, payload };
}

function clientIp(req: Request): string {
  const h = req.headers;
  const direct = (h.get("cf-connecting-ip") || h.get("x-real-ip") || "").trim();
  if (direct) return direct;
  return (h.get("x-forwarded-for") || "").split(",")[0].trim();
}

// 사이트 주소 — https 만. 이상하면 기본값.
function siteBase(): string {
  const v = envAny(["GRM_SITE_BASE_URL"]).replace(/\/+$/, "");
  return /^https:\/\/[a-z0-9.-]+$/i.test(v) ? v : "https://grm-solutions.com";
}

Deno.serve(async (req: Request) => {
  if (req.method === "OPTIONS") return optionsResponse();
  if (req.method !== "POST") return jsonResponse({ error: "method_not_allowed" }, 405);

  const supabaseUrl = envAny(["SUPABASE_URL"]);
  const serviceRoleKey = envAny(["SUPABASE_SERVICE_ROLE_KEY"]);
  const listKo = envAny(["BREVO_LIST_ID", "GRM_NEWSLETTER_LIST_ID"]);
  const listEn = envAny(["GRM_NEWSLETTER_LIST_ID_EN"]);
  const senderEmail = envAny(["GRM_NEWSLETTER_SENDER_EMAIL"]);
  const senderName = envAny(["GRM_NEWSLETTER_SENDER_NAME"]) || "GRM Solutions Brief";
  const turnstileSecret = envAny(["TURNSTILE_SECRET_KEY"]);
  if (!supabaseUrl || !serviceRoleKey || !apiKey() || !listKo || !senderEmail) {
    return jsonResponse({ error: "server_not_configured" }, 500);
  }
  const pepper = envAny(["GRM_SUBSCRIBE_PEPPER"]) || serviceRoleKey;
  const cap = Number(envAny(["GRM_SUBSCRIBE_DAILY_CAP"]));
  const dailyCap = Number.isFinite(cap) && cap > 0 ? cap : DAILY_CAP_DEFAULT;

  const supabase = createClient(supabaseUrl, serviceRoleKey, {
    auth: { persistSession: false, autoRefreshToken: false },
  });

  const store: Store = {
    async countSince(col, value, sinceIso) {
      let q = supabase.from(TABLE).select("id", { count: "exact", head: true }).gte("created_at", sinceIso);
      if (col !== "all") q = q.eq(col, value);
      const { count, error } = await q;
      if (error) throw new Error("store");
      return count || 0;
    },
    async latestCreatedAt(emailHash) {
      const { data, error } = await supabase.from(TABLE).select("created_at").eq("email_hash", emailHash)
        .order("created_at", { ascending: false }).limit(1);
      if (error) throw new Error("store");
      return data && data.length ? String(data[0].created_at) : null;
    },
    async insert(row) {
      const { error } = await supabase.from(TABLE).insert(row);
      if (!error) {
        // 만료된 행의 이메일 암호문은 남기지 않는다(가벼운 정리 — 실패해도 신청은 계속).
        await supabase.from(TABLE).update({ email_enc: null }).lt("expires_at", new Date().toISOString())
          .not("email_enc", "is", null);
        return true;
      }
      // 190 마이그레이션 적용 전이면 새 열(link_hash·email_enc·slot)이 없다 — 옛 열만으로 저장하고
      // 코드만 보낸다(신청이 끊기지 않게). 적용 뒤에는 이 갈래를 타지 않는다.
      const { link_hash: _l, email_enc: _e, slot: _s, ...legacy } = row;
      const again = await supabase.from(TABLE).insert(legacy);
      return again.error ? false : "legacy";
    },
    async remove(id) {
      await supabase.from(TABLE).delete().eq("id", id);
    },
    async latestPending(emailHash) {
      const { data, error } = await supabase.from(TABLE).select("*").eq("email_hash", emailHash)
        .is("consumed_at", null).order("created_at", { ascending: false }).limit(1);
      if (error) throw new Error("store");
      return data && data.length ? (data[0] as Challenge) : null;
    },
    async pendingById(id) {
      const { data, error } = await supabase.from(TABLE).select("*").eq("id", id).is("consumed_at", null).limit(1);
      if (error) throw new Error("store");
      return data && data.length ? (data[0] as Challenge) : null;
    },
    async pendingByLinkHash(h) {
      const { data, error } = await supabase.from(TABLE).select("*").eq("link_hash", h).is("consumed_at", null).limit(1);
      if (error) return null; // 열이 없으면(190 적용 전) 링크 확정은 없다
      return data && data.length ? (data[0] as Challenge) : null;
    },
    async linkUsed(h) {
      const { data, error } = await supabase.from(TABLE).select("id").eq("link_hash", h).not("consumed_at", "is", null).limit(1);
      return !error && !!(data && data.length);
    },
    async bumpAttempt(id, max) {
      const { data, error } = await supabase.rpc("newsletter_signup_bump_attempt", { p_id: id, p_max: max });
      if (error) throw new Error("store");
      return typeof data === "number" ? data : null;
    },
    async consume(id, via) {
      const at = new Date().toISOString();
      // 확정되면 이메일 암호문은 지운다. 어느 길로 확정했는지(code|link)를 남긴다.
      let r = await supabase.from(TABLE).update({ consumed_at: at, confirm_via: via, email_enc: null })
        .eq("id", id).is("consumed_at", null).select("id");
      if (r.error) {
        r = await supabase.from(TABLE).update({ consumed_at: at }).eq("id", id).is("consumed_at", null).select("id");
      }
      return !!(r.data && r.data.length);
    },
  };

  const deps: Deps = {
    store,
    now: () => Date.now(),
    pepper,
    dailyCap,
    hasList: (lang) => lang === "en" ? !!listEn : !!listKo,
    async verifyHuman(token, ip) {
      if (!turnstileSecret) return true; // 키 없음 — Turnstile 단계만 건너뛴다
      if (!token) return false;
      try {
        const form = new URLSearchParams({ secret: turnstileSecret, response: token });
        if (ip) form.set("remoteip", ip);
        const res = await fetch("https://challenges.cloudflare.com/turnstile/v0/siteverify", {
          method: "POST",
          body: form,
        });
        const out = await res.json();
        return out && out.success === true;
      } catch (_) {
        return false;
      }
    },
    async lookupContact(email): Promise<Lookup> {
      const r = await brevo(`/contacts/${encodeURIComponent(email)}`);
      if (r.status === 404) return "none";
      if (!r.ok) return "error";
      return r.payload.emailBlacklisted === true ? "blacklisted" : "exists";
    },
    async mailBounced(email, sinceIso) {
      try {
        const r = await brevo(`/smtp/statistics/events?days=2&limit=50&email=${encodeURIComponent(email)}`);
        const raw: unknown = r.payload.events;
        const events: { event?: string; date?: string }[] = r.ok && Array.isArray(raw) ? raw : [];
        const since = Date.parse(sinceIso);
        return events.some((e) =>
          ["hardBounces", "blocked", "invalid"].includes(String(e.event)) && Date.parse(String(e.date)) >= since
        );
      } catch (_) {
        return false;
      }
    },
    confirmUrl(lang, token) {
      return `${siteBase()}/subscribe/confirm/?t=${token}${lang === "en" ? "&l=en" : ""}`;
    },
    async sendCode(email, lang, code, link) {
      const m = mailParts(lang, code, link);
      const r = await brevo("/smtp/email", {
        method: "POST",
        body: JSON.stringify({
          sender: { email: senderEmail, name: senderName },
          to: [{ email }],
          subject: m.subject,
          htmlContent: m.html,
          textContent: m.text,
        }),
      });
      return r.ok;
    },
    async upsertContact(email, lang, signupPath, nowIso, clauseWatch) {
      const listId = Number(lang === "en" ? listEn : listKo);
      if (!Number.isFinite(listId)) return false;
      const create = (attributes: Record<string, string>) =>
        brevo("/contacts", {
          method: "POST",
          body: JSON.stringify({ email, listIds: [listId], updateEnabled: true, attributes }),
        });
      const base = { SIGNUP_PATH: signupPath, SIGNUP_LANG: lang };
      // [조항 알림 시범] 조항 알림 칸에서 확정했으면 CLAUSE_WATCH(조항 키)도 싣는다. Brevo 에 그 속성이
      // 아직 없으면 400 — 아래 재시도가 CLAUSE_WATCH 없이 등록하므로 구독 자체는 막히지 않는다.
      const watch: Record<string, string> = clauseWatch ? { CLAUSE_WATCH: clauseWatch } : {};
      let res = await create({ ...base, ...watch, SOURCE: "site-code-confirm", CONSENT_AT: nowIso, CONSENT_VER: "code-1" });
      // 동의 근거 속성(SOURCE·CONSENT_AT·CONSENT_VER)이 Brevo 에 없으면 SIGNUP_* 만으로 재시도.
      // SIGNUP_PATH 없이는 등록하지 않는다(발송 가드가 의심 연락처로 본다).
      if (res.status === 400 && clauseWatch) res = await create({ ...base, ...watch });
      if (res.status === 400) res = await create(base);
      return res.ok;
    },
  };

  const body = await readJsonBody(req);
  try {
    const r = await route(deps, req.method, body, clientIp(req));
    return jsonResponse(r.body, r.status);
  } catch (_) {
    // 오류 내용에 이메일이 섞일 수 있어 원인은 남기지 않는다.
    return jsonResponse({ error: "server_error" }, 500);
  }
});
