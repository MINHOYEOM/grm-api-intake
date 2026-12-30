-- 235 회원 알림 메일에 소식 줄을 싣는다 (미적용, 대표 승인 뒤). 번호는 파일 이름에만 적는다(바뀔 수 있음).
--
-- 앞선 것: 225 member_alert_inputs. 반환 열은 그대로이고 signals 의 각 줄에 칸을 더하기만 한다(가산).
--   더한 칸: title·title_en·kind·kind_en·src·src_en·published·due — 회원 화면 목록(member_signal_list_for)과 같은 값.
--   products = {name, name_en, n}: 해당하는 등록 회사 정상 제품의 이름 하나(가나다 첫째)와 수.
--     코드·이름이 정확히 맞은 제품(match.seqs). check_seqs('확인 필요')는 넣지 않는다. 회사 단위 처분·실사는 칸이 없다.
--     원료 규제(match 가 families·actives·excipients): 허가 자료의 원료 이름과 화면과 같은 규칙(member_ingr_hit)으로 맞춘다.
--       해당 제품이 없으면 {n: 0} — 발송 작업이 그 소식을 보내지 않는다(화면도 그 회원에게 보이지 않는다).
--   uses = true: 원료 규제에 등급·규격을 묻는 칸(asks)이 있어 해당 여부가 정해지지 않은 것 — 메일은 '해당 원료를 쓰는 제품'으로 적는다.
--   12-30: 옛 원칙 '회사·제품·공고 이름은 메일에 넣지 않는다'는 처리방침 예고문에 이 내용이 실리는 것을 전제로 거뒀다.
--   그대로인 것: 메일 주소(링크)·발송 기록 표·공개 실행 기록에는 이름을 남기지 않는다.
--   옛 발송 작업은 더한 칸을 읽지 않으므로 배포 순서와 상관없이 돈다.
-- confirmed 는 늘 빈 배열이다('확인함'을 화면에서 뺐다). 표 member_note 와 그 함수는 그대로 둔다.
-- 표 member_alert_mail 에는 여전히 제목·본문을 저장하지 않는다(열쇠·건수·시그널 id 만).

begin;

-- 원료 규제의 해당 제품 — 회원 화면(member-company-data.js judge·graded·ingrKey·parseIngr)과 같은 규칙. 두 쪽을 한 시험 자료로 견준다
-- (tests/member_ingr_match_cases.json: web/tests/test_member_company.py 와 tests/sql/member_alert_items.sql 이 함께 읽는다).
create or replace function public.member_ingr_key(p text)
returns text language sql immutable parallel safe set search_path = '' as $$
  -- 화면 ingrKey: 공백 정리 → NFKC → 소문자 → 공백·가운뎃점·붙임표 빼기. 글자 포함이 아니라 완전 일치로만 쓴다.
  select regexp_replace(lower(normalize(btrim(regexp_replace(coalesce(p, ''), '[\s\u3000]+', ' ', 'g')), NFKC)), '[\s·\-]', '', 'g')
$$;
create or replace function public.member_ingr_parts(p text)
returns table (name text, code text) language sql immutable parallel safe set search_path = '' as $$
  -- 화면 parseIngr: "[M007131]정제수|[M040043]글리세린" → (이름, 코드). 이름이 빈 조각은 버린다.
  select btrim(regexp_replace(m[2], '[\s\u3000]+', ' ', 'g')), nullif(m[1], '')
    from unnest(string_to_array(btrim(regexp_replace(coalesce(p, ''), '[\s\u3000]+', ' ', 'g')), '|')) x(part)
    cross join lateral regexp_match(x.part, '^\s*(?:\[([^\]]*)\])?\s*(.+)$') m
   where m is not null and public.member_ingr_key(m[2]) <> ''
$$;
create or replace function public.member_ingr_graded(p_name text, p_stems jsonb)
returns boolean language sql immutable parallel safe set search_path = '' as $$
  -- 화면 graded: 괄호를 뺀 이름이 가장 긴 줄기로 시작하고, 나머지가 등급 표기(타입·type + 숫자·영문)뿐인 것
  select coalesce((
    select substr(k.v, char_length(b.s) + 1) ~ '^(타입|type)?[0-9a-z]*$'
      from (select regexp_replace(public.member_ingr_key(p_name), '[()\[\]]', '', 'g') as v) k
      cross join lateral (
        select public.member_ingr_key(st) as s
          from jsonb_array_elements_text(case when jsonb_typeof(p_stems) = 'array' then p_stems else '[]'::jsonb end) st
         where public.member_ingr_key(st) <> '' and left(k.v, char_length(public.member_ingr_key(st))) = public.member_ingr_key(st)
         order by char_length(public.member_ingr_key(st)) desc limit 1) b), false)
$$;
create or replace function public.member_ingr_rule(p_match jsonb)
returns boolean language sql immutable parallel safe set search_path = '' as $$
  -- 원료 이름으로 맞추는 소식. 제형(form)까지 맞추는 것은 화면이 제품 이름의 제형을 읽어야 해서 여기서 다루지 않는다(해당 제품 칸 없음).
  select coalesce((jsonb_typeof(p_match -> 'actives') = 'array' or jsonb_typeof(p_match -> 'excipients') = 'array'
          or (jsonb_typeof(p_match -> 'families') = 'array' and jsonb_array_length(p_match -> 'families') > 0))
         and not (p_match ? 'form'), false)
$$;
create or replace function public.member_ingr_hit(p_match jsonb, p_main text, p_ingr text)
returns boolean language sql immutable parallel safe set search_path = '' as $$
  -- 화면 judge 의 성분 갈래: 주성분은 actives 가 있을 때만, 첨가제는 excipients 나 families 가 있을 때만 본다.
  -- 이름 완전 일치, 성분 코드(codes), 계열(families) 가운데 하나. 첨가제 칸이 빈 제품은 모르는 것이라 해당으로 치지 않는다.
  with c as (select array(select jsonb_array_elements_text(case when jsonb_typeof(p_match -> 'codes') = 'array' then p_match -> 'codes' else '[]'::jsonb end)) as codes),
  fam as (select case when jsonb_typeof(p_match -> 'families') = 'array' then p_match -> 'families' else '[]'::jsonb end as f)
  select (jsonb_typeof(p_match -> 'actives') = 'array' and exists (
            select 1 from public.member_ingr_parts(p_main) a, c
             where public.member_ingr_key(a.name) in (select public.member_ingr_key(x) from jsonb_array_elements_text(p_match -> 'actives') x)
                or a.code = any(c.codes)))
      or ((jsonb_typeof(p_match -> 'excipients') = 'array' or jsonb_array_length((select f from fam)) > 0) and exists (
            select 1 from public.member_ingr_parts(p_ingr) e, c
             where public.member_ingr_key(e.name) in (select public.member_ingr_key(x) from jsonb_array_elements_text(
                     case when jsonb_typeof(p_match -> 'excipients') = 'array' then p_match -> 'excipients' else '[]'::jsonb end) x)
                or e.code = any(c.codes)
                or exists (select 1 from jsonb_array_elements((select f from fam)) ff where public.member_ingr_graded(e.name, ff -> 'stems'))))
$$;
revoke all on function public.member_ingr_key(text), public.member_ingr_parts(text), public.member_ingr_graded(text, jsonb),
  public.member_ingr_rule(jsonb), public.member_ingr_hit(jsonb, text, text) from public, anon, authenticated;
grant execute on function public.member_ingr_key(text), public.member_ingr_parts(text), public.member_ingr_graded(text, jsonb),
  public.member_ingr_rule(jsonb), public.member_ingr_hit(jsonb, text, text) to service_role;

create or replace function public.member_alert_inputs(p_after uuid default null, p_limit integer default 20)
returns table (user_id uuid, lang text, since date, signals jsonb, active jsonb, seen jsonb,
               confirmed jsonb, told jsonb, lost jsonb, starts jsonb)
language sql stable security definer set search_path = '' as $$
  with who as (
    select m.user_id as uid, p.lang, p.enabled_at, greatest(max(m.created_at), p.enabled_at) as joined
      from public.member_item m
      join public.member_alert_pref p on p.user_id = m.user_id and p.enabled
      join auth.users u on u.id = m.user_id and u.email_confirmed_at is not null
     where m.kind = 'company' and (p_after is null or m.user_id > p_after)
     group by m.user_id, p.lang, p.enabled_at order by m.user_id
     limit least(greatest(coalesce(p_limit, 20), 1), 100)
  ), firm as (
    -- 회사마다의 시작 = 켠 때와 그 회사를 등록한 때 가운데 늦은 쪽(허가번호가 여럿이면 마지막 것). 회사를 더해도 다른 회사의 시작은 그대로다.
    select w.uid, split_part(m.item_key, '|', 1) as k, greatest(max(m.created_at), w.enabled_at) as start_at
      from who w join public.member_item m on m.user_id = w.uid and m.kind = 'company'
     group by w.uid, split_part(m.item_key, '|', 1), w.enabled_at
  ), sig as materialized (
    -- 줄의 시작 = 걸린 등록 회사(firm_keys) 가운데 가장 먼저 시작한 회사. 회사를 모르는 줄은 회원의 시작(joined).
    select w.uid, s.item, coalesce((select min(f.start_at) from firm f where f.uid = w.uid
             and case when jsonb_typeof(s.item -> 'firm_keys') = 'array' then s.item -> 'firm_keys' ? f.k end), w.joined) as start_at
      from who w cross join lateral jsonb_array_elements(public.member_signal_list_for(w.uid) -> 'items') s(item)
  ), mine as (
    -- 원료 규제의 해당 제품을 찾을 등록 회사 정상 제품 — 회사 규칙은 member_signal_list_for 의 firms·prods 와 같다
    select w.uid, i.item_seq, i.item_name, i.item_eng_name, i.main_ingr_raw, i.ingr_raw
      from who w
      join public.member_item m on m.user_id = w.uid and m.kind = 'company'
      join public.mfds_permit_item i on i.entp_key = split_part(m.item_key, '|', 1)
       and (coalesce(i.entp_no, '-') = split_part(m.item_key, '|', 2)
            or (split_part(m.item_key, '|', 2) = '-' and (select count(distinct coalesce(j.entp_no, '-')) from public.mfds_permit_item j
                                                           where j.entp_key = i.entp_key) = 1))
     where btrim(i.cancel_name) = '정상'
  ), seqs as (
    select distinct g.uid, q.seq
      from sig g cross join lateral (
        select jsonb_array_elements_text(coalesce(g.item #> '{match,seqs}', '[]'::jsonb))
        union all select jsonb_array_elements_text(coalesce(g.item #> '{match,check_seqs}', '[]'::jsonb))) q(seq)
  )
  select w.uid, w.lang, (w.joined at time zone 'Asia/Seoul')::date,
    coalesce((select jsonb_agg(jsonb_strip_nulls(jsonb_build_object('id', g.item -> 'id', 'kind_code', g.item -> 'kind_code', 'match', g.item -> 'match',
          -- 235: 메일의 소식 줄(제목은 원문 그대로, 기관·종류·공개일). 회원 화면 목록과 같은 값이다.
          'title', g.item -> 'title', 'title_en', g.item -> 'title_en', 'kind', g.item -> 'kind', 'kind_en', g.item -> 'kind_en',
          'src', g.item -> 'src', 'src_en', g.item -> 'src_en', 'published', g.item -> 'published', 'due', g.item -> 'due',
          'products', case
            when jsonb_array_length(coalesce(g.item #> '{match,seqs}', '[]'::jsonb)) > 0 then
              (select case when count(*) > 0 then jsonb_build_object('name', (array_agg(i.item_name order by i.item_name, i.item_seq))[1],
                                'name_en', (array_agg(nullif(btrim(i.item_eng_name), '') order by i.item_name, i.item_seq))[1], 'n', count(distinct i.item_seq)) end
                 from jsonb_array_elements_text(coalesce(g.item #> '{match,seqs}', '[]'::jsonb)) ms(seq)
                 join public.mfds_permit_item i on i.item_seq = ms.seq)
            when public.member_ingr_rule(g.item -> 'match') then
              (select jsonb_build_object('name', (array_agg(i.item_name order by i.item_name, i.item_seq))[1],
                                'name_en', (array_agg(nullif(btrim(i.item_eng_name), '') order by i.item_name, i.item_seq))[1], 'n', count(distinct i.item_seq))
                 from mine i where i.uid = w.uid and public.member_ingr_hit(g.item -> 'match', i.main_ingr_raw, i.ingr_raw)) end,
          'uses', case when public.member_ingr_rule(g.item -> 'match') and jsonb_typeof(g.item -> 'asks') = 'array'
                        and jsonb_array_length(g.item -> 'asks') > 0 then true end))
        || case when g.item ? 'stages' then jsonb_build_object('stages', g.item -> 'stages') else '{}'::jsonb end)
      from sig g where g.uid = w.uid), '[]'::jsonb),
    coalesce((select jsonb_agg(q.seq) from seqs q join public.mfds_permit_item i on i.item_seq = q.seq
      where q.uid = w.uid and btrim(i.cancel_name) = '정상'), '[]'::jsonb),
    -- 그 회사를 등록하고 알림을 켜기 전부터 있던 시그널은 화면에서 본 것이다. 오래된 것은 기록을 지운 뒤에도 새것이 되지 않게 함께 뺀다.
    -- 들어온 때는 목록의 added_at, 없으면 시그널 표의 created_at. 둘 다 모르면 새것으로 치지 않는다(과거 회수·처분이 한꺼번에 나가지 않게).
    -- 회수·처분은 공개된 지 90일이 넘었으면 늦게 들어왔어도 새것이 아니다(옛 자료를 채워 넣은 것).
    -- 실사(inspection)는 줄의 시작(start_at)이 든 날(KST)부터 공개된 것만 새것이다. 공개일(식약처 게시판 등록일)을 모르면 새것으로 치지 않는다.
    coalesce((select jsonb_agg(g.item -> 'id') from sig g
      left join public.mfds_member_signal d on d.id = g.item ->> 'id'
      cross join lateral (select coalesce((g.item ->> 'added_at')::timestamptz, d.created_at) as at) a
      where g.uid = w.uid and (a.at is null or a.at <= g.start_at or a.at < now() - interval '330 days'
        or (g.item ->> 'kind_code' in ('recall', 'action')
            and left(g.item ->> 'published', 10) < ((now() at time zone 'Asia/Seoul')::date - 90)::text)
        or (g.item ->> 'kind_code' = 'inspection'
            and coalesce(left(g.item ->> 'published', 10), '') < ((g.start_at at time zone 'Asia/Seoul')::date)::text))), '[]'::jsonb),
    -- 235: '확인함'을 화면에서 뺐다(12-30). 칸은 남기고 늘 빈 배열이다 — 발송 작업이 member_note 를 읽지 않는다.
    '[]'::jsonb,
    coalesce((select jsonb_agg(distinct k) from public.member_alert_mail a, unnest(a.keys) k
      where a.user_id = w.uid and a.status in ('sending', 'sent', 'delivered')), '[]'::jsonb),
    coalesce((select jsonb_agg(distinct k) from public.member_alert_mail a, unnest(a.keys) k
      where a.user_id = w.uid and a.status in ('bounced', 'blocked')), '[]'::jsonb),
    -- 품목마다의 시작한 날: 그 품목 회사의 시작. 지난 기한은 이 날 뒤의 것만 알린다.
    coalesce((select jsonb_object_agg(q.seq, (f.start_at at time zone 'Asia/Seoul')::date)
      from seqs q join public.mfds_permit_item i on i.item_seq = q.seq join firm f on f.uid = q.uid and f.k = i.entp_key
      where q.uid = w.uid), '{}'::jsonb)
  from who w
  order by w.uid
$$;

revoke all on function public.member_alert_inputs(uuid, integer) from public, anon, authenticated, service_role;
grant execute on function public.member_alert_inputs(uuid, integer) to service_role;

commit;
