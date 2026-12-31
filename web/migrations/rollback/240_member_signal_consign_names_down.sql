-- 240 되돌리기 — 238 의 함수 둘과 mfds_item_form 의 한 줄을 앞의 글로 되돌리고, 240 이 만든 칸과 함수를 지운다. 238 보다 먼저 내린다.
-- 이름 칸은 원문에서 매일 다시 만드는 것이라 지워도 잃는 자료가 없다.
begin;

create or replace function public.mfds_signal_stop_replace(p_rows jsonb, p_seen integer)
returns jsonb
language plpgsql
security definer
set search_path = public
set statement_timeout = '30s'
as $$
declare
  n_put integer;
  n_del integer;
begin
  if p_rows is null or jsonb_typeof(p_rows) <> 'array' or coalesce(p_seen, 0) <= 0 then
    raise exception 'mfds_signal_stop_replace: 읽은 처분이 없다';
  end if;
  if p_seen < (select count(*) from public.mfds_signal_scope c where c.source_kind = 'admin-action') * 0.9 then
    raise exception 'mfds_signal_stop_replace: 처분을 덜 읽었다 %', p_seen;
  end if;
  delete from public.mfds_signal_stop s
   where not exists (select 1 from jsonb_to_recordset(p_rows) x(raw_signal_id text, ordinal integer)
                      where x.raw_signal_id = s.raw_signal_id and x.ordinal = s.ordinal);
  get diagnostics n_del = row_count;
  insert into public.mfds_signal_stop as s (raw_signal_id, ordinal, firm_name, maker_key, label, label_en, stop_from, stop_to, forms, near, unread)
  select x.raw_signal_id, x.ordinal, x.firm_name, public.mfds_entp_key(x.firm_name), x.label, x.label_en, x.stop_from, x.stop_to, x.forms, x.near, x.unread
    from jsonb_to_recordset(p_rows) x(raw_signal_id text, ordinal integer, firm_name text, label text, label_en text,
                                      stop_from date, stop_to date, forms text[], near text[], unread text)
  on conflict (raw_signal_id, ordinal) do update set
    firm_name = excluded.firm_name, maker_key = excluded.maker_key, label = excluded.label, label_en = excluded.label_en,
    stop_from = excluded.stop_from, stop_to = excluded.stop_to, forms = excluded.forms, near = excluded.near, unread = excluded.unread
   where (s.firm_name, s.maker_key, s.label, s.label_en, s.stop_from, s.stop_to, s.forms, s.near, s.unread)
     is distinct from (excluded.firm_name, excluded.maker_key, excluded.label, excluded.label_en, excluded.stop_from, excluded.stop_to,
                       excluded.forms, excluded.near, excluded.unread);
  get diagnostics n_put = row_count;
  return jsonb_build_object('written', n_put, 'removed', n_del, 'rows', (select count(*) from public.mfds_signal_stop));
end;
$$;

create or replace function public.member_consign_links(p_seqs text[])
returns table (raw_signal_id text, ordinal integer, item_seq text, entp_key text, maker_key text, several boolean, verdict text)
language sql
stable
security definer
set search_path = public
as $$
  with stops as materialized (
    select s.* from public.mfds_signal_stop s join public.raw_signals r on r.raw_signal_id = s.raw_signal_id
     where s.unread is null and r.published_date ~ '^\d{4}-\d{2}-\d{2}$'
       and r.published_date >= (((now() at time zone 'Asia/Seoul')::date) - 365)::text
       -- 공개된 글이 있는 원문만(own·cases 와 같은 조건)
       and exists (select 1 from public.findings f
                    where f.raw_signal_id = s.raw_signal_id and f.scope_status = 'ok' and f.review_status <> 'rejected'
                      and (f.finding_text_ko <> '' or f.finding_language = 'KO'))
  ), items as materialized (
    select i.item_seq, i.entp_key, i.item_permit_date, i.item_name, i.chart, i.atc_code, i.main_ingr_raw,
           public.mfds_consign_keys(i.cnsgn_manuf) as makers
      from public.mfds_permit_item i
     where i.item_seq = any(p_seqs) and btrim(i.cancel_name) = '정상' and i.cnsgn_manuf is not null
       and exists (select 1 from stops)
  )
  select s.raw_signal_id, s.ordinal, i.item_seq, i.entp_key, s.maker_key, cardinality(i.makers) > 1,
         case when i.item_permit_date > s.stop_to then 'late'
              when s.forms is null then 'link'
              -- 처분은 필름코팅정인데 제품은 당의정: 함수는 둘 다 장용정으로 읽는다
              when s.label like '%필름코팅%' and i.chart like '%당의%' then 'near'
              when f.form is null then 'noform'
              when f.form = any(s.forms) then 'link'
              when f.form = any(s.near) then 'near' end
    from items i
    join stops s on s.maker_key = any(i.makers) and s.maker_key <> i.entp_key
   cross join lateral (select case when s.forms is not null then public.mfds_item_form(i.item_name, i.chart, i.atc_code, i.main_ingr_raw) end as form) f
   where s.forms is null or f.form is null or f.form = any(s.forms) or f.form = any(s.near)
$$;

do $form$
declare
  d text := pg_get_functiondef('public.mfds_item_form(text, text, text, text)'::regprocedure);
  a text := $t$    when n ~ '플라스타|플라스터|첩부제' then 'plaster'$t$;
  b text := $t$    when n ~ '플라스타|플라스터' then 'plaster'$t$;
begin
  if position(b in d) > 0 then return; end if;
  if (length(d) - length(replace(d, a, ''))) <> length(a) then
    raise exception '240 되돌리기: mfds_item_form 의 자리를 하나로 찾지 못했다';
  end if;
  execute replace(d, a, b);
end;
$form$;

alter table public.mfds_signal_stop drop column if exists named;
alter table public.mfds_signal_stop drop column if exists shapes;
drop function if exists public.mfds_item_name_key(text, boolean);
drop function if exists public.mfds_consign_shape(text, text, text);

commit;
