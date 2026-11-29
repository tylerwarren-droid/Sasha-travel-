-- 063 · Sasha 424 · Q1 (KANOE 27 Nov 19:02): S-81's deposit request built from the venue's words is DELETED at source (payments_t0.py,
-- its approve route and its WhatsApp question are gone). payment_requests (024) held those requests, including venue_terms_quote:
-- the venue's own words as a deposit term. Nothing writes or reads the table any more, so it goes. Apply after 062 (or instead of it:
-- dropping the table drops refundable_until too).
-- ⚠ DESTRUCTIVE: it deletes the table and every row in it. ⛔ NOT APPLIED by any session: Tyler approves, then the chat applies it
-- (preview, transaction, verify).

-- PREVIEW (read-only, COUNTS ONLY: never the venues' words)
select count(*) as rows_in_payment_requests from payment_requests;   -- skip if the table is absent

begin;
drop table if exists payment_requests;
commit;

-- VERIFY (read-only): 0 rows
select table_name from information_schema.tables where table_schema = 'public' and table_name = 'payment_requests';
