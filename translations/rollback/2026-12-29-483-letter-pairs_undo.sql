-- 편지 짝 3건 상세 채우기: 앞 값 보관과 되돌리기 (2026-12-29)
-- 앞 값에 서명자 이름이 있어 글은 적지 않고 지문(md5)만 적는다. 앞 값은 비공개 표 axis_fix_backup 에만 남는다.
-- 1) 은 PR 을 합치기 전에 한 번 돌린다. 합치면 바로 운영에 적용되기 때문이다. 기대 결과: 6줄.

-- 1) 보관
with v(finding_id, old_en, old_ko, new_en, new_ko) as (values
  ('finding-8bc9de9d833c3c738cb9e7f2','9cfb4caa72717f9e292f94b56ff2b3b4','19f9652025c052ed8a9bb48ccc232004','2b5762ca28b62372acadcfc9b9152149','e0115c55db064bf5c0340a6b292361a0'),
  ('finding-ec47993530444b9573637e11','46bbc940fe97a0878c156045404316df','0f83b3cf6320604a2c1dc6e04e0a839a','7cbaccbe6277d4b0db64ac4ce3f92a6a','ea404cccc43508457ab9590f640902d4'),
  ('finding-6a67811b06994406c844d243','7461e199a442f130adf6b64af914cdd3','25f4d6a22fa9f34c1107a92f11da8d00','6df111de98c497e7d410f2509686f6c7','3e0123adc7373ccab060837053f26957'))
insert into public.axis_fix_backup (table_name, row_key, column_name, old_value, reason)
select 'findings', f.finding_id, c.col, case c.col when 'detail_text' then f.detail_text else f.detail_text_ko end, '483 letter pair 1229'
  from v join public.findings f using (finding_id)
 cross join (values ('detail_text'), ('detail_text_ko')) c(col)
 where md5(f.detail_text) = v.old_en and md5(f.detail_text_ko) = v.old_ko
   and not exists (select 1 from public.axis_fix_backup b where b.table_name = 'findings' and b.row_key = f.finding_id
                    and b.column_name = c.col and b.reason = '483 letter pair 1229')
returning row_key, column_name;

-- 2) 되돌리기 (필요할 때만). 지금 글이 이 PR 의 새 글이고 보관한 글의 지문이 맞을 때만 바꾼다. 기대 결과: 3줄.
--    되돌린 뒤에는 저장소에서 Z-ZZZZPAIR1229-0001.json 도 빼야 폴더 전체를 다시 적용할 때 새 글로 돌아가지 않는다.
with v(finding_id, old_en, old_ko, new_en, new_ko) as (values
  ('finding-8bc9de9d833c3c738cb9e7f2','9cfb4caa72717f9e292f94b56ff2b3b4','19f9652025c052ed8a9bb48ccc232004','2b5762ca28b62372acadcfc9b9152149','e0115c55db064bf5c0340a6b292361a0'),
  ('finding-ec47993530444b9573637e11','46bbc940fe97a0878c156045404316df','0f83b3cf6320604a2c1dc6e04e0a839a','7cbaccbe6277d4b0db64ac4ce3f92a6a','ea404cccc43508457ab9590f640902d4'),
  ('finding-6a67811b06994406c844d243','7461e199a442f130adf6b64af914cdd3','25f4d6a22fa9f34c1107a92f11da8d00','6df111de98c497e7d410f2509686f6c7','3e0123adc7373ccab060837053f26957'))
update public.findings f set detail_text = e.old_value, detail_text_ko = k.old_value
  from v, public.axis_fix_backup e, public.axis_fix_backup k
 where f.finding_id = v.finding_id and md5(f.detail_text) = v.new_en and md5(f.detail_text_ko) = v.new_ko
   and e.table_name = 'findings' and e.row_key = v.finding_id and e.column_name = 'detail_text'
   and e.reason = '483 letter pair 1229' and md5(e.old_value) = v.old_en
   and k.table_name = 'findings' and k.row_key = v.finding_id and k.column_name = 'detail_text_ko'
   and k.reason = '483 letter pair 1229' and md5(k.old_value) = v.old_ko
returning f.finding_id;
