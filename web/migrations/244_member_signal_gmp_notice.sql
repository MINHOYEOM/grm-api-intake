-- 244 회원 시그널 — GMP 고시를 적합판정서(제조소)에 잇는다 (2026-12-31, 미적용, 대표 승인 뒤)
--
-- 앞선 것: 238(적합판정서 원천 줄과 목록 함수의 자리). 다시 적용하는 순서와 확인은 checks/member_signal_order.sql.
--   ★화면(member-company.js·member-company-data.js)이 먼저 나가야 한다. 앞의 화면은 제품 없는 규제를 '확인하지 못함'으로 적는다.
-- 표 gmp_notice 한 줄 = 고시 한 건의 한 갈래(완제·원료). 부칙이 갈래마다 다르면 줄도 나눈다. 다음 고시는 원문을 읽고 줄을 넣으면 된다(함수는 그대로).
--   cert_match = 적합판정서의 제형 칸(dosage_group)에서 이 고시가 가리키는 항목을 찾는 정규식. 사람이 고시와 판정서의 말을 맞춰 보고 적는다.
--     항목은 '공정-물질-제형'이고 ', '로 이어진다. 항목의 처음에 맞추도록 '(^|, )' 로 시작해야 한다('무균'만 적으면 '비무균'에도 맞는다).
--   in_force 는 기관이 낸 글에 달력 날짜로 적힌 것만 넣고, 어디에 적혔는지를 in_force_text 에 함께 적는다. 부칙의 '몇 년이 경과한 날'을 계산해 넣지 않는다.
--   in_force 는 목록의 날짜 칸과 차례에만 쓴다. 기한(due·stages)이 아니고 남은 날수를 세지 않으며 알림 메일에도 나가지 않는다.
-- 잇기: 마지막으로 끝까지 받은 목록(238 과 같다)에 있고, 갱신되지 않았고, 유효기간이 지나지 않은 판정서. 업체 키 전체가 같은 등록 회사 자신의 것.
--   허가 자료에 같은 업체가 없으면 잇지 않는다. 제품에는 잇지 않는다(허가 자료에 제형 칸이 없다).
-- 어느 공정을 쓰는지(여과 멸균 등)는 판정서에 없다. 해당 여부나 할 일을 적지 않고 원문과 판정서에 적힌 말만 싣는다.
-- 되돌리기: rollback/244_member_signal_gmp_notice_down.sql

begin;

create table if not exists public.gmp_notice (
  id             text primary key check (id ~ '^gmp:\d{4}-\d+:[a-z0-9-]+$'),
  product_kind   text not null check (product_kind in ('완제의약품', '원료의약품')),
  cert_match     text not null check (cert_match like '(^|, )_%'),
  title          text not null, title_en text not null,
  published      date not null,
  url            text not null check (url like 'https://%'),
  in_force       date,
  in_force_text  text not null default '', in_force_text_en text not null default '',
  tables         jsonb not null check (jsonb_typeof(tables) = 'array' and jsonb_array_length(tables) > 0),
  refs           jsonb not null check (jsonb_typeof(refs) = 'array' and jsonb_array_length(refs) > 0),
  check ((in_force is null) = (in_force_text = '') and (in_force_text = '') = (in_force_text_en = ''))
);
alter table public.gmp_notice enable row level security;
revoke all on table public.gmp_notice from public, anon, authenticated;
grant all on table public.gmp_notice to service_role;

-- 제2023-94호 별표 1(무균의약품 제조). 조항 글은 고시 hwpx, 날짜는 식약처 보도참고자료(2026-11-27)에서 그대로 옮겼다.
insert into public.gmp_notice (id, product_kind, cert_match, title, title_en, published, url, in_force, in_force_text, in_force_text_en, tables, refs) values
  ('gmp:2023-94:finished', '완제의약품', '(^|, )무균-', '「의약품 제조 및 품질관리에 관한 규정」 일부개정고시(제2023-94호) 별표 1, 무균 완제의약품', 'Regulation on Pharmaceutical Manufacturing and Quality Control, Notice No. 2023-94, Annex 1: sterile finished products',
   '2023-12-28', 'https://www.mfds.go.kr/brd/m_207/view.do?seq=14945', '2026-12-29',
   '무균 완제의약품 2025-12-29, PUPSIT·동결건조 공정 2026-12-29 시행(식약처 보도참고자료)',
   'In force 2025-12-29; PUPSIT and lyophilisation processes 2026-12-29 (MFDS press reference)',
   $j$[{"title": "고시 부칙", "title_en": "Addenda to the notice", "head": [{"text": "조항", "text_en": "Provision"}, {"text": "원문", "text_en": "Original text (Korean)"}], "rows": [
      [{"text": "제1조(시행일)", "text_en": "Article 1 (Effective date)"}, {"text": "이 고시는 고시한 날부터 시행한다. 다만, 별표 2 및 별표 2의2의 개정규정은 고시 후 1년이 경과한 날부터 시행하며, 별표 1의 개정 규정은 다음 각 호의 구분에 따른 날부터 시행한다."}],
      [{"text": "제1호", "text_en": "Subparagraph 1"}, {"text": "무균 완제의약품 : 별표 1(제8.10호자목 및 제8.13호다목 제외)의 개정 규정은 고시 후 2년이 경과한 날, 별표 1 제8.10호자목 및 제8.13호다목의 개정규정은 고시 후 3년이 경과한 날"}]]},
    {"title": "식약처 보도참고자료(2026-11-27)에 적힌 시행일", "title_en": "Effective dates stated in the MFDS press reference (2026-11-27)", "head": [{"text": "대상", "text_en": "Applies to"}, {"text": "시행일", "text_en": "In force"}], "rows": [
      [{"text": "무균 완제의약품", "text_en": "Sterile finished products"}, {"text": "2025-12-29"}],
      [{"text": "PUPSIT·동결건조 공정", "text_en": "PUPSIT and lyophilisation processes"}, {"text": "2026-12-29"}]]},
    {"title": "별표 1에서 시행일이 다른 두 조항", "title_en": "Two provisions of Annex 1 with a different effective date", "head": [{"text": "조항", "text_en": "Provision"}, {"text": "원문", "text_en": "Original text (Korean)"}], "rows": [
      [{"text": "제8.10호자목", "text_en": "8.10, item 자", "sub": "최종 용기에 담긴 상태에서 멸균할 수 없는 의약품의 여과", "sub_en": "Filtration of products that cannot be sterilised in their final container"}, {"text": "멸균된 필터 조립의 완전성은 사용 전에 완전성 시험(필터 사용 전 멸균 후 완전성 시험 또는 PUPSIT)을 통해 입증되어야 하며, 이는 필터 사용 전에 여과를 준비하면서 발생할 수 있는 완전성 침해 및 손실을 확인하기 위함이다. 유체 멸균에 사용하는 멸균등급필터는 필터 하우징에서 필터를 제거하기 전에 사용 후 비파괴 완전성 시험을 거쳐야 한다. 완전성 시험 공정은 검증되어야 하고 시험 결과는 밸리데이션 중 설정된 필터의 미생물 제거 능력과 연관되어야 한다. 사용한 시험의 예시로는 버블포인트(bubble point), 확산 흐름(diffusive flow), 물 침투 또는 압력 유지 시험이 있다. 공정 제약 요인(예: 매우 적은 양의 용액 여과)으로 인해 PUPSIT이 항상 가능하지 않을 수 있다. 이러한 경우 비완전성 여과시스템의 위험성을 완화하기 위해 철저한 위험 평가를 수행하고 적절한 관리로 적합성을 달성한다는 전제 하에 다른 대체 방법을 이행할 수 있다. 이러한 위험 평가에서 고려해야 할 사항은 다음을 포함하지만 이에 국한되지 않는다.", "sub": "1) 필터 손상 가능성을 최소화하도록 필터 멸균공정에 대한 심층 지식 및 관리\n2) 다음을 포함하기 위해 공급체인에 대한 심층 지식 및 관리\n가) 계약 멸균 시설\n나) 명시된 운송 메커니즘\n다) 멸균된 필터 포장(운송 및 보관 중에 필터 손상 방지를 위함)\n3) 다음에 대한 심층 공정 지식\n가) 미립자 부담 등 특정 제품 유형, 필터 완전성 값에 대한 영향의 위험성 여부(예: 완전성 시험 값이 변경되어 사용 후 필터 완전성 시험 중에 비완전성 필터를 감지하지 못할 가능성)\n나) 최종 멸균등급필터 사용 전 사전 여과 및 처리 단계(이 단계는 멸균여과 전에 미립자 부담을 제거하고 제품을 정화함)"}],
      [{"text": "제8.13호다목", "text_en": "8.13, item 다", "sub": "동결건조", "sub_en": "Lyophilisation"}, {"text": "동결건조기, 관련 제품 이송, 적재 및 하역 영역은 가능한 작업자 간섭을 최소화하도록 설계되어야 한다. 동결건조기 멸균 빈도는 설계 및 사용 중 시스템 오염과 관련된 위험에 따라 결정하여야 한다. 배리어 기술 분리 없이 수동으로 적재 또는 하역하는 동결건조기는 각 적재작업 전에 매번 멸균하여야 한다. 자동 시스템에 의해 적재 및 하역되거나 폐쇄형 배리어 시스템에 의해 보호되는 동결건조기의 경우 멸균 작업 빈도에 대한 타당성을 입증하고 오염관리전략의 일부로 문서화해야 한다."}]]}]$j$,
   $j$[{"org": "식약처", "org_en": "MFDS", "text": "「의약품 제조 및 품질관리에 관한 규정」 일부개정고시(제2023-94호)", "text_en": "Regulation on Pharmaceutical Manufacturing and Quality Control, partial amendment (Notice No. 2023-94)", "date": "2023-12-28", "url": "https://www.mfds.go.kr/brd/m_207/view.do?seq=14945"},
    {"org": "식약처", "org_en": "MFDS", "text": "보도참고자료", "text_en": "Press reference", "date": "2026-11-27", "url": "https://www.mfds.go.kr/brd/m_99/view.do?seq=50544"}]$j$),
  ('gmp:2023-94:api', '원료의약품', '(^|, )무균-', '「의약품 제조 및 품질관리에 관한 규정」 일부개정고시(제2023-94호) 별표 1, 무균 원료의약품', 'Regulation on Pharmaceutical Manufacturing and Quality Control, Notice No. 2023-94, Annex 1: sterile drug substances',
   '2023-12-28', 'https://www.mfds.go.kr/brd/m_207/view.do?seq=14945', '2026-12-29',
   '무균 원료의약품 2026-12-29 시행(식약처 보도참고자료)',
   'In force 2026-12-29 (MFDS press reference)',
   $j$[{"title": "고시 부칙", "title_en": "Addenda to the notice", "head": [{"text": "조항", "text_en": "Provision"}, {"text": "원문", "text_en": "Original text (Korean)"}], "rows": [
      [{"text": "제1조(시행일)", "text_en": "Article 1 (Effective date)"}, {"text": "이 고시는 고시한 날부터 시행한다. 다만, 별표 2 및 별표 2의2의 개정규정은 고시 후 1년이 경과한 날부터 시행하며, 별표 1의 개정 규정은 다음 각 호의 구분에 따른 날부터 시행한다."}],
      [{"text": "제2호", "text_en": "Subparagraph 2"}, {"text": "무균 원료의약품 : 고시 후 3년이 경과한 날"}]]},
    {"title": "식약처 보도참고자료(2026-11-27)에 적힌 시행일", "title_en": "Effective dates stated in the MFDS press reference (2026-11-27)", "head": [{"text": "대상", "text_en": "Applies to"}, {"text": "시행일", "text_en": "In force"}], "rows": [
      [{"text": "무균 원료의약품", "text_en": "Sterile drug substances"}, {"text": "2026-12-29"}]]}]$j$,
   $j$[{"org": "식약처", "org_en": "MFDS", "text": "「의약품 제조 및 품질관리에 관한 규정」 일부개정고시(제2023-94호)", "text_en": "Regulation on Pharmaceutical Manufacturing and Quality Control, partial amendment (Notice No. 2023-94)", "date": "2023-12-28", "url": "https://www.mfds.go.kr/brd/m_207/view.do?seq=14945"},
    {"org": "식약처", "org_en": "MFDS", "text": "보도참고자료", "text_en": "Press reference", "date": "2026-11-27", "url": "https://www.mfds.go.kr/brd/m_99/view.do?seq=50544"}]$j$)
on conflict (id) do update set product_kind = excluded.product_kind, cert_match = excluded.cert_match, title = excluded.title, title_en = excluded.title_en,
  published = excluded.published, url = excluded.url, in_force = excluded.in_force, in_force_text = excluded.in_force_text, in_force_text_en = excluded.in_force_text_en,
  tables = excluded.tables, refs = excluded.refs;

create or replace function public.member_signal_gmp_notice(p_keys text[])
returns table (pub date, oid text, obj jsonb)
language sql
stable
security definer
set search_path = public
as $$
  with last as (
    select max(s.snapshot_on) as d from public.mfds_gmp_cert_snapshot s where s.complete
  ), c as materialized (
    select public.mfds_entp_key(c.firm_name) as k, c.firm_name, btrim(regexp_replace(c.factory_addr, '\s+', ' ', 'g')) as addr, c.product_kind, c.dosage_group
      from public.mfds_gmp_cert c join last on c.last_seen_on = last.d
     where c.superseded_by is null and c.valid_until >= (now() at time zone 'Asia/Seoul')::date and public.mfds_entp_key(c.firm_name) = any(p_keys)
  ), h as (
    -- 제조소와 판정서의 말이 같으면 한 줄
    select distinct n.id, c.k, c.firm_name, c.addr, c.dosage_group
      from public.gmp_notice n join c on c.product_kind = n.product_kind and c.dosage_group ~ n.cert_match
     where exists (select 1 from public.mfds_permit_item i where i.entp_key = c.k)
  ), g as (
    select h.id, jsonb_agg(distinct h.k) as keys,
           jsonb_agg(jsonb_build_object('site', h.firm_name || case when h.addr <> '' then ', ' || h.addr else '' end, 'scope', h.dosage_group)
                     order by h.firm_name, h.addr, h.dosage_group) as sites
      from h group by 1
  )
  select n.published, n.id,
         jsonb_build_object(
           'id', n.id, 'kind_code', 'gmp_notice', 'kind', 'GMP 고시', 'kind_en', 'GMP notice', 'src', '식약처', 'src_en', 'MFDS',
           'title', n.title, 'title_en', n.title_en, 'summary', '', 'summary_en', null, 'published', n.published, 'url', n.url, 'ref', false,
           'match', '{}'::jsonb, 'firm_keys', g.keys, 'sites', g.sites, 'tables', n.tables,
           'refs', n.refs || jsonb_build_array(jsonb_build_object('org', '식약처', 'org_en', 'MFDS', 'text', '의약품 제조업체 GMP 적합판정서 발급현황',
                                                                  'text_en', 'GMP certificates issued to drug manufacturers', 'date', (select d from last), 'url', 'https://www.data.go.kr/data/15097207/openapi.do')))
         || jsonb_strip_nulls(jsonb_build_object('in_force', n.in_force, 'in_force_text', nullif(n.in_force_text, ''), 'in_force_text_en', nullif(n.in_force_text_en, '')))
    from g join public.gmp_notice n using (id)
$$;

revoke all on function public.member_signal_gmp_notice(text[]) from public, anon, authenticated, service_role;

do $patch$
declare
  d text := pg_get_functiondef('public.member_signal_list_for(uuid, text)'::regprocedure);
  x record;
begin
  if position('public.member_signal_gmp_notice(' in d) > 0 then return; end if;
  for x in select * from (values
    -- 판정서 목록이 밀리면 규제 갈래도 '확인하지 못함'이다
    (1, $t$'MFDS GMP certificates', 'kinds', '["term"]'::jsonb,$t$, $t$'MFDS GMP certificates', 'kinds', '["term", "regs"]'::jsonb,$t$),
    (2, $t$      ) all_items), '[]'::jsonb));$t$, $t$      union all
      -- 244 제조소의 적합판정서에 맞는 GMP 고시
      select c.pub, c.oid, c.obj from public.member_signal_gmp_notice(array(select k from fkeys)) c
      ) all_items), '[]'::jsonb));$t$)) v(n, old, new) order by n loop
    if (length(d) - length(replace(d, x.old, ''))) <> length(x.old) then
      raise exception '244: member_signal_list_for 의 %번째 자리를 하나로 찾지 못했다', x.n;
    end if;
    d := replace(d, x.old, x.new);
  end loop;
  execute d;
end;
$patch$;

commit;
