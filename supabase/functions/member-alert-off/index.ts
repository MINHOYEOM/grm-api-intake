import { createClient } from "https://esm.sh/@supabase/supabase-js@2";
import { envAny, jsonResponse, optionsResponse } from "../_shared/admin.ts";
import { find, tokenOf, wellFormed } from "./logic.ts";

// 회원 알림 메일 끄기 — 메일 하단 링크(마이페이지 /me/#off=<열쇠>)의 확인 버튼과 메일 앱의 한 번 누르기(List-Unsubscribe-Post)가 부른다.
// 로그인이 필요 없다. 열쇠(logic.ts)는 서명뿐이라, 알림 설정 줄(member_alert_pref)의 회원마다 서명을 다시 만들어 맞는 회원을 찾고
// 그 회원의 enabled 를 false 로 둔다. 켜기는 없다.
// 응답은 열쇠가 맞는지만 말한다(이미 꺼졌는지는 말하지 않는다). 회원 번호·이메일·열쇠는 로그에 쓰지 않는다.

const PAGE = 1000;

Deno.serve(async (req: Request) => {
  if (req.method === "OPTIONS") return optionsResponse();
  if (req.method !== "POST") return jsonResponse({ error: "method_not_allowed" }, 405);

  const secret = envAny(["MEMBER_ALERT_OFF_SECRET"]);
  const supabaseUrl = envAny(["SUPABASE_URL"]);
  const serviceRoleKey = envAny(["SUPABASE_SERVICE_ROLE_KEY"]);
  if (!secret || !supabaseUrl || !serviceRoleKey) return jsonResponse({ error: "server_not_configured" }, 500);

  let body: Record<string, unknown> = {};
  const type = req.headers.get("content-type") || "";
  try {
    if (type.includes("application/json")) {
      const b = await req.json();
      body = b && typeof b === "object" ? b as Record<string, unknown> : {};
    } else {
      await req.text();   // 메일 앱의 List-Unsubscribe=One-Click — 열쇠는 주소에 있다
    }
  } catch (_) {
    body = {};
  }
  const token = tokenOf(req.url, body);
  if (!wellFormed(token)) return jsonResponse({ error: "bad_token" }, 400);

  const supabase = createClient(supabaseUrl, serviceRoleKey, { auth: { persistSession: false, autoRefreshToken: false } });
  let uid = "";
  for (let from = 0; !uid; from += PAGE) {
    const { data, error } = await supabase.from("member_alert_pref").select("user_id").order("user_id").range(from, from + PAGE - 1);
    if (error) return jsonResponse({ error: "lookup_failed" }, 500);
    const rows = (data || []) as Array<{ user_id: string }>;
    uid = await find(secret, token, rows.map((r) => r.user_id));
    if (rows.length < PAGE) break;
  }
  if (!uid) return jsonResponse({ error: "bad_token" }, 400);

  const { error } = await supabase.from("member_alert_pref")
    .update({ enabled: false, updated_at: new Date().toISOString() }).eq("user_id", uid);
  if (error) return jsonResponse({ error: "save_failed" }, 500);
  return jsonResponse({ ok: true, enabled: false });
});
