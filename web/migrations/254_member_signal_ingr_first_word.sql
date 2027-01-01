-- 254 회원 규제 정보 조회 줄이기 — EMA·MHRA 성분 대조를 첫 낱말이 같은 것끼리만 한다 (2027-01-01, 미적용)
--
-- 앞선 것: 239(EMA 니트로사민)·242(EMA 안전성 권고)·243(MHRA 안내). 252·253 은 없어도 된다.
-- 무엇: 세 함수는 회사의 품목 성분과 기관의 성분 이름을 모두 짝지어 ema_ingr_same(정규식)으로 견준다. 그 앞에 첫 낱말이 같은지를 둔다.
--   ema_ingr_same 은 두 글이 같거나 품목 쪽이 '이름 + 빈칸'으로 시작할 때만 참이므로 첫 낱말은 늘 같다. 걸리는 품목은 그대로다.
--   ★ema_ingr_same 이 첫 낱말이 다른 것도 같다고 보게 고치면 이 조건을 먼저 뺀다.
-- 잰 값(01-01 운영, 바뀐 본문을 읽기로만 실행): 가장 큰 회사 1,027~1,094ms → 509~519ms. 크기가 다른 회사 13곳에서 목록 전체의 지문이 같았다.
-- 함수 본문에서 한 자리만 바꾼다. 자리가 없거나 둘이면 멈추고 아무것도 바꾸지 않는다. 이미 들어 있으면 그대로 둔다.
-- 239·242·243 을 다시 적용하면 이 조건이 지워진다(결과는 같고 느려질 뿐이다). 그때는 254 를 이어서 실행한다.
-- 되돌리기: rollback/254_member_signal_ingr_first_word_down.sql. 243·242·239 보다 먼저 내린다.

begin;

do $patch$
declare
  f text;
  d text;
  a text := 'on public.ema_ingr_same(i.part, n.name)';
  b text := 'on split_part(i.part, '' '', 1) = split_part(n.name, '' '', 1) and public.ema_ingr_same(i.part, n.name)';
begin
  foreach f in array array['member_signal_ema', 'member_signal_ema_signal', 'member_signal_mhra'] loop
    d := pg_get_functiondef(('public.' || f || '(text[])')::regprocedure);
    if position(b in d) > 0 then continue; end if;
    if length(d) - length(replace(d, a, '')) <> length(a) then
      raise exception '254: % 에서 바꿀 자리를 하나로 찾지 못했다', f;
    end if;
    execute replace(d, a, b);
  end loop;
end;
$patch$;

commit;
