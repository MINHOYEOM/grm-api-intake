-- survey 가 만든 rows.jsonl 을 246 표에 넣고 크기를 잰다(:rows = 파일 경로). 운영 DB 와 무관한 빈 DB.
\set ON_ERROR_STOP on
create temp table raw(n bigserial, j jsonb);
\copy raw(j) from program 'cat /tmp/foreign_rows.jsonl' with (format csv, quote e'\x01', delimiter e'\x02')
do $$
declare lo bigint := 0; hi bigint; n integer := 0; r jsonb; s text;
begin
  select max(raw.n) into hi from raw;
  while lo < hi loop
    select jsonb_agg(j) into r from raw where raw.n > lo and raw.n <= lo + 1000;
    n := n + public.foreign_permit_upsert(r, current_date);
    lo := lo + 1000;
  end loop;
  for s in select distinct source from public.foreign_permit_item loop
    raise notice '% %', s, public.foreign_permit_finish(s, current_date, current_date,
                             (select count(*)::int from public.foreign_permit_item where source = s));
  end loop;
end $$;
vacuum analyze public.foreign_permit_item;
select c.relname, pg_size_pretty(pg_relation_size(c.oid)) as size, pg_relation_size(c.oid) as bytes
  from pg_class c join pg_namespace n on n.oid = c.relnamespace
 where n.nspname = 'public' and c.relname like 'foreign_%' and c.relkind in ('r', 'i') order by 3 desc;
select 'TOTAL' as t, pg_size_pretty(sum(pg_total_relation_size(c.oid))) as size, sum(pg_total_relation_size(c.oid)) as bytes
  from pg_class c join pg_namespace n on n.oid = c.relnamespace where n.nspname = 'public' and c.relname like 'foreign_%' and c.relkind = 'r';
select source, count(*), pg_size_pretty(sum(pg_column_size(i.*))) from public.foreign_permit_item i group by 1 order by 1;
\timing on
select jsonb_array_length(public.foreign_firm_search('pharma', 20));
select (public.foreign_permit_items('US', (select holder_key from public.foreign_permit_firm where country = 'US' order by n_permits + n_other desc limit 1))->>'total');
\timing off
select country, count(*) as firms, sum(n_permits) as firm_permits, sum(n_other) as other_products, sum(n_unmarked) as unmarked,
       count(*) filter (where n_permits + n_other > 0 and n_unmarked > 0) as firms_with_both from public.foreign_permit_firm group by 1;
select country, count(distinct public.foreign_permit_base(country, permit_no)) as permits,
       count(distinct product_key) filter (where public.foreign_permit_base(country, permit_no) is null) as no_permit
  from public.foreign_permit_item where is_active group by 1;
\copy (select jsonb_agg(f) from public.foreign_permit_firm f) to '/tmp/foreign_firms.json'
