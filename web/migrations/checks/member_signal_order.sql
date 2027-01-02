-- 회원 시그널 migration 을 다시 적용할 때의 순서와 확인 (236 뒤로 이어진 것)
--
-- 236 은 목록 함수 member_signal_list_for 를 통째로 쓰고, 뒤의 것은 그 본문의 몇 자리만 바꾼다. 앞의 것을 다시 적용하면 뒤의 것이 지워진다.
--
-- 다시 적용할 때: 고친 파일이 무엇이든 236 부터 끝까지 차례로 모두 실행한다. 표의 자료는 남는다.
--   236 → 237 → 238 → 239 → 240 → 241 → 242 → 243 → 244 → 245 → 247 → 248 → 253
--   · 하나만 다시 실행해도 되는 것은 240, 241, 242, 243, 245, 247, 248, 253 뿐이다(253 은 248 뒤). 244 는 247 을 이어서 실행한다(함수를 통째로 써서 247 이 뺀 조건이 되살아난다).
--   · 230 을 다시 적용했으면 회사 찾기가 앞의 것으로 돌아간다. 247 을 이어서 실행한다. 아래 표에는 나오지 않는다.
--   · 237, 238 만 다시 실행하면 자리를 찾지 못했다고 멈춘다. 바뀌는 것은 없다.
--   · ★239 만 다시 실행하면 오류 없이 EMA 니트로사민 줄이 두 번 나온다. 236 부터 다시 한다.
--   · 236 과 248 사이에는 회원 화면에 줄이 덜 보인다. 이어서 실행하고, 알림 메일이 나가는 때를 피한다.
--   · 249(해외 허가 제품 읽기)는 이 함수들을 건드리지 않아 위의 순서에 없다. 246 뒤 언제 올려도 되고 247·248 은 없어도 된다. 246 을 내릴 때는 249 를 먼저 내린다. 255(해외 회사의 두 표기 묶기)는 246·249·250 의 함수에 얹은 것이라, 셋 가운데 하나라도 다시 적용했으면 255 를 이어서 실행하고, 내릴 때는 255 를 먼저 내린다.
--   · 250(해외 자료 확인 시각)도 위의 순서에 없다. 249 를 다시 적용했으면 250 을 이어서 실행한다. 249 를 내릴 때는 250 을 먼저 내린다.
--   · 251(국내 회사와 FDA 시설번호 잇기)도 위의 순서에 없다. 249 나 250 을 다시 적용했으면 251 까지 이어서 실행한다. 내릴 때는 251 → 250 → 249.
--   · 224, 227, 233 도 같은 함수를 통째로 쓴다. 다시 적용했으면 236 부터 이어서 모두 실행한다.
-- 되돌릴 때: 뒤에서부터 거꾸로(253 → 248 → 247 → 245 → 244 → 243 → 242 → 241 → 240 → …). 가운데 것만 빼지 않는다.
-- 새 migration 이 이 함수들을 바꾸면 위의 순서와 아래 표에 한 줄씩 더한다(tests/test_member_signal_order.py 가 본다).
--
-- 확인: 끝나고 아래를 실행한다(읽기만 한다). 모든 줄이 '맞음'이어야 한다.
--   '빠짐' = 뒤의 것이 지워졌거나 아직 적용하지 않았다. '겹침' = 두 번 들어갔다. 둘 다 236 부터 다시 한다.
--   '적용 대기' = 저장소에는 있고 운영에는 아직 올리지 않은 migration. 그 migration 이 만드는 함수가 없을 때만 나온다.
--     ★245 는 main 에 먼저 들어가고 운영 적용은 칸 이름을 확인한 뒤다(12-31). 그 사이 245 줄은 '적용 대기'가 정상이다. 247 도 화면이 나갈 때까지 그렇다.
--     245 는 member_signal_list_for 의 자리 둘만 바꾸고, 246(해외 허가)·247(제조사 등록)이 만들거나 바꾸는 함수와 겹치지 않는다.
--     248(제품에 잇지 못한 회수·처분)도 자리가 겹치지 않아 245·247 앞뒤 어느 때 올려도 된다.
--     그래서 운영에 246·247·248 이 245 보다 먼저 올라가도 된다. 245 는 나중에 혼자 올려도 되고, 올린 뒤 245 줄이 '맞음'이 된다.
--     253(의약외품·DMF 저장층 + 원료 등록번호 함수)은 248 의 원료 처분 판정 한 자리만 바꾼다. 248 을 다시 올렸으면 253 을 이어서 실행한다.
--       253 을 올리기 전에는 253 줄이 '적용 대기'다.

with want(migration, func, mark) as (values
  (236, 'member_signal_list_for', $m$'kind_code', 'case'$m$),
  (237, 'member_signal_list_for', $m$'via_role'$m$),
  (238, 'member_signal_list_for', 'public.member_signal_consign('),
  (238, 'mfds_item_form', '엑스엘|엑스알'),
  (239, 'member_signal_list_for', 'public.member_signal_ema('),
  (240, 'mfds_item_form', '첩부제'),
  (240, 'member_consign_links', 'mfds_consign_shape'),
  (241, 'member_signal_list_for', 'public.member_signal_kp('),
  (242, 'member_signal_list_for', 'public.member_signal_ema_signal('),
  (243, 'member_signal_list_for', 'public.member_signal_mhra('),
  (244, 'member_signal_list_for', 'public.member_signal_gmp_notice('),
  (245, 'member_signal_list_for', 'public.member_signal_renewals('),
  (247, 'member_signal_gmp_notice', '247: 허가 제품이 없는 제조사도'),
  (248, 'member_signal_list_for', 'own_unplaced as ('),
  (253, 'member_signal_list_for', 'public.mfds_api_reg_nos(r.title)')
), pending(migration, needs) as (values
    (245, 'public.member_signal_renewals(text[])'),
    (247, 'public.member_firm_sites(text)'),
    (248, 'public.member_signal_own_missing(text, integer)'),
    (253, 'public.mfds_api_reg_nos(text)')
), have as (
  select p.proname::text as func, pg_get_functiondef(p.oid) as body from pg_proc p
   where p.pronamespace = 'public'::regnamespace and p.proname in (select func from want)
)
select w.migration, w.func,
       case when exists (select 1 from pending d where d.migration = w.migration and to_regprocedure(d.needs) is null) then '적용 대기'
       else case coalesce((length(h.body) - length(replace(h.body, w.mark, ''))) / length(w.mark), 0) when 1 then '맞음' when 0 then '빠짐' else '겹침' end end as state
  from want w left join have h on h.func = w.func
 order by w.migration, w.func;
