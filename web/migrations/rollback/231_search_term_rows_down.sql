-- 231 되돌리기: 함수·저장 표·트리거를 지우고, 지운 용어 연결 55건(2026-12-28 저장본)을 다시 넣는다.
begin;
drop trigger if exists search_data_changed on public.findings;
drop trigger if exists search_data_changed on public.finding_clause;
drop function if exists public.search_term_rows(jsonb, text);
drop function if exists public.search_term_cache_put(text, text, jsonb);
drop function if exists public.search_data_changed();
drop table if exists public.search_data_change;
drop table if exists public.search_term_cache;
insert into public.finding_term (finding_id, term_id, surface, confidence)
select v.* from (values
  ('finding-0fa7fbe64f5ce90fc64fb165', 'comparability', 'comparable', 0.90::numeric),
  ('finding-2dc874253e9a31a6677edd13', 'comparability', 'comparable', 0.90::numeric),
  ('finding-2ed90a338dfb6d92f0066516', 'comparability', 'comparable', 0.90::numeric),
  ('finding-429f90afe382dc56d5f5d005', 'comparability', 'comparable', 0.90::numeric),
  ('finding-6e1ee74f35c003cdd97eceac', 'comparability', 'comparable', 0.90::numeric),
  ('finding-9bf493917a7ed57b51247e80', 'comparability', 'comparable', 0.90::numeric),
  ('finding-a43a4990fb0260d45e68a206', 'comparability', 'comparable', 0.90::numeric),
  ('finding-b2356797570e573a529dc155', 'comparability', 'comparable', 0.90::numeric),
  ('finding-cebf1b1be1f9ee9815fbe8e9', 'comparability', 'comparable', 0.90::numeric),
  ('finding-d15a2ee43f0af7fac1cea3a0', 'comparability', 'comparable', 0.90::numeric),
  ('finding-d19c617519f8485175e55b0a', 'comparability', 'comparable', 0.90::numeric),
  ('finding-f2e0d518592ee50e6517e79f', 'comparability', 'comparable', 0.90::numeric),
  ('finding-0006b63dac01a8bc1f687c3d', 'business-operator-recall', 'Korea', 0.90::numeric),
  ('finding-0757bd959fb7ae0b114b87be', 'business-operator-recall', 'Korea', 1.00::numeric),
  ('finding-1e7620dc0602760524edafd3', 'business-operator-recall', 'Korea', 1.00::numeric),
  ('finding-1fd8c0f73631a03d00b99ba9', 'business-operator-recall', 'Korea', 1.00::numeric),
  ('finding-34609282caad61974832cbb0', 'business-operator-recall', 'Korea', 0.90::numeric),
  ('finding-424f81b94ae637f129aef467', 'business-operator-recall', 'Korea', 0.90::numeric),
  ('finding-76889991282e8eecde218fb5', 'business-operator-recall', 'Korea', 1.00::numeric),
  ('finding-ac0d9e2990b7107c777fc15a', 'business-operator-recall', 'Korea', 1.00::numeric),
  ('finding-0d8fe7dbdefeea635d2b4eaa', 'impurity-qualification', 'of Impurities', 0.90::numeric),
  ('finding-0e864984d1b503d3aec686cd', 'impurity-qualification', 'of Impurities', 0.90::numeric),
  ('finding-11bb79c66a7634f5920d13d2', 'impurity-qualification', 'of Impurities', 0.90::numeric),
  ('finding-08cb5fc40f47c4a4468b6dcf', 'seizure-injunction', 'seizure', 0.90::numeric),
  ('finding-0ef449882548025906e70578', 'seizure-injunction', 'seizure', 0.90::numeric),
  ('finding-170785a7f2e29da43a28a3b4', 'seizure-injunction', 'seizure', 0.90::numeric),
  ('finding-198e8b5915367a02ae5183c5', 'seizure-injunction', 'seizure', 0.90::numeric),
  ('finding-1e3bd2d8695e665127d6b68d', 'seizure-injunction', 'seizure', 0.90::numeric),
  ('finding-2106ad629e066416a111e2ec', 'seizure-injunction', 'seizure', 0.90::numeric),
  ('finding-2698260c74023a4617796446', 'seizure-injunction', 'seizure', 0.90::numeric),
  ('finding-452d72d1c354e4f9a193fb2c', 'seizure-injunction', 'seizure', 0.90::numeric),
  ('finding-4bd9f77b2d5831c641f17da8', 'seizure-injunction', 'seizure', 0.90::numeric),
  ('finding-5264525ccddac55567d48be4', 'seizure-injunction', 'seizure', 0.90::numeric),
  ('finding-68a3f9c455cc0beb6dd2a4be', 'seizure-injunction', 'seizure', 0.90::numeric),
  ('finding-6e0dd0343c5be534287f3381', 'seizure-injunction', 'seizure', 0.90::numeric),
  ('finding-73fcf5b8e75c6f68b79cfb6b', 'seizure-injunction', 'seizure', 0.90::numeric),
  ('finding-74dfc1ad0e85306f81069755', 'seizure-injunction', 'seizure', 0.90::numeric),
  ('finding-7829e51bb0b4dbe8cb28b497', 'seizure-injunction', 'seizure', 0.90::numeric),
  ('finding-82938d7faa6248dec4b1197a', 'seizure-injunction', 'seizure', 0.90::numeric),
  ('finding-8909f78fb0c41cc79c9b679e', 'seizure-injunction', 'seizure', 0.90::numeric),
  ('finding-91143b5d1cf637cfb1ac12df', 'seizure-injunction', 'seizure', 0.90::numeric),
  ('finding-94271e42a1f07f090fd190cc', 'seizure-injunction', 'seizure', 0.90::numeric),
  ('finding-a824021118d7fda162bd1ebc', 'seizure-injunction', 'seizure', 0.90::numeric),
  ('finding-a8b853cd7d559c3e09cecfdb', 'seizure-injunction', 'seizure', 0.90::numeric),
  ('finding-ae3916a15051deec6fab4484', 'seizure-injunction', 'seizure', 0.90::numeric),
  ('finding-bb67f5b6548f4eb7c95e67e5', 'seizure-injunction', 'seizure', 0.90::numeric),
  ('finding-bb77b602ddb7c39178f50ec4', 'seizure-injunction', 'seizure', 0.90::numeric),
  ('finding-c28b6224a55b208ccc8a4d71', 'seizure-injunction', 'seizure', 0.90::numeric),
  ('finding-c4bf9f6444446d1f32facf9b', 'seizure-injunction', 'seizure', 0.90::numeric),
  ('finding-c67944af7079034a206e1d10', 'seizure-injunction', 'seizure', 0.90::numeric),
  ('finding-c6bc23a3ed719ed30599f9ed', 'seizure-injunction', 'seizure', 0.90::numeric),
  ('finding-ce2924eaf3f42beea944e32e', 'seizure-injunction', 'seizure', 0.90::numeric),
  ('finding-cee880fe757e75d5889c935e', 'seizure-injunction', 'seizure', 0.90::numeric),
  ('finding-ef5731e95c021121d638f7ab', 'seizure-injunction', 'seizure', 0.90::numeric),
  ('finding-f2e0d518592ee50e6517e79f', 'seizure-injunction', 'seizure', 0.90::numeric)
) as v(finding_id, term_id, surface, confidence)
join public.findings f using (finding_id)
on conflict do nothing;
commit;
notify pgrst, 'reload schema';
