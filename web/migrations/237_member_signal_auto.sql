-- 237 규제 공고를 허가 제품에 저절로 잇는 시그널 (미적용)
--
-- 앞선 것: 224(시그널 표)·233(member_signal_list_for 의 지금 본문, md5 c64c699dd6fd42d4f3dbdf1f5ef40bd0).
-- 넣는 길은 하나: product_change_auto.py --apply → mfds_member_signal_auto_load. 사람이 적는 정본(224 load)과 서로 건드리지 않는다.
--   origin = 'canon' 정본 · 'auto' 저절로 이은 것. id 는 'auto:<문서 번호>'.
-- 이 함수가 지키는 것(코드가 틀려도 표에서 한 번 더 막는다)
--   - 원문 주소는 https, 공고일은 오늘까지, 대상 품목은 모두 허가 자료(mfds_permit_item)에 있어야 한다. 하나라도 없으면 그 글 전체를 넣지 않는다.
--   - 제품명·업체명은 보내지 않고 허가 자료에서 채운다.
--   - 처음 들어온 때(created_at)는 다시 넣어도 그대로다. p_backfill 이면 공고일로 적어 옛 글이 '새 시그널' 메일로 나가지 않는다.
--   - 끈 시그널(active=false)은 다시 넣어도 켜지지 않는다(갱신 기한 묶음만 예외).
--   - 갱신 기한(kind_code renewal)은 '새 시그널' 메일로 나가지 않는다(created_at 을 1970년으로). 기한 알림 90·30·7일 전만 나간다.
-- 메일(225·236)은 고치지 않는다: 이 표와 목록 함수를 그대로 읽는다.
-- 되돌리기: rollback/237_member_signal_auto_down.sql

begin;

alter table public.mfds_member_signal add column if not exists origin text not null default 'canon'
  check (origin in ('canon', 'auto'));
alter table public.mfds_member_signal drop constraint if exists mfds_member_signal_kind_code_check;
alter table public.mfds_member_signal add constraint mfds_member_signal_kind_code_check
  check (kind_code in ('reevaluation', 'ingredient', 'recall', 'action', 'notice', 'renewal'));
alter table public.mfds_member_signal drop constraint if exists mfds_member_signal_origin_id_check;
alter table public.mfds_member_signal add constraint mfds_member_signal_origin_id_check
  check ((origin = 'auto') = (id like 'auto:%') and (origin = 'canon' or (url is not null and match_by = 'seqs')));
-- 이어진 성분 이름(허가 자료에 적힌 그대로). 품목 목록이 있는 공고는 비어 있다.
alter table public.mfds_member_signal_target add column if not exists via text[] not null default '{}';

-- 정본 적재와 셈은 정본만 본다(224 본문에서 origin 조건만 더했다).
create or replace function public.mfds_member_signal_counts()
returns jsonb
language sql
stable
security definer
set search_path = public
as $$
  select coalesce(jsonb_agg(jsonb_build_object(
           'id', s.id,
           'rows', (select count(*) from public.mfds_member_signal_target t where t.signal_id = s.id),
           'fingerprint', s.fingerprint,
           'computed', public.mfds_member_signal_fingerprint(s.id)) order by s.id), '[]'::jsonb)
    from public.mfds_member_signal s
   where s.active and s.origin = 'canon';
$$;

create or replace function public.mfds_member_signal_load(p_signals jsonb)
returns jsonb
language plpgsql
security definer
set search_path = public
set statement_timeout = '30s'
as $$
declare
  e        jsonb;
  sig      public.mfds_member_signal;
  ids      text[];
  missing  text[];
  n_new    integer;
  n_old    integer;
  n_chg    integer := 0;
  n_same   integer := 0;
begin
  if p_signals is null or jsonb_typeof(p_signals) <> 'array' or jsonb_array_length(p_signals) = 0 then
    raise exception 'mfds_member_signal_load: 자료가 비었다';
  end if;
  select array_agg(x->'signal'->>'id') into ids from jsonb_array_elements(p_signals) x;
  if array_position(ids, null) is not null then
    raise exception 'mfds_member_signal_load: id 없는 시그널';
  end if;
  if (select count(distinct v) from unnest(ids) v) <> cardinality(ids) then
    raise exception 'mfds_member_signal_load: 같은 id 가 두 번';
  end if;
  if exists (select 1 from unnest(ids) v where v like 'auto:%') then
    raise exception 'mfds_member_signal_load: 자동 시그널 번호는 정본에 쓸 수 없다';
  end if;
  select array_agg(s.id order by s.id) into missing
    from public.mfds_member_signal s where s.active and s.origin = 'canon' and s.id <> all(ids);
  if missing is not null then
    raise exception 'mfds_member_signal_load: 정본에 없는 시그널이 표에 있다: %', missing;
  end if;

  for e in select * from jsonb_array_elements(p_signals) loop
    sig := jsonb_populate_record(null::public.mfds_member_signal, e->'signal');
    n_new := jsonb_array_length(coalesce(e->'targets', '[]'::jsonb));
    select count(*) into n_old from public.mfds_member_signal_target t where t.signal_id = sig.id;
    if n_new < n_old then
      raise exception 'mfds_member_signal_load: 대상 줄이 준다 % (% → %)', sig.id, n_old, n_new;
    end if;

    insert into public.mfds_member_signal as m (
      id, kind_code, kind, kind_en, src, src_en, title, title_en, summary, summary_en, published, url, ref,
      due, due_label, due_label_en, stages, asks, steps, steps_for, steps_for_en, refs,
      match_by, match_rule, source_name, fingerprint, active)
    values (
      sig.id, sig.kind_code, sig.kind, sig.kind_en, sig.src, sig.src_en, sig.title, sig.title_en, sig.summary,
      sig.summary_en, sig.published, sig.url, sig.ref, sig.due, sig.due_label, sig.due_label_en, sig.stages,
      sig.asks, sig.steps, sig.steps_for, sig.steps_for_en, sig.refs, sig.match_by, sig.match_rule,
      sig.source_name, sig.fingerprint, sig.active)
    on conflict (id) do update set
      kind_code = excluded.kind_code, kind = excluded.kind, kind_en = excluded.kind_en, src = excluded.src,
      src_en = excluded.src_en, title = excluded.title, title_en = excluded.title_en, summary = excluded.summary,
      summary_en = excluded.summary_en, published = excluded.published, url = excluded.url, ref = excluded.ref,
      due = excluded.due, due_label = excluded.due_label, due_label_en = excluded.due_label_en,
      stages = excluded.stages, asks = excluded.asks, steps = excluded.steps, steps_for = excluded.steps_for,
      steps_for_en = excluded.steps_for_en, refs = excluded.refs, match_by = excluded.match_by,
      match_rule = excluded.match_rule, source_name = excluded.source_name, fingerprint = excluded.fingerprint,
      active = excluded.active
    -- 같은 내용이면 줄을 고쳐 쓰지 않는다(정본 JSON·mfds_reeval.py 가 바뀔 때마다 돌아도 쓰기 0)
     where (m.kind_code, m.kind, m.kind_en, m.src, m.src_en, m.title, m.title_en, m.summary, m.summary_en, m.published, m.url, m.ref, m.due, m.due_label, m.due_label_en, m.stages, m.asks, m.steps, m.steps_for, m.steps_for_en, m.refs, m.match_by, m.match_rule, m.source_name, m.fingerprint, m.active)
       is distinct from (excluded.kind_code, excluded.kind, excluded.kind_en, excluded.src, excluded.src_en, excluded.title, excluded.title_en, excluded.summary, excluded.summary_en, excluded.published, excluded.url, excluded.ref, excluded.due, excluded.due_label, excluded.due_label_en, excluded.stages, excluded.asks, excluded.steps, excluded.steps_for, excluded.steps_for_en, excluded.refs, excluded.match_by, excluded.match_rule, excluded.source_name, excluded.fingerprint, excluded.active);

    if n_new = n_old and public.mfds_member_signal_fingerprint(sig.id) is not distinct from sig.fingerprint then
      n_same := n_same + 1;
      continue;
    end if;
    delete from public.mfds_member_signal_target t where t.signal_id = sig.id;
    insert into public.mfds_member_signal_target (signal_id, grp, no, item_seq, item_name, entp_name, entp_key, name_key)
    select sig.id, coalesce(t->>'grp', ''), (t->>'no')::integer, t->>'item_seq', t->>'item_name',
           t->>'entp_name', t->>'entp_key', t->>'name_key'
      from jsonb_array_elements(coalesce(e->'targets', '[]'::jsonb)) t;
    if public.mfds_member_signal_fingerprint(sig.id) is distinct from sig.fingerprint then
      raise exception 'mfds_member_signal_load: 넣은 뒤 지문이 정본과 다르다 %', sig.id;
    end if;
    n_chg := n_chg + 1;
  end loop;

  return jsonb_build_object('targets_changed', n_chg, 'targets_same', n_same,
                            'signals', public.mfds_member_signal_counts());
end;
$$;

-- p_signals: [{signal: {칸}, targets: [{"s": 품목기준코드, "v": [성분 이름]}]}]
create or replace function public.mfds_member_signal_auto_load(p_signals jsonb, p_backfill boolean default false)
returns jsonb
language plpgsql
security definer
set search_path = public
set statement_timeout = '60s'
as $$
declare
  e      jsonb;
  sig    public.mfds_member_signal;
  n_want integer;
  n_got  integer;
  n_new  integer := 0;
  n_chg  integer := 0;
  n_same integer := 0;
  is_new boolean;
  fp     text;
begin
  if p_signals is null or jsonb_typeof(p_signals) <> 'array' then
    raise exception 'mfds_member_signal_auto_load: 배열이 아니다';
  end if;
  for e in select * from jsonb_array_elements(p_signals) loop
    sig := jsonb_populate_record(null::public.mfds_member_signal, e->'signal');
    if sig.id is null or sig.id not like 'auto:%' then
      raise exception 'mfds_member_signal_auto_load: 번호가 auto: 로 시작하지 않는다';
    end if;
    if sig.published > (now() at time zone 'Asia/Seoul')::date then
      raise exception 'mfds_member_signal_auto_load: 공고일이 오늘보다 뒤다 %', sig.id;
    end if;
    select count(*), count(distinct t->>'s') into n_want, n_got from jsonb_array_elements(coalesce(e->'targets', '[]'::jsonb)) t;
    if n_want = 0 or n_want <> n_got then
      raise exception 'mfds_member_signal_auto_load: 대상이 없거나 겹친다 %', sig.id;
    end if;
    select count(*) into n_got from jsonb_array_elements(e->'targets') t join public.mfds_permit_item i on i.item_seq = t->>'s';
    if n_got <> n_want then
      raise exception 'mfds_member_signal_auto_load: 허가 자료에 없는 품목이 있다 % (% / %)', sig.id, n_got, n_want;
    end if;
    select not exists (select 1 from public.mfds_member_signal m where m.id = sig.id) into is_new;

    insert into public.mfds_member_signal as m (
      id, origin, kind_code, kind, kind_en, src, src_en, title, title_en, summary, summary_en, published, url,
      due, due_label, due_label_en, stages, match_by, match_rule, source_name, fingerprint, created_at)
    values (
      sig.id, 'auto', sig.kind_code, sig.kind, sig.kind_en, sig.src, sig.src_en, sig.title, sig.title_en, coalesce(sig.summary, ''),
      sig.summary_en, sig.published, sig.url, sig.due, sig.due_label, sig.due_label_en, coalesce(sig.stages, '[]'::jsonb),
      'seqs', coalesce(sig.match_rule, '{}'::jsonb), sig.source_name, sig.fingerprint,
      case when sig.kind_code = 'renewal' then to_timestamp(0) when p_backfill then sig.published::timestamp at time zone 'Asia/Seoul' else now() end)
    on conflict (id) do update set
      kind_code = excluded.kind_code, kind = excluded.kind, kind_en = excluded.kind_en, src = excluded.src, src_en = excluded.src_en,
      title = excluded.title, title_en = excluded.title_en, summary = excluded.summary, summary_en = excluded.summary_en,
      published = case when excluded.kind_code = 'renewal' then m.published else excluded.published end,
      url = excluded.url, due = excluded.due, due_label = excluded.due_label,
      due_label_en = excluded.due_label_en, stages = excluded.stages, match_rule = excluded.match_rule,
      source_name = excluded.source_name, fingerprint = excluded.fingerprint
     where (m.kind_code, m.kind, m.kind_en, m.src, m.src_en, m.title, m.title_en, m.summary, m.summary_en,
            case when m.kind_code = 'renewal' then excluded.published else m.published end, m.url,
            m.due, m.due_label, m.due_label_en, m.stages, m.match_rule, m.source_name, m.fingerprint)
       is distinct from (excluded.kind_code, excluded.kind, excluded.kind_en, excluded.src, excluded.src_en, excluded.title,
            excluded.title_en, excluded.summary, excluded.summary_en, excluded.published, excluded.url, excluded.due,
            excluded.due_label, excluded.due_label_en, excluded.stages, excluded.match_rule, excluded.source_name, excluded.fingerprint);

    -- 갱신 기한 묶음은 품목이 다 빠져 꺼졌다가 다시 생길 수 있다. 그 밖의 끈 시그널은 켜지 않는다.
    update public.mfds_member_signal s set active = true where s.id = sig.id and s.kind_code = 'renewal' and not s.active;

    fp := public.mfds_member_signal_fingerprint(sig.id);
    if fp is not distinct from sig.fingerprint
       and not exists (select t->>'s', coalesce(t->'v', '[]'::jsonb) from jsonb_array_elements(e->'targets') t
                       except select o.item_seq, to_jsonb(o.via) from public.mfds_member_signal_target o where o.signal_id = sig.id) then
      n_same := n_same + 1;
      continue;
    end if;
    delete from public.mfds_member_signal_target t where t.signal_id = sig.id;
    insert into public.mfds_member_signal_target (signal_id, grp, no, item_seq, item_name, entp_name, entp_key, name_key, via)
    select sig.id, '', t.n::integer, i.item_seq, i.item_name, i.entp_name, i.entp_key, public.mfds_name_key(i.item_name),
           array(select jsonb_array_elements_text(coalesce(t.v->'v', '[]'::jsonb)))
      from jsonb_array_elements(e->'targets') with ordinality t(v, n)
      join public.mfds_permit_item i on i.item_seq = t.v->>'s';
    if public.mfds_member_signal_fingerprint(sig.id) is distinct from sig.fingerprint then
      raise exception 'mfds_member_signal_auto_load: 넣은 뒤 지문이 다르다 %', sig.id;
    end if;
    if is_new then n_new := n_new + 1; else n_chg := n_chg + 1; end if;
  end loop;
  return jsonb_build_object('new', n_new, 'changed', n_chg, 'same', n_same);
end;
$$;

-- 끄기: 틀린 것이 나왔을 때(번호를 주고), 또는 갱신 기한처럼 묶음 전체를 다시 받을 때(p_prefix 안에서 p_keep 에 없는 것).
create or replace function public.mfds_member_signal_auto_off(p_ids text[] default null, p_prefix text default null, p_keep text[] default null)
returns integer
language plpgsql
security definer
set search_path = public
as $$
declare n integer;
begin
  if (p_ids is null) = (p_prefix is null) or (p_prefix is not null and (p_prefix not like 'auto:_%:' or coalesce(cardinality(p_keep), 0) = 0)) then
    raise exception 'mfds_member_signal_auto_off: 번호 목록이나 묶음 가운데 하나';
  end if;
  update public.mfds_member_signal s set active = false
   where s.origin = 'auto' and s.active
     and (s.id = any(p_ids) or (starts_with(s.id, p_prefix) and s.id <> all(p_keep)));
  get diagnostics n = row_count;
  return n;
end;
$$;

revoke all on function public.mfds_member_signal_auto_load(jsonb, boolean) from public, anon, authenticated;
revoke all on function public.mfds_member_signal_auto_off(text[], text, text[]) from public, anon, authenticated;
grant execute on function public.mfds_member_signal_auto_load(jsonb, boolean) to service_role;
grant execute on function public.mfds_member_signal_auto_off(text[], text, text[]) to service_role;

-- 233 본문에서 확인 시각 두 줄과 auto·via 칸만 더했다. 반환 모양은 가산이다.
create or replace function public.member_signal_list_for(p_user uuid, p_entp_key text default null)
returns jsonb
language sql
stable
security definer
set search_path = public
set statement_timeout = '5s'
as $$
  with firms as (
    select split_part(m.item_key, '|', 1) as k, split_part(m.item_key, '|', 2) as no
      from public.member_item m
     where p_entp_key is null and m.user_id = p_user and m.kind = 'company'
     -- 줄 수로 자르지 않는다: 한 회사가 허가번호 여럿이면 줄이 5개를 넘는다(회사 5곳 상한은 221 이 지킨다).
  ), prods as (
    select i.item_seq, i.entp_key, public.mfds_name_key(i.item_name) as nk,
           public.mfds_ingr_norm(coalesce(i.main_ingr_raw, '') || '|' || coalesce(i.ingr_raw, '')) as ingr
      from public.mfds_permit_item i
      -- 허가번호가 빈 품목은 222 가 null 로 둔다. 221 회사 키는 번호 칸을 비울 수 없어 '업체 키|-' 로 받는다.
      join firms f on i.entp_key = f.k
                  and (coalesce(i.entp_no, '-') = f.no
                       -- '키|-' 로 등록(찾기 후보로 등록했다가 뒤에 허가가 생긴 회사 등): 그 키의 허가번호가 하나뿐일 때만 잇는다.
                       or (f.no = '-' and (select count(distinct coalesce(j.entp_no, '-')) from public.mfds_permit_item j
                                            where j.entp_key = f.k) = 1))
    union all
    -- 등록 전 미리 보기: 후보 업체 키 하나의 제품 전부(허가번호 모두). 저장·기록하지 않는다. 로그인 확인은 바깥 함수.
    -- 두 갈래를 or 로 묶으면 색인(entp_key, entp_no)을 못 타 허가 표 전체를 읽는다. 값이 있으면 firms 는 비어 겹치지 않는다.
    select i.item_seq, i.entp_key, public.mfds_name_key(i.item_name),
           public.mfds_ingr_norm(coalesce(i.main_ingr_raw, '') || '|' || coalesce(i.ingr_raw, ''))
      from public.mfds_permit_item i
     where p_entp_key is not null and i.entp_key = p_entp_key
  ), fkeys as (
    -- 회사 단위로 잇는 열쇠: 허가 제품이 아니라 등록한(미리 보는) 회사 키. 허가 제품이 0개인 회사도 여기서 잡힌다.
    select f.k from firms f where f.k <> ''
    union
    select p_entp_key where coalesce(p_entp_key, '') <> ''
  ), hits as (
    select t.signal_id, 'seqs'::text as how, p.item_seq, p.entp_key as k
      from public.mfds_member_signal_target t join prods p on t.item_seq = p.item_seq
    union
    select t.signal_id, 'check_seqs', p.item_seq, p.entp_key
      from public.mfds_member_signal_target t
      join prods p on t.item_seq is null and t.entp_key is not null
                  and t.name_key = p.nk and t.entp_key = p.entp_key
  ), fam as (
    -- 등록 회사마다 exists(처음 맞는 제품에서 멈춘다). 회사 5곳 상한이라 최대 5번.
    select s.id, pk.k
      from public.mfds_member_signal s
     cross join (select distinct p.entp_key as k from prods p) pk
     where s.active and s.match_by = 'families'
       and exists (select 1
                     from prods p,
                          jsonb_array_elements(s.match_rule -> 'families') f,
                          jsonb_array_elements_text(f -> 'stems') st
                    where p.entp_key = pk.k
                      and char_length(public.mfds_ingr_norm(st)) >= 2
                      and strpos(p.ingr, public.mfds_ingr_norm(st)) > 0)
  ), own_link as (
    -- 등록 회사 제품에 이어진 회수·처분(223). code·name = 그 제품, check = 같은 업체 제품 후보가 여럿(확인 필요).
    select sp.raw_signal_id,
           jsonb_agg(distinct sp.item_seq) filter (where sp.basis in ('code', 'name')) as seqs,
           jsonb_agg(distinct sp.item_seq) filter (where sp.basis = 'check') as check_seqs,
           -- 원문의 업체가 이 회사가 아니면(코드가 다른 회사 것) 원문 업체명을 그대로 보인다
           jsonb_agg(distinct sp.firm_name) filter (where sp.firm_name <> ''
                                                     and public.mfds_entp_key(sp.firm_name) is distinct from p.entp_key) as other_firms,
           jsonb_agg(distinct p.entp_key) as keys
      from public.mfds_signal_product sp
      join prods p on p.item_seq = sp.item_seq
     group by sp.raw_signal_id
  ), own_scope as (
    -- 그 회사가 받은 처분 가운데 제품 이름 없이 회사·적합판정·제형 전체에 미치는 것
    select sc.raw_signal_id, sc.scopes, sc.forms, public.mfds_entp_key(sc.firm_name) as k
      from public.mfds_signal_scope sc
     where sc.source_kind = 'admin-action'
       and sc.scopes && array['firm', 'gmp_cert', 'dosage_form']::text[]
       and public.mfds_entp_key(sc.firm_name) in (select k from fkeys)
  ), own_unlisted as (
    -- 등록 회사 자신의 제품인데 허가 자료에서 이 회사 품목으로 찾지 못한 것: 품목코드가 허가 표에 없거나(223 basis code),
    -- 품목을 못 찾았거나(none), 코드가 허가 표에서 다른 회사 것인 줄(check). 이 회사 허가 품목이면 own_link 몫이다.
    select sp.raw_signal_id,
           jsonb_agg(distinct sp.mention order by sp.mention) filter (where sp.mention <> '') as names,
           jsonb_agg(distinct public.mfds_entp_key(sp.firm_name)) as keys
      from public.mfds_signal_product sp
     where sp.firm_name <> ''
       and public.mfds_entp_key(sp.firm_name) <> ''
       and public.mfds_entp_key(sp.firm_name) in (select k from fkeys)
       and not exists (select 1 from public.mfds_permit_item i
                        where i.item_seq = sp.item_seq and i.entp_key = public.mfds_entp_key(sp.firm_name))
     group by sp.raw_signal_id
  ), own_insp as (
    -- 등록 회사 이름의 제조소가 받은 식약처 GMP 실사(지적 줄은 운영 색인 (source, document_type, …) 로 1천여 줄만 읽는다)
    select f.raw_signal_id,
           min(f.firm_name) as site,
           max(f.inspection_date) filter (where f.inspection_date ~ '^\d{4}-\d{2}-\d{2}$') as inspected_on,
           count(*) as n_all,
           count(*) filter (where f.finding_text_ko <> '' or f.finding_language = 'KO') as n_pub,
           min(nullif(f.document_id, '')) as document_id,
           jsonb_agg(distinct public.mfds_entp_key(f.firm_name)) as keys
      from public.findings f
     where f.source = 'MFDS' and f.document_type = 'gmp-inspection'
       and f.scope_status = 'ok' and f.review_status <> 'rejected'
       and coalesce(f.firm_name, '') <> ''
       and public.mfds_entp_key(f.firm_name) in (select k from fkeys)
     group by f.raw_signal_id
  ), insp_all as (
    select r.raw_signal_id, r.title, r.published_date, r.official_url, r.ingested_at,
           i.site, i.inspected_on, i.n_all, i.n_pub, i.document_id, i.keys
      from own_insp i
      join public.raw_signals r on r.raw_signal_id = i.raw_signal_id
     where r.source = 'MFDS' and r.source_kind = 'gmp-inspection'
       and r.published_date ~ '^\d{4}-\d{2}-\d{2}$'
  ), own_all as (
    select r.raw_signal_id, r.source_kind, r.title, r.published_date, r.official_url, r.ingested_at,
           l.seqs, l.check_seqs, l.other_firms, o.scopes, o.forms, (u.raw_signal_id is not null) as unlisted, u.names as unlisted_names,
           (select jsonb_agg(distinct z.k order by z.k)
              from (select jsonb_array_elements_text(l.keys) union select o.k
                    union select jsonb_array_elements_text(u.keys)) z(k)
             where coalesce(z.k, '') <> '') as firm_keys,
           -- 지적사항 공개 조건(findings_public_read 와 같은 식)을 만족하는 글이 하나라도 있는가
           exists (select 1 from public.findings f
                    where f.raw_signal_id = r.raw_signal_id and f.scope_status = 'ok' and f.review_status <> 'rejected'
                      and (f.finding_text_ko <> '' or f.finding_language = 'KO')) as pub,
           -- 겹친 글로 묶여 공개된 쪽이 따로 있는 원문(운영 12-29: 회수 16건)
           exists (select 1 from public.findings f
                    where f.raw_signal_id = r.raw_signal_id and f.scope_status = 'superseded') as dup
      from (select raw_signal_id from own_link union select raw_signal_id from own_scope
            union select raw_signal_id from own_unlisted) x
      join public.raw_signals r on r.raw_signal_id = x.raw_signal_id
      left join own_link l on l.raw_signal_id = x.raw_signal_id
      left join own_scope o on o.raw_signal_id = x.raw_signal_id
      left join own_unlisted u on u.raw_signal_id = x.raw_signal_id
     where r.source = 'MFDS' and r.source_kind in ('recall-quality', 'admin-action')
       and r.published_date ~ '^\d{4}-\d{2}-\d{2}$'
  ), own as (
    -- 공개된 글이 하나도 없는 원문은 뺀다(held 로 수만 센다). 겹친 글로 묶인 쪽은 공개된 쪽이 남는다.
    select * from own_all where pub
  ), picked as (
    select s.*,
           case when s.match_by = 'families' then s.match_rule
                else jsonb_build_object(s.match_by,
                       (select jsonb_agg(h.item_seq order by h.item_seq) from hits h
                         where h.signal_id = s.id and h.how = s.match_by))
           end as match,
           case when s.match_by = 'families'
                then (select jsonb_agg(distinct fm.k order by fm.k) from fam fm where fm.id = s.id)
                else (select jsonb_agg(distinct h.k order by h.k) from hits h
                       where h.signal_id = s.id and h.how = s.match_by)
           end as firm_keys
      from public.mfds_member_signal s
     where s.active
       and ((s.match_by in ('seqs', 'check_seqs')
             and exists (select 1 from hits h where h.signal_id = s.id and h.how = s.match_by))
            or s.id in (select id from fam))
  )
  select jsonb_build_object(
    'sources', jsonb_build_array(
      jsonb_build_object('name', '식약처 허가 자료', 'name_en', 'MFDS product permits', 'kinds', '[]'::jsonb,
                         'ok_at', (select st.state -> 'last_ok' ->> 'at' from public.mfds_permit_sync_state st
                                    where st.job = 'delta')),
      jsonb_build_object('name', '식약처 재평가 공고', 'name_en', 'MFDS re-evaluation notices',
                         'kinds', '["term"]'::jsonb,
                         'ok_at', (select st.state -> 'last_ok' ->> 'board' from public.mfds_permit_sync_state st
                                    where st.job = 'product_change')),
      -- 237: 규제 공고를 날마다 읽어 제품에 잇는 작업(product_change_auto.py)이 원천을 모두 읽은 시각. 하나라도 못 읽은 날은 올리지 않는다.
      jsonb_build_object('name', '원료·품목 규제 공고', 'name_en', 'Ingredient and product rules',
                         'kinds', '["regs"]'::jsonb,
                         'ok_at', (select st.state -> 'last_ok' ->> 'at' from public.mfds_permit_sync_state st
                                    where st.job = 'product_change')),
      -- 앞선 수집이 회수·행정처분 원천을 오류 없이 읽은 시각. 그 뒤 연결까지 끝났을 때만 link_mfds_signal_products.py 가 적는다.
      jsonb_build_object('name', '식약처 회수·행정처분', 'name_en', 'MFDS recalls and administrative actions',
                         'kinds', '["own"]'::jsonb,
                         'ok_at', (select st.state -> 'last_ok' ->> 'at' from public.mfds_permit_sync_state st
                                    where st.job = 'signal_link'),
                         'held', (select count(*) from own_all a where not a.pub and not a.dup)),
      -- 앞선 수집이 식약처 GMP 실사 원천을 오류 없이 읽은 시각(link_mfds_signal_products.py 가 적는다). 기록이 없으면 null.
      -- 갈래는 회수·처분(own)과 따로 — 화면이 확인 시각·held 를 갈래마다 따로 적는다
      jsonb_build_object('name', '식약처 GMP 실사', 'name_en', 'MFDS GMP inspections',
                         'kinds', '["inspection"]'::jsonb,
                         'ok_at', (select st.state -> 'last_ok' ->> 'at' from public.mfds_permit_sync_state st
                                    where st.job = 'gmp_inspection'),
                         'held', (select count(*) from insp_all a where a.n_pub = 0))),
    'items', coalesce((
      select jsonb_agg(obj order by pub desc, oid) from (
      select p.published as pub, p.id as oid,
               jsonb_build_object(
                 'id', p.id, 'kind_code', p.kind_code, 'kind', p.kind, 'kind_en', p.kind_en,
                 'src', p.src, 'src_en', p.src_en, 'title', p.title, 'title_en', p.title_en,
                 'summary', p.summary, 'summary_en', p.summary_en, 'published', p.published,
                 'url', p.url, 'ref', p.ref, 'match', p.match, 'firm_keys', coalesce(p.firm_keys, '[]'::jsonb))
               || jsonb_strip_nulls(jsonb_build_object(
                 'due', p.due, 'due_label', p.due_label, 'due_label_en', p.due_label_en,
                 'stages', nullif(p.stages, '[]'::jsonb), 'asks', nullif(p.asks, '[]'::jsonb),
                 'steps', nullif(p.steps, '[]'::jsonb), 'steps_for', p.steps_for, 'steps_for_en', p.steps_for_en,
                 'refs', nullif(p.refs, '[]'::jsonb),
                 -- 원문 업체명이 비어 어느 회원에게도 이어지지 않는 대상 줄 수(빠진 줄로 보이게)
                 'unlinked', case when p.origin = 'canon' then nullif((select count(*) from public.mfds_member_signal_target t
                                     where t.signal_id = p.id and t.item_seq is null and t.entp_key is null), 0) end,
                 -- 237: 저절로 이어진 시그널. via = 품목마다 원문과 허가 자료에 함께 적힌 성분 이름(품목 목록으로 이은 것은 없다)
                 'auto', case when p.origin = 'auto' then true end,
                 'via_role', p.match_rule ->> 'role',
                 'via', case when p.origin = 'auto' then
                   (select jsonb_object_agg(t.item_seq, to_jsonb(t.via))
                      from hits h join public.mfds_member_signal_target t on t.signal_id = h.signal_id and t.item_seq = h.item_seq
                     where h.signal_id = p.id and cardinality(t.via) > 0) end)) as obj
        from picked p
      union all
      -- 회수·처분: 원문(raw_signals)의 제목·주소·공개일 + 공개된 국문 지적. 원문 본문은 옮기지 않는다.
      select o.published_date::date, 'mfds-raw:' || o.raw_signal_id,
             jsonb_build_object(
               'id', 'mfds-raw:' || o.raw_signal_id,
               'kind_code', case when o.source_kind = 'recall-quality' then 'recall' else 'action' end,
               'kind', case when o.source_kind = 'recall-quality' then '회수' else '행정처분' end,
               'kind_en', case when o.source_kind = 'recall-quality' then 'Recall' else 'Administrative action' end,
               'src', '식약처', 'src_en', 'MFDS', 'title', o.title, 'title_en', null,
               -- 사유 = 이미 공개된 국문 지적 그대로(새로 요약하지 않는다). 영문 공개본은 없어 null.
               -- 233: 국문 칸이 비었고 원문이 국문이면 원문을 쓴다
               'summary', coalesce((select string_agg(case when f.finding_text_ko <> '' then f.finding_text_ko
                                                           when f.finding_language = 'KO' then nullif(f.finding_text, '') end,
                                                      E'\n' order by f.finding_id)
                                      from public.findings f
                                     where f.raw_signal_id = o.raw_signal_id and f.scope_status = 'ok'
                                       and f.review_status <> 'rejected'), ''),
               'summary_en', null, 'published', o.published_date,
               'url', case when o.official_url ~ '^https://' then o.official_url end, 'ref', false,
               -- 알림(225)이 '켠 뒤에 들어온 것'을 가르는 시각. 수집 적재 시각(ignore-duplicates 라 다시 수집해도 그대로).
               'added_at', o.ingested_at,
               'match', jsonb_strip_nulls(jsonb_build_object('seqs', o.seqs, 'check_seqs', o.check_seqs)),
               'firm_keys', coalesce(o.firm_keys, '[]'::jsonb))
             || jsonb_strip_nulls(jsonb_build_object(
               'reach', nullif(coalesce(to_jsonb(o.scopes), '[]'::jsonb)
                               || case when o.unlisted then '["unlisted_item"]'::jsonb else '[]'::jsonb end, '[]'::jsonb),
               'forms', case when cardinality(o.forms) > 0 then to_jsonb(o.forms) end,
               -- 허가 목록에 없는 제품: 원문에 적힌 제품명 그대로
               'unlisted_items', o.unlisted_names,
               -- 이 회사 허가 품목 코드가 다른 회사 이름으로 적힌 원문: 그 업체명 그대로
               'other_firms', o.other_firms))
        from own o
      union all
      -- 식약처 GMP 실사: 한 문서 한 줄. 지적 글은 싣지 않고 수와 문서 화면 id 만.
      select a.published_date::date, 'mfds-raw:' || a.raw_signal_id,
             jsonb_build_object(
               'id', 'mfds-raw:' || a.raw_signal_id,
               'kind_code', 'inspection', 'kind', '실사', 'kind_en', 'GMP inspection',
               'src', '식약처', 'src_en', 'MFDS', 'title', a.title, 'title_en', null,
               'summary', '', 'summary_en', null, 'published', a.published_date,
               'url', case when a.official_url ~ '^https://' then a.official_url end, 'ref', false,
               'added_at', a.ingested_at, 'match', '{}'::jsonb,
               'firm_keys', (select coalesce(jsonb_agg(x order by x), '[]'::jsonb) from jsonb_array_elements_text(a.keys) x),
               'inspected_on', a.inspected_on, 'site', a.site, 'document_id', a.document_id,
               -- 원문 전체 지적 수로 읽히므로, 한 줄이라도 공개 전이면 null
               'observations', case when a.n_pub = a.n_all then a.n_all end)
        from insp_all a
       where a.n_pub > 0
      ) all_items), '[]'::jsonb));
$$;

commit;
