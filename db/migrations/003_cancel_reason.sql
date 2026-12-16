-- Migration 003: Cancellation sub-statuses (customer / restaurant / carrier)
-- and persistent cancellation_reason storage on orders.
-- Safe to run multiple times (idempotent) on an already-seeded BiteFlow DB.

BEGIN;

ALTER TABLE orders ALTER COLUMN order_status TYPE VARCHAR(50);
ALTER TABLE orders ADD COLUMN IF NOT EXISTS cancellation_reason TEXT;

DO $$
DECLARE
    con RECORD;
BEGIN
    FOR con IN
        SELECT c.conname
        FROM pg_constraint c
        JOIN pg_class rel ON rel.oid = c.conrelid
        WHERE rel.relname = 'orders'
          AND c.contype = 'c'
          AND pg_get_constraintdef(c.oid) LIKE '%order_status%'
    LOOP
        EXECUTE format('ALTER TABLE orders DROP CONSTRAINT %I', con.conname);
    END LOOP;
END $$;

UPDATE orders
SET order_status = 'Cancelled by customer'
WHERE order_status = 'Cancelled';

ALTER TABLE orders ADD CONSTRAINT chk_orders_status CHECK (
    order_status IN (
        'Order Confirmed',
        'Preparing',
        'On the way',
        'Delivered',
        'Cancelled by customer',
        'Cancelled by restaurant',
        'Cancelled because of carrier problems'
    )
);

COMMIT;
