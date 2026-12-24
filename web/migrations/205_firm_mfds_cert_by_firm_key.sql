-- 205 업체 화면 국내 기록(firm_mfds_timeline) — 적합판정을 업체 키로도 잇고, 최신 수집에서 본 것만·같은 줄은 하나로 (2026-12-24)
--
-- 문제 셋(203 의 certs):
--   ① 적합판정을 "그 업체 공개 식약처 문서의 업체명"(names)으로만 이었다 → 공개 식약처 문서가 없는 업체는 그 업체 키로
--      이어진 유효 적합판정이 있어도 0(운영 13건·10곳).
--   ② 유효기한만 보고 "현재 유효"로 보였다 → 원천 목록에서 사라진 행(갱신 전 옛 행·이름 변경 전 행·취소·반납)이 남는다
--      (12-24 기준 듀켐바이오·씨엠지제약은 옛 기한 줄과 새 기한 줄이 함께, 한국유니온제약은 옛 이름 줄).
--   ③ 화면에 나가는 칸이 글자까지 같은 행이 여러 줄로 보인다(이름만 바뀐 행, 원천 중복).
-- 고침(certs 한 곳 + 반환 키 하나 추가):
--   ⓪ 옛 표기 행(204 의 superseded_by 가 채워진 행)은 뺀다. 204 가 먼저 적용돼 있어야 한다.
--   ① 이름 일치 OR c.firm_key = any(grm_firm_group_keys(키)).
--   ② 가장 최근의 완전한 스냅샷(mfds_gmp_cert_snapshot.complete) 날 이후에 본 행(last_seen_on >= 그날)만.
--      ★안전판: 그 스냅샷의 total_count 대비 '그날 이후 본 행 수'가 95% 이상일 때만 거름을 켠다. 기록이 없거나,
--      total_count 가 없거나 0 이거나, 갱신이 일부만 된 채 기록이 남으면(12-03 꼴: 새 행 8개만 그날 본 상태) 끈다 —
--      적합판정이 통째로 사라지지 않고 종전(유효기한만) 동작으로 돌아간다. 원천 중복(569건 → 568행)은 통과한다.
--   ③ (사업자번호 — 없으면 정규화 업체명) + 유효기한 + 제품군 + 제형 + 제조소 주소가 모두 같으면 한 줄. 사업자번호를
--      묶음 기준에 넣으므로 주소가 시(市)까지만 같은 다른 공장은 묶이지 않는다. 대표 행은 가장 최근에 본 행.
--      사업자번호는 함수 안에서만 쓰고 돌려주지 않는다.
--   반환: certs[] 에 'firm_name'(대표 행의 원천 업체명) 키만 더한다. 나머지 키·정렬·events·시그니처·security definer·
--   search_path·권한 그대로. 화면은 업체 이름과 정규화해 다를 때만 '현재 이름'을 적는다(firm.js).
-- 순서: 빈 프로필 화면(#2537) → 204(적합판정 잇기 칸 superseded_by) → 205 → 206 → 적합판정 다시 받기.
--   수집 수리 전에 적용해도 ②는 아무 행도 빼지 않는다(완전한 스냅샷 11-11, 모든 행 last_seen_on >= 11-11).
-- 성능(2026-12-24 운영, 같은 식을 읽기로): 문서가 가장 많은 (주)현진제약 certs 단계 29.8ms(203 은 28.1ms).
--   그룹 키는 materialized 로 한 번만 계산한다(인라인되면 행마다 불려 56.8ms).
-- 시작점: 운영 현재 본문(2026-12-24 prosrc). 되돌리기: rollback/205_firm_mfds_cert_by_firm_key_down.sql.

begin;

create or replace function public.firm_mfds_timeline(p_firm_key text)
returns jsonb
language sql
stable
security definer
set search_path = public
as $$
  with k as (
    select case when char_length(btrim(coalesce(p_firm_key, ''))) between 1 and 200
                then btrim(p_firm_key) else '' end as key
  ),
  docs as (
    select f.raw_signal_id as ref,
           min(f.document_type) as dtype,
           min(f.document_id) as doc_id,
           min(f.published_date) as published_on,
           max(nullif(f.inspection_date, '')) as inspected_on,
           min(f.firm_name) as firm_name,
           string_agg(nullif(f.finding_text_ko, ''), E'\n' order by f.finding_id) as text_ko,
           string_agg(nullif(f.finding_text, ''), E'\n' order by f.finding_id) as text_en
      from public.findings f, k
     where k.key <> ''
       and f.firm_key = any(public.grm_firm_group_keys(k.key))
       and f.source = 'MFDS'
       and f.document_type in ('recall-quality', 'admin-action', 'gmp-inspection')
       and f.scope_status = 'ok' and f.review_status <> 'rejected'
       and (f.finding_text_ko <> '' or f.finding_language = 'KO')
       and f.raw_signal_id is not null
       and f.published_date ~ '^\d{4}-\d{2}-\d{2}$'
     group by f.raw_signal_id
  ),
  ev as (
    select d.*, r.raw_json::jsonb as j
      from docs d left join public.raw_signals r on r.raw_signal_id = d.ref
  ),
  names as (
    select distinct public.grm_firm_event_key(firm_name) as ek
      from docs where public.grm_firm_event_key(firm_name) <> ''
  ),
  snap as (
    select s.snapshot_on as d, s.total_count as n
      from public.mfds_gmp_cert_snapshot s
     where s.complete
     order by s.snapshot_on desc
     limit 1
  ),
  fresh as (
    -- 집계라 스냅샷 기록이 없어도 한 줄(d null · ok false)이 나온다.
    select max(snap.d) as d,
           coalesce(bool_or(snap.n > 0 and (
             select count(*) from public.mfds_gmp_cert c2 where c2.last_seen_on >= snap.d
           ) >= 0.95 * snap.n), false) as ok
      from snap
  ),
  gkeys as materialized (
    select case when k.key <> '' then public.grm_firm_group_keys(k.key) else '{}'::text[] end as g from k
  ),
  hit as (
    select c.cert_id, c.valid_until, c.product_kind, c.dosage_group, c.factory_addr, c.firm_name,
           c.first_seen_on, c.last_seen_on,
           coalesce(nullif(btrim(c.bizrno), ''), 'n:' || public.grm_firm_event_key(c.firm_name)) as ident
      from public.mfds_gmp_cert c, gkeys, fresh
     where c.valid_until >= current_date
       and c.superseded_by is null
       and (public.grm_firm_event_key(c.firm_name) in (select ek from names)
            or c.firm_key = any(gkeys.g))
       and (not fresh.ok or c.last_seen_on >= fresh.d)
  ),
  certs as (
    select distinct on (h.ident, h.valid_until, h.product_kind, h.dosage_group, h.factory_addr)
           h.valid_until, h.product_kind, h.dosage_group, h.factory_addr, h.firm_name
      from hit h
     order by h.ident, h.valid_until, h.product_kind, h.dosage_group, h.factory_addr,
              h.last_seen_on desc, h.first_seen_on desc, h.cert_id
  )
  select jsonb_build_object(
    'firm_key', (select key from k),
    'events', coalesce((
      select jsonb_agg(jsonb_build_object(
               'kind', case e.dtype when 'recall-quality' then 'mfds_recall'
                                    when 'admin-action'   then 'mfds_admin_action'
                                    else 'mfds_gmp_inspection' end,
               'published_on', e.published_on,
               'inspected_on', case when e.inspected_on ~ '^\d{4}-\d{2}-\d{2}$' then e.inspected_on end,
               'doc_id', e.doc_id,
               'ref', e.ref,
               'product', nullif(btrim(e.j ->> 'PRDUCT'), ''),
               'reason', nullif(btrim(e.j ->> 'RTRVL_RESN'), ''),
               'item_seq', case when btrim(coalesce(e.j ->> 'ITEM_SEQ', '')) ~ '^\d{1,12}$' then btrim(e.j ->> 'ITEM_SEQ') end,
               'sanction', nullif(btrim(e.j ->> 'ADM_DISPS_NAME'), ''),
               'text_ko', e.text_ko,
               'text_en', e.text_en
             ) order by e.published_on desc, e.ref)
        from (select * from ev order by published_on desc limit 300) e
    ), '[]'::jsonb),
    'certs', coalesce((
      select jsonb_agg(jsonb_build_object(
               'valid_until', c.valid_until,
               'product_kind', nullif(c.product_kind, ''),
               'dosage_group', nullif(c.dosage_group, ''),
               'address', nullif(btrim(c.factory_addr), ''),
               'firm_name', nullif(btrim(c.firm_name), '')
             ) order by c.valid_until desc)
        from certs c
    ), '[]'::jsonb)
  );
$$;

commit;
