// 국내 기관 중계 함수. 규칙은 logic.ts. 서울에서 나가야 하므로 부르는 쪽이 x-region: ap-northeast-2 를 붙인다.
// 인증은 service_role 만. 게이트웨이가 서명을 확인하고(verify_jwt = true) 여기서는 역할을 본다. 공개 anon 열쇠로는 못 쓴다.
import { handle } from "./logic.ts";

function serviceKeys(): string[] {
  const keys = [(Deno.env.get("SUPABASE_SERVICE_ROLE_KEY") || "").trim()];
  try {
    const more = JSON.parse(Deno.env.get("SUPABASE_SECRET_KEYS") || "{}");
    for (const value of Object.values(more)) keys.push(String(value).trim());
  } catch (_) {
    // 새 방식 열쇠가 없는 프로젝트
  }
  return keys.filter(Boolean);
}

Deno.serve((req: Request) => handle(req, { keys: serviceKeys(), region: Deno.env.get("SB_REGION") || "" }));
