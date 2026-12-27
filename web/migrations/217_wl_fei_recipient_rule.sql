-- 217 경고서한 지적의 시설번호(FEI) — 번호를 읽는 문장을 넓히고, 본문이 나중에 바뀐 편지도 매일 다시 본다
--     (2026-12-27 · ★미적용, 대표 승인 뒤)
--
-- 왜:
--  1) 110 은 "Identify your response with FEI n" 꼴만 읽는다. FDA 가 2026-08 무렵부터 쓰는 "Identify your written
--     response with FEI n", "FDA Establishment Identifier (FEI) n", 첫 문장 "inspected your … facility, 이름, FEI n, at …" 는 못 읽는다.
--  2) 110 으로도 읽히는데 비어 있는 편지가 40통이다. 39통은 번호가 본문 20,000자 뒤에 있다. 110 을 적용한 2026-11-05 에는
--     본문이 20,000~30,000자에서 잘려 저장돼 있었고, 제한은 11-10 에 없어졌다. 매일 연결은 findings.ingested_at 만 보므로
--     본문만 다시 받은 편지는 다시 읽지 않았다. 그래서 본문이 바뀐 편지(raw_signal_versions)도 창에 넣는다.
--
-- 규칙 — 틀리게 잇느니 비워 둔다. 하나라도 어긋나면 비우고 까닭(reason)을 남긴다:
--   multiple     편지 안 FEI 표기가 두 가지 이상(다른 공장·위탁 제조소·과거 편지가 섞임)
--   bad_length   7자리도 10자리도 아님
--   website      웹사이트만 검토한 편지. 그 번호는 제조소가 아니라서, 채우면 업체 화면이 '제조소'로 센다
--   no_sentence  번호는 있으나 받는 회사의 것이라고 적은 문장(회신 안내 또는 "your … facility, …")이 아님
--   name         같은 번호의 FDA 실사·483 업체 이름이 편지의 회사 이름에도 본문에도 없음
--   country      같은 번호의 FDA 실사·483 나라가 편지의 나라와 다름
--   filled_diff  같은 편지의 다른 지적에 이미 다른 번호가 있음
-- 이미 채운 값은 고치지 않는다. 이름이 비슷하다는 이유로 잇지 않는다(이름은 막는 데만 쓴다).
--
-- 매일 연결: grm_link_new_findings 가 부르는 grm_backfill_wl_fei_since 의 본문만 바꾼다 → 진입점·반환 모양은 그대로.
-- 적용 뒤 1회: select public.grm_backfill_wl_fei();
-- 비워 둔 명단: select * from public.grm_wl_fei_plan('-infinity') where reason <> 'ok';
-- 되돌리기: web/migrations/rollback/217_wl_fei_recipient_rule_down.sql (217 이 채운 행만 비우고 112 본문으로)

-- (A) 저장된 편지 → 한 줄 본문. 발췌가 아니라 전문을 읽는다(전문이 없을 때만 발췌).
create or replace function public.grm_wl_body_line(p_raw_json text)
returns text
language sql
immutable
set search_path = public
as $$
  select regexp_replace(
           translate(coalesce(nullif(j ->> 'wl_body_full', ''), j ->> 'wl_body_excerpt', ''),
                     chr(160) || chr(8239) || chr(8203), '  '),
           '\s+', ' ', 'g')
    from (select p_raw_json::jsonb as j) x;
$$;
revoke all on function public.grm_wl_body_line(text) from public, anon, authenticated;

-- (B) 본문 → 받는 회사의 FEI 와 판정. 번호가 한 가지일 때만 뒤의 판정으로 간다.
create or replace function public.grm_wl_fei_read(p_body text)
returns table (fei text, reason text)
language sql
immutable
set search_path = public
as $$
  with a as (
    -- 'FEI' 뒤의 모든 번호. "FEIs 1317759, 3003068822, and 3016117472" 처럼 이어 적은 번호도 센다.
    select array_agg(distinct n[1]) as v
      from regexp_matches(coalesce(p_body, ''),
             'FEI[^0-9]{0,25}([0-9]{5,}(?:(?:,? and |, )[0-9]{7,10}(?![0-9]))*)', 'g') m,
           regexp_matches(m[1], '([0-9]{5,})', 'g') n
  ),
  s as (
    select
      -- 회신 안내: "Identify your (written) response/correspondence/communications with … FEI n",
      --            "… refer to Warning Letter/case … and include/reference (your) FEI n"
      exists (select 1 from regexp_matches(p_body,
        '(?:[Ii]dentify your (?:[a-z]+ ){0,6}?(?:response|reply|correspondence|communications?)\y[^.]{0,120}?|\y[Rr]efer to (?:the |your )?(?:Warning Letter|Unique Identification|[Cc]ase)[^.]{0,90}?(?:include|include your|reference:?|and|and your) )\(?FEI[^0-9]{0,12}[0-9]{7,10}(?![0-9])'
        ) q) as reply,
      -- 첫 문장: "your drug manufacturing facility, 이름, (FDA Establishment Identifier (FEI)) n". 사이에 다른 회사를 끌어오는 말이 있으면 뺀다.
      exists (select 1 from regexp_matches(p_body,
        '\y[Yy]our (?:[a-z-]+ ){0,4}?(?:facility|establishment|firm|laboratory)(?:, | located at )([^;]{0,200}?)\(?FEI[^0-9]{0,12}[0-9]{7,10}(?![0-9])',
        'g') q
        where q[1] !~ '(Warning Letter|issued to|[Mm]anufactured (by|at)|contract manufactur|CMO|supplier|\yuses?\y)') as own,
      p_body ~ 'review of [^;]{0,200}?websites?\y[^;]{0,200}?FEI' as website
  )
  select case when r.reason = 'ok' then r.one end, r.reason
    from (
      select a.v[1] as one,
             case when a.v is null then 'none'
                  when cardinality(a.v) > 1 then 'multiple'
                  when a.v[1] !~ '^([0-9]{7}|[0-9]{10})$' then 'bad_length'
                  when s.website then 'website'
                  when not (s.reply or s.own) then 'no_sentence'
                  else 'ok' end as reason
        from a, s
    ) r;
$$;
revoke all on function public.grm_wl_fei_read(text) from public, anon, authenticated;

-- (C) 같은 번호의 FDA 자료(실사·483)와 이름·나라가 맞는가. 자료가 없으면 막지 않는다(편지 문장이 근거).
--     이름은 FDA 업체명의 첫 낱말이 편지의 회사 이름에 있거나, 앞 두 낱말이 본문에 있으면 맞는 것으로 본다.
create or replace function public.grm_wl_fei_conflict(p_fei text, p_firm text, p_country_key text, p_body text)
returns text
language sql
stable
set search_path = public
as $$
  with n as (
    select i.legal_name as nm, i.country_key as ck from public.fda_inspections i where i.fei_number = p_fei
    union
    select f.firm_name, f.country_key from public.findings f where f.source = 'FDA 483' and f.fei = p_fei
  ),
  w as (
    select ck, regexp_split_to_array(btrim(regexp_replace(regexp_replace(
                 lower(replace(replace(replace(coalesce(nm, ''), '&quot;', ''), '&#039;', ''), '&amp;', '&')),
                 '[.,''"&()]', '', 'g'), '[^a-z0-9]+', ' ', 'g')), ' ') as t
      from n
  ),
  k as (
    select regexp_replace(lower(coalesce(p_firm, '')), '[^a-z0-9]', '', 'g') as firm,
           regexp_replace(lower(coalesce(p_body, '')), '[^a-z0-9]', '', 'g') as body
  ),
  j as (
    select bool_or(w.t[1] <> '' and (
             strpos(k.firm, case when char_length(w.t[1]) >= 3 and w.t[1] <> 'the'
                                 then w.t[1] else w.t[1] || coalesce(w.t[2], '') end) > 0
             or strpos(k.body, w.t[1] || coalesce(w.t[2], '')) > 0)) as name_ok,
           bool_or(w.ck = p_country_key) as country_ok,
           bool_or(coalesce(w.ck, '') <> '') as country_known
      from w, k
  )
  select case when j.name_ok is null then null            -- 견줄 FDA 자료 없음
              when not j.name_ok then 'name'
              when coalesce(p_country_key, '') <> '' and j.country_known and j.country_ok is not true then 'country'
         end
    from j;
$$;
revoke all on function public.grm_wl_fei_conflict(text, text, text, text) from public, anon, authenticated;

-- (D) 편지마다의 판정(읽기만). p_since 뒤에 지적이 들어왔거나 **본문이 바뀐** 편지 중 빈 행이 있는 것.
create or replace function public.grm_wl_fei_plan(p_since timestamptz)
returns table (raw_signal_id text, firm_name text, empty_rows integer, fei text, reason text)
language sql
stable
set search_path = public
as $$
  with t as materialized (
    select f.raw_signal_id, min(f.firm_name) as firm_name, max(nullif(f.country_key, '')) as country_key,
           (count(*) - count(f.fei))::integer as empty_rows, min(f.fei) as fei_min, max(f.fei) as fei_max,
           max(f.ingested_at) filter (where f.fei is null) as last_in
      from public.findings f
     where f.source = 'FDA Warning Letter'
     group by f.raw_signal_id
    having count(*) > count(f.fei)
  ),
  b as materialized (
    select t.*, public.grm_wl_body_line(r.raw_json) as body
      from t join public.raw_signals r on r.raw_signal_id = t.raw_signal_id
     where strpos(r.raw_json, 'FEI') > 0
       and (t.last_in >= p_since
            or exists (select 1 from public.raw_signal_versions v
                        where v.raw_signal_id = t.raw_signal_id and v.valid_to >= p_since))
  ),
  x as materialized (
    select b.*, q.fei as read_fei, q.reason as read_reason
      from b cross join lateral public.grm_wl_fei_read(b.body) q
  ),
  y as (
    select x.*, case when x.read_reason <> 'ok' then x.read_reason
                     when x.fei_min is not null and (x.fei_min <> x.read_fei or x.fei_max <> x.read_fei) then 'filled_diff'
                     else coalesce(public.grm_wl_fei_conflict(x.read_fei, x.firm_name, x.country_key, x.body), 'ok') end as why
      from x
  )
  select y.raw_signal_id, y.firm_name, y.empty_rows, y.read_fei, y.why from y;
$$;
revoke all on function public.grm_wl_fei_plan(timestamptz) from public, anon, authenticated;

-- (E) 채우기 — 이름·인자·반환형은 110·112 그대로(매일 연결이 그대로 부른다). 빈 행만, 판정이 ok 인 편지만.
--     되돌릴 수 있게 채운 행을 axis_fix_backup(192)에 남긴다.
create or replace function public.grm_backfill_wl_fei_since(p_since timestamptz)
returns integer
language plpgsql
security invoker
set search_path = public
as $$
declare
  v_rows integer;
begin
  with p as materialized (
    select q.raw_signal_id, q.fei from public.grm_wl_fei_plan(p_since) q where q.reason = 'ok'
  ),
  u as (
    update public.findings f
       set fei = p.fei
      from p
     where f.raw_signal_id = p.raw_signal_id
       and f.source = 'FDA Warning Letter'
       and f.fei is null
    returning f.finding_id, f.fei
  )
  insert into public.axis_fix_backup (table_name, row_key, column_name, old_value, new_value, reason)
  select 'findings', u.finding_id, 'fei', null, u.fei, '217 wl_fei' from u;
  get diagnostics v_rows = row_count;
  return v_rows;
end;
$$;
revoke all on function public.grm_backfill_wl_fei_since(timestamptz) from public, anon, authenticated;

do $$
declare
  fn text;
begin
  if exists (select 1 from pg_roles where rolname = 'service_role') then
    foreach fn in array array['grm_wl_body_line(text)', 'grm_wl_fei_read(text)',
      'grm_wl_fei_conflict(text, text, text, text)', 'grm_wl_fei_plan(timestamptz)', 'grm_backfill_wl_fei_since(timestamptz)'] loop
      execute format('grant execute on function public.%s to service_role', fn);
    end loop;
  end if;
end;
$$;
