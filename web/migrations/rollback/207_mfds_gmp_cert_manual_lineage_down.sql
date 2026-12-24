-- 207 되돌리기 — 207 이 고친 칸만 다시 받은 직후의 값으로 돌린다. 행은 지우지 않는다(예외 명단 1행만 지운다).
-- 204 를 되돌리기 전에 먼저 돌린다. 207 뒤에 다른 표기로 또 바뀌었으면 멈춘다.
do $$
declare
  v_day date; v_n integer;
  k_old constant text[] := array[
    'gmpcert-c7a54b4f2f4dfe9ae779ca495f8805235c1ca6a8', 'gmpcert-d3814ca70b98aec111383dd77c65271eb08c65cc',
    'gmpcert-3961c678fae6aa91c4d38380cb8887388ebe8abc', 'gmpcert-c29b456e2b46347e8dc4b428953954ddc1aed738',
    'gmpcert-351302a7a8fdb6d1717b8e9dfc473cda894ea38e'];
  k_new constant text[] := array[
    'gmpcert-af0477dc433509ea215e522d63835ac5da68300c', 'gmpcert-d68933cd37908290f0a945cefc09d7c0e2fb1273',
    'gmpcert-c223947dc84c414561f8ad3d6cf7693ab33f74a0', 'gmpcert-fe4e5231580996abc7efb17df019ddcb458833e2',
    'gmpcert-e988deffc6c85eed2ed32d83ffbc3b4a34a265f2'];
begin
  select min(snapshot_on) into v_day from public.mfds_gmp_cert_snapshot where complete and snapshot_on > '2026-12-03';
  if v_day is null or exists (select 1 from public.mfds_gmp_cert where cert_id = any(k_new) and superseded_by is not null) then
    raise exception '207 되돌리기: 207 뒤에 표기가 또 바뀌었거나 받은 기록이 없다 — 손으로 확인한다';
  end if;
  update public.mfds_gmp_cert set superseded_by = null, lineage_id = cert_id
   where cert_id = any(k_old) and superseded_by = any(k_new);
  get diagnostics v_n = row_count;
  if v_n <> 5 then raise exception '207 되돌리기: 옛 행 % (기대 5)', v_n; end if;
  update public.mfds_gmp_cert set lineage_id = cert_id, first_seen_on = v_day where cert_id = any(k_new);
  get diagnostics v_n = row_count;
  if v_n <> 5 then raise exception '207 되돌리기: 새 행 % (기대 5)', v_n; end if;
  delete from public.mfds_gmp_cert_link_rule where firm_key = '(주)한풍제약' and evidence like '207:%';
  get diagnostics v_n = row_count;
  if v_n <> 1 then raise exception '207 되돌리기: 예외 명단 % (기대 1)', v_n; end if;
  perform public.grm_link_mfds_gmp_cert();
end $$;
