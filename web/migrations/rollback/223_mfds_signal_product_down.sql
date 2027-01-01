-- 223 되돌리기. 원천(raw_signals)과 허가 자료(222)는 그대로라 link_mfds_signal_products.py 로 다시 채울 수 있다.
drop function if exists public.mfds_signal_product_gaps();
drop function if exists public.mfds_signals_same_ingredient(text);
drop function if exists public.mfds_signal_product_replace(jsonb);
drop table if exists public.mfds_signal_product;
drop table if exists public.mfds_signal_scope;
drop table if exists public.mfds_item_unlisted;
drop table if exists public.mfds_ingredient_key;
drop index if exists public.mfds_permit_item_main_uncoded_gin;
