-- 241: 약전 고시에서 시험이 달라진 원료 각조를, 그 원료를 KP 규격으로 쓰는 허가 제품에 잇는다(회원 시그널 '원료 규제').
-- 239(목록 함수의 자리) 뒤에 적용한다. 240 과는 순서를 가리지 않는다. 236~239 를 다시 적용하면 241 도 다시 적용한다.
--
-- 표 kp_monograph_change 한 줄 = 고시 한 건. 다음 고시는 줄 하나를 넣으면 된다(함수는 그대로).
--   넣는 각조 = 시험의 조작·조건·분량·기준이 글에서 실제로 달라진 원료 각조. 이름·자구만 바로잡은 것과 제제 각조는 넣지 않는다.
--   changes 의 item·text 는 고시에 붙은 주요 개정사항 표의 말 그대로다(누락을 채운 것인지 바뀐 것인지 읽는 사람이 안다).
--   created_at 은 알림(225·235)이 '새 소식'을 가르는 때. 지난 고시는 공고일로 둔다. 비우면 넣은 때다.
-- 제품은 표에 적어 두지 않고 목록을 읽을 때 잰다: 정상 허가 + 원료 줄 하나 안에서 규격이 KP 이고 성분명이 각조 이름과 같다(띄어쓰기만 무시).
--   허가 자료가 날마다 바뀌어도 새 품목·바뀐 규격이 저절로 따라온다.
--   정본 표 mfds_member_signal 에 넣지 않은 까닭: 정본의 families 는 성분 이름 앞부분만 보고 규격을 못 보며, 날마다 도는 정본 적재는 품목을 직접 적은 줄을 새로 재지 못한다.
-- 시행일은 이미 지난 날이라 기한 칸(stages·due)을 만들지 않고 표 안에만 적는다. 무엇을 해야 한다는 말은 넣지 않는다.
begin;

create table if not exists public.kp_monograph_change (
  id text primary key check (id like 'kp:%'),
  title text not null, title_en text not null,
  published date not null,
  url text not null check (url like 'https://%'),
  changes jsonb not null check (jsonb_typeof(changes) = 'array' and jsonb_array_length(changes) > 0),   -- [{name, name_en, item, item_en, text, text_en, from}]
  clauses jsonb not null default '{}'::jsonb,                                                            -- {title, title_en, lines[]} 부칙 원문
  created_at timestamptz not null default now()
);
alter table public.kp_monograph_change enable row level security;
revoke all on table public.kp_monograph_change from public, anon, authenticated;

insert into public.kp_monograph_change (id, title, title_en, published, url, created_at, changes, clauses) values (
  'kp:2026-44', '「대한민국약전」 전부개정고시 (제2026-44호)', 'Korean Pharmacopoeia, full revision (Notice No. 2026-44)',
  '2026-06-29', 'https://www.mfds.go.kr/brd/m_211/view.do?seq=14975', '2026-06-29 00:00+09',
  $j$[
    {"name": "염화나트륨", "name_en": "Sodium Chloride", "from": "2026-09-29",
     "item": "순도시험 6) 인산염", "item_en": "Purity 6) Phosphate",
     "text": "검액과 표준액 제법 통일 및 시험방법의 국제 공정서(USP, EP)와 조화",
     "text_en": "Preparation of the test and standard solutions unified, and the test method harmonised with the USP and EP"},
    {"name": "콜린알포세레이트", "name_en": "Choline Alphoscerate", "from": "2026-09-29",
     "item": "분자량, 선광도, 순도시험 4) 중금속, 수분, 정량법", "item_en": "Molecular weight, optical rotation, Purity 4) Heavy metals, water, assay",
     "text": "(분자량) 오기 정정\n(선광도, 수분) 판정기준 국제조화\n(중금속) 주성분 용해도 고려한 시험법 변경\n(정량법) 유해시약 삭제에 따른 시험법 변경",
     "text_en": "(Molecular weight) error corrected\n(Optical rotation, water) acceptance criteria harmonised internationally\n(Heavy metals) method changed to suit the solubility of the substance\n(Assay) method changed after removal of a hazardous reagent"},
    {"name": "티옥트산", "name_en": "Thioctic Acid", "from": "2026-09-29",
     "item": "정량법", "item_en": "Assay",
     "text": "원료(티옥트산)와 완제(티옥트산 정, 티옥트산 주사액)에 공통된 시험법을 적용할 수 있도록 개선(UV → HPLC)\n* 현재 티옥트산 정과 티옥트산 주사액의 정량법 동일",
     "text_en": "Improved so that one method applies to the substance and to the finished products (tablets, injection) (UV → HPLC)\n* The assay for the tablets and the injection is currently the same"},
    {"name": "글루타티온(환원형)", "name_en": "Glutathione (Reduced)", "from": "2026-09-29",
     "item": "순도시험 5) 철", "item_en": "Purity 5) Iron",
     "text": "누락된 표준액 제법 추가", "text_en": "Missing preparation of the standard solution added"},
    {"name": "아트로핀황산염수화물", "name_en": "Atropine Sulfate Hydrate", "from": "2026-09-29",
     "item": "순도시험 4) 히오스시아민", "item_en": "Purity 4) Hyoscyamine",
     "text": "누락된 건조 조건 추가", "text_en": "Missing drying conditions added"},
    {"name": "피나베륨브롬화물", "name_en": "Pinaverium Bromide", "from": "2026-09-29",
     "item": "확인시험 1)", "item_en": "Identification 1)",
     "text": "박층크로마토그래프 점적량 추가", "text_en": "Spotting volume for thin-layer chromatography added"},
    {"name": "오매", "name_en": "Mume Fruit", "from": "2026-06-29",
     "item": "순도시험 4) 벤조피렌", "item_en": "Purity 4) Benzopyrene",
     "text": "기존 시험법(제1법 LC-FLD) 조문 정비 및 최신 분석장비를 활용한 시험법(제2법 GC-MS/MS 사용) 신설",
     "text_en": "Text of the existing method (Method 1, LC-FLD) revised and a method using current instruments (Method 2, GC-MS/MS) added"},
    {"name": "초과", "name_en": "Amomum Tsao-ko Fruit", "from": "2026-06-29",
     "item": "순도시험 4) 벤조피렌", "item_en": "Purity 4) Benzopyrene",
     "text": "기존 시험법(제1법 LC-FLD) 조문 정비 및 최신 분석장비를 활용한 시험법(제2법 GC-MS/MS 사용) 신설",
     "text_en": "Text of the existing method (Method 1, LC-FLD) revised and a method using current instruments (Method 2, GC-MS/MS) added"}
  ]$j$,
  $j${"title": "부칙 제2조·제3조", "title_en": "Addenda, Articles 2 and 3", "lines": [
    "제2조(적용례) 이 고시는 고시 시행 이후 의약품등의 제조업자 또는 수입자가 최초로 제조하거나 수입하는 의약품부터 적용한다.",
    "제3조(의약품등의 허가 신청 또는 신고에 관한 경과조치) 이 고시 시행 당시 종전 고시 규정에 따라 품목허가를 신청하거나 품목신고를 한 의약품등에 대하여, 이 고시 중 그에 해당하는 규정이 있는 때에는 종전 규정을 갈음하여 이 고시 규정에 따라 품목허가를 신청하거나 품목신고를 한 것으로 본다."]}$j$)
on conflict (id) do update set title = excluded.title, title_en = excluded.title_en, published = excluded.published, url = excluded.url,
  created_at = excluded.created_at, changes = excluded.changes, clauses = excluded.clauses;

-- 허가 자료의 원료 줄(material_raw, 줄 사이는 ';')에서 규격이 KP 인 성분명. 띄어쓰기를 지운다.
-- 성분명·규격을 한 줄 안에서 짝지어 읽으므로 원료가 여럿이어도 다른 원료의 규격과 섞이지 않는다.
create or replace function public.mfds_kp_materials(p_material text)
returns table (nk text, licensed text)
language sql
immutable
set search_path = public
as $$
  select distinct on (1) regexp_replace(m[1], '\s', '', 'g'), btrim(m[1])
    from regexp_matches(coalesce(p_material, ''), '성분명 : ([^|]*)\|분량 : [^|]*\|단위 : [^|]*\|규격 : ([^|;]*)', 'g') m
   where btrim(m[2]) = 'KP' and btrim(m[1]) <> ''
   order by 1, 2
$$;

create or replace function public.member_signal_kp(p_seqs text[])
returns table (pub date, oid text, obj jsonb)
language sql
stable
security definer
set search_path = public
as $$
  with c as materialized (
    select k.id, x.j, x.n, regexp_replace(x.j ->> 'name', '\s', '', 'g') as nk
      from public.kp_monograph_change k cross join lateral jsonb_array_elements(k.changes) with ordinality x(j, n)
  ), h as materialized (
    select c.id, c.n, c.j, i.item_seq, i.item_name, i.entp_key, m.licensed
      from public.mfds_permit_item i cross join lateral public.mfds_kp_materials(i.material_raw) m join c on c.nk = m.nk
     where i.item_seq = any(p_seqs) and btrim(i.cancel_name) = '정상'
  )
  select k.published, k.id,
         jsonb_build_object(
           'id', k.id, 'kind_code', 'ingredient', 'kind', '대한민국약전', 'kind_en', 'Korean Pharmacopoeia', 'src', '식약처', 'src_en', 'MFDS',
           'title', k.title, 'title_en', k.title_en, 'summary', '', 'summary_en', null, 'published', k.published, 'url', k.url, 'ref', false,
           'added_at', k.created_at,
           -- 화면이 237 의 '저절로 이은 공고'와 같은 길로 그린다: via 는 제품마다 허가 자료에 적힌 성분명
           'auto', true, 'via_role', 'active',
           'match', jsonb_build_object('seqs', (select jsonb_agg(distinct h.item_seq) from h where h.id = k.id)),
           'firm_keys', (select jsonb_agg(distinct h.entp_key) from h where h.id = k.id),
           'via', (select jsonb_object_agg(z.item_seq, z.v) from (select h.item_seq, jsonb_agg(h.licensed order by h.n) as v from h where h.id = k.id group by 1) z),
           'tables', jsonb_build_array(jsonb_build_object(
             'title', '바뀐 각조', 'title_en', 'Changed monographs',
             'head', '[{"text":"각조","text_en":"Monograph"},{"text":"바뀐 항목","text_en":"What changed"},{"text":"시행일","text_en":"In force"},{"text":"해당 제품","text_en":"Products"}]'::jsonb,
             'rows', (select jsonb_agg(jsonb_build_array(
                               jsonb_build_object('text', z.j ->> 'name', 'text_en', z.j ->> 'name_en'),
                               jsonb_build_object('text', z.j ->> 'item', 'text_en', z.j ->> 'item_en', 'sub', z.j ->> 'text', 'sub_en', z.j ->> 'text_en'),
                               jsonb_build_object('text', z.j ->> 'from'),
                               jsonb_build_object('seqs', z.seqs)) order by z.n)
                        from (select h.n, h.j, jsonb_agg(h.item_seq order by h.item_name, h.item_seq) as seqs from h where h.id = k.id group by 1, 2) z))))
         || case when k.clauses <> '{}'::jsonb then jsonb_build_object('clauses', k.clauses) else '{}'::jsonb end
    from public.kp_monograph_change k
   where exists (select 1 from h where h.id = k.id)
$$;

revoke all on function public.mfds_kp_materials(text), public.member_signal_kp(text[]) from public, anon, authenticated, service_role;

do $patch$
declare
  d text := pg_get_functiondef('public.member_signal_list_for(uuid, text)'::regprocedure);
  a text := $t$      ) all_items), '[]'::jsonb));$t$;
  b text := $t$      union all
      -- 241 약전 고시에서 시험이 달라진 원료 각조
      select c.pub, c.oid, c.obj from public.member_signal_kp(array(select item_seq from prods)) c
      ) all_items), '[]'::jsonb));$t$;
begin
  if position('public.member_signal_kp(' in d) > 0 then return; end if;
  if (length(d) - length(replace(d, a, ''))) <> length(a) then
    raise exception '241: member_signal_list_for 의 자리를 하나로 찾지 못했다';
  end if;
  execute replace(d, a, b);
end;
$patch$;

commit;
