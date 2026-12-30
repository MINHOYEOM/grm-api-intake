import { createClient } from "https://esm.sh/@supabase/supabase-js@2";
import { envAny, jsonResponse, optionsResponse } from "../_shared/admin.ts";
import { tokenOf, verify } from "./logic.ts";

// 회원 알림 메일 끄기 — 메일 하단 링크(마이페이지 /me/#off=<열쇠>)의 버튼과 메일 앱의 한 번 누르기(List-Unsubscribe-Post)가 부른다.
// 로그인이 필요 없다. 열쇠(logic.ts)가 맞으면 그 회원의 member_alert_pref.enabled 를 false 로 둔다. 켜기는 없다.
// 응답은 열쇠가 맞는지만 말한다(회원이 있는지·이미 꺼졌는지는 말하지 않는다). 회원 번호·이메일·열쇠는 로그에 쓰지 않는다.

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

  const uid = await verify(secret, tokenOf(req.url, body));
  if (!uid) return jsonResponse({ error: "bad_token" }, 400);

  const supabase = createClient(supabaseUrl, serviceRoleKey, { auth: { persistSession: false, autoRefreshToken: false } });
  const { error } = await supabase.from("member_alert_pref")
    .update({ enabled: false, updated_at: new Date().toISOString() }).eq("user_id", uid);
  if (error) return jsonResponse({ error: "save_failed" }, 500);
  return jsonResponse({ ok: true, enabled: false });
});
