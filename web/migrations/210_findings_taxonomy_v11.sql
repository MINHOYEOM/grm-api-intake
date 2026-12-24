-- FIND-1 taxonomy v11 -- taxonomy_version CHECK 에 v11 을 더한다(064 와 같은 방식). 기존 행은 건드리지 않는다.
-- v11 은 '기타 품질시스템'으로 떨어지기 직전에만 보는 마지막 단계다(grm_findings.py v11 change log 참조).
-- 순서: 이 마이그레이션을 먼저 적용하고 코드를 머지한다. 반대로 하면 새 수집분의 적재가 CHECK 에 막힌다.
do $$
declare
  loop_rec record;
begin
  for loop_rec in
    select con.conname
    from pg_constraint con
    join pg_class rel on rel.oid = con.conrelid
    join pg_namespace nsp on nsp.oid = rel.relnamespace
    where nsp.nspname = 'public'
      and rel.relname = 'findings'
      and con.contype = 'c'
      and pg_get_constraintdef(con.oid) like '%taxonomy_version%'
  loop
    execute format('alter table public.findings drop constraint %I', loop_rec.conname);
  end loop;

  alter table public.findings
    add constraint findings_taxonomy_version_v1v2v3v4v5v6v7v8v9v10v11_check
    check (taxonomy_version in (
      'grm-finding-taxonomy/v1', 'grm-finding-taxonomy/v2', 'grm-finding-taxonomy/v3',
      'grm-finding-taxonomy/v4', 'grm-finding-taxonomy/v5', 'grm-finding-taxonomy/v6',
      'grm-finding-taxonomy/v7', 'grm-finding-taxonomy/v8',
      'grm-finding-taxonomy/v9', 'grm-finding-taxonomy/v10',
      'grm-finding-taxonomy/v11'
    ));
end;
$$;

-- 검증: select pg_get_constraintdef(oid) from pg_constraint where conname = 'findings_taxonomy_version_v1v2v3v4v5v6v7v8v9v10v11_check';
