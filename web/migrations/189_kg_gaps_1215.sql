-- [지식그래프 빈틈 12-15] 문서 페이지 조항 공개 RPC · 비공개 지적 유사 엣지 정리 · 캐나다 가짜 조항 C.02.000 제거.
-- 가산 + 정리만. 표 구조 불변, 기존 방문자 RPC(findings_similar_edges 137) 불변.
--
-- ① findings_clause_edges(p_finding_ids) — 문서 페이지 "이 문서가 인용한 조항" 의 정본.
--    finding_clause(106~) 는 anon 에 닫혀 있다. 문서 정본 갱신(findings_docs_refresh.py)은 anon 키로만 읽으므로
--    지금까지 문서 페이지는 본문 정규식 cfr_refs 만 보았고, 483 표준 관찰문 조항(177, fda_std_citation)과
--    캐나다 원문 regulation 필드(hc_regulation_raw)는 DB 에만 있고 화면에 없었다.
--    이 함수는 **공개 지적**(137 과 같은 조건)의 조항 키·원 표기·근거만, 확실도 0.90 이상만 돌려준다.
--    조항 키는 공개 법령 번호라 공개 범위가 넓어지지 않는다(확실도 수치는 내보내지 않는다).
--
-- ② 유사 지적 엣지가 비공개 지적을 가리키는 문제(12-15 점검 93개).
--    원인: finding_similar_member(117) 는 "공개 + 본문 있음" 일 때 넣기만 하고, 나중에 scope_status 가 바뀌거나
--    반려(rejected)돼도 빼지 않는다 → 후보 집합에 남아 새 엣지의 대상이 되고, 그 지적에서 나간 엣지도 남는다.
--    화면 노출은 없다(방문자 경로는 양 끝을 다시 거르는 137 하나뿐, graph/ 내보내기에는 유사 엣지 없음).
--    그래도 표가 "공개 지적 사이의 엣지"라는 계약을 어기므로 sync_members 가 부적격 행을 빼고, 그 지적에 닿는
--    엣지·계산 장부를 함께 지운다(다음 일일 실행에서 남은 쪽이 다시 계산된다).
--
-- ③ 캐나다 'C.02.000 - GMP Sections' — 실제 조항이 아니라 "No deficiencies were recorded." 행에 붙은 자리표시.
--    12-15 실측 151행(151문서). 틀린 연결이므로 지운다. 수집 쪽(kg_hc_clause.py)도 같은 PR 에서 건너뛴다.
--
-- 적용: 비서실 검토 후. 적용 전에는 갱신 스크립트가 404 를 받고 findings_clauses.json 을 건드리지 않는다.

-- ── ① 공개 조항 엣지 읽기 ──────────────────────────────────────────────────────────────
create or replace function public.findings_clause_edges(p_finding_ids text[])
returns table (finding_id text, citation_key text, raw_ref text, basis text)
language sql
stable
security definer
set search_path = public
as $$
  select c.finding_id, c.citation_key, c.raw_ref, c.basis
    from public.finding_clause c
    join public.findings f on f.finding_id = c.finding_id
   where coalesce(cardinality(p_finding_ids), 0) between 1 and 1000
     and c.finding_id = any (p_finding_ids)
     and c.confidence >= 0.90
     and c.citation_key <> 'Canada C.02.000'
     and (f.finding_text_ko <> '' or f.finding_language = 'KO')
     and f.scope_status = 'ok' and f.review_status <> 'rejected'
$$;
revoke all on function public.findings_clause_edges(text[]) from public, anon, authenticated;
grant execute on function public.findings_clause_edges(text[]) to anon, authenticated, service_role;

-- ── ② member 정리(117 본문 + 부적격 행 제거) ──────────────────────────────────────────────
create or replace function public.grm_finding_similar_sync_members(p_window interval default interval '14 days')
returns integer
language plpgsql
volatile
security invoker
set search_path = public, extensions
as $$
declare
  v_rows integer;
  v_gone text[];
begin
  -- 117 과 같음 + 반려 행 제외(방문자 RPC 137 과 같은 공개 조건).
  insert into public.finding_similar_member (finding_id, grp, ftype, raw_signal_id, published_date, firm_key, ingested_at)
  select f.finding_id, md5(coalesce(nullif(f.finding_text_ko, ''), f.finding_text)),
         public.grm_similar_ftype(f.source, f.document_type),
         f.raw_signal_id, f.published_date, f.firm_key, f.ingested_at
    from public.findings f
   where f.scope_status = 'ok' and f.review_status <> 'rejected'
     and (f.finding_text_ko <> '' or f.finding_language = 'KO')
     and public.grm_similar_ftype(f.source, f.document_type) is not null
     and ( f.ingested_at >= now() - p_window
        or not exists (select 1 from public.finding_similar_member m where m.finding_id = f.finding_id) )
  on conflict (finding_id) do update
    set grp = excluded.grp, ftype = excluded.ftype, raw_signal_id = excluded.raw_signal_id,
        published_date = excluded.published_date, firm_key = excluded.firm_key, ingested_at = excluded.ingested_at
  where (finding_similar_member.grp, finding_similar_member.ftype, finding_similar_member.published_date, finding_similar_member.firm_key)
        is distinct from (excluded.grp, excluded.ftype, excluded.published_date, excluded.firm_key);
  get diagnostics v_rows = row_count;

  -- 더 이상 공개가 아닌 지적: member 에서 빼고, 그 지적에 닿는 엣지와 계산 장부를 지운다.
  -- member(약 2.8만 행) → findings PK 조인이라 호출당 고정비가 작다.
  with gone as (
    delete from public.finding_similar_member m
     using public.findings f
     where f.finding_id = m.finding_id
       and not (f.scope_status = 'ok' and f.review_status <> 'rejected'
                and (f.finding_text_ko <> '' or f.finding_language = 'KO'))
    returning m.finding_id
  )
  select array_agg(finding_id) into v_gone from gone;

  if v_gone is not null then
    -- 빠진 지적을 대상으로 삼던 공개 지적은 상위 5 에 빈칸이 생긴다 → 장부를 지워 다음 호출에서 다시 계산(미계산 우선).
    delete from public.finding_similar_done d
     where d.finding_id in (select s.finding_id from public.finding_similar s where s.similar_id = any (v_gone));
    delete from public.finding_similar s where s.finding_id = any (v_gone);
    delete from public.finding_similar s where s.similar_id = any (v_gone);
    delete from public.finding_similar_done d where d.finding_id = any (v_gone);
    v_rows := v_rows + cardinality(v_gone);
  end if;
  return v_rows;
end;
$$;
revoke all on function public.grm_finding_similar_sync_members(interval) from public, anon, authenticated;

-- 한 번 정리: 위 함수를 바로 한 번 부른다(12-15 실측 부적격 member 347행 → 그 지적에 닿는 엣지·장부 삭제).
-- 이후로는 일일 연결이 부를 때마다 같은 정리가 돈다.
select public.grm_finding_similar_sync_members();

-- ── ③ 캐나다 가짜 조항 ──────────────────────────────────────────────────────────────────
delete from public.finding_clause
 where citation_key = 'Canada C.02.000' and basis = 'hc_regulation_raw';

-- 적용 후 확인(전부 0 이어야 한다 / 첫 줄만 true):
--   select has_function_privilege('anon', 'public.findings_clause_edges(text[])', 'EXECUTE');            -- true
--   select count(*) from public.finding_similar s join public.findings a on a.finding_id = s.finding_id
--     join public.findings b on b.finding_id = s.similar_id
--    where not (a.scope_status = 'ok' and a.review_status <> 'rejected')
--       or not (b.scope_status = 'ok' and b.review_status <> 'rejected');                                -- 0
--   select count(*) from public.finding_clause where citation_key = 'Canada C.02.000';                    -- 0
