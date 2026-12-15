-- Migration 001: Preserve order/review history (ON DELETE RESTRICT)
-- and enforce {disjoint, total} specialization on member subtypes.
-- Safe to run multiple times (idempotent) on an already-seeded BiteFlow DB.

BEGIN;

DO $$
DECLARE
    fk RECORD;
    spec RECORD;
BEGIN
    FOR fk IN
        SELECT * FROM (VALUES
            ('restaurant_manager', 'restaurant_id', 'restaurant', 'restaurant_id', 'fk_restaurant_manager_restaurant'),
            ('orders',             'restaurant_id', 'restaurant', 'restaurant_id', 'fk_orders_restaurant'),
            ('orders',             'customer_id',   'customer',   'customer_id',   'fk_orders_customer'),
            ('order_items',        'product_id',    'product',    'product_id',    'fk_order_items_product'),
            ('restaurant_review',  'customer_id',   'customer',   'customer_id',   'fk_review_customer'),
            ('restaurant_review',  'restaurant_id', 'restaurant', 'restaurant_id', 'fk_review_restaurant')
        ) AS t(tbl, col, ref_tbl, ref_col, new_name)
    LOOP
        FOR spec IN
            SELECT c.conname
            FROM pg_constraint c
            JOIN pg_class rel ON rel.oid = c.conrelid
            JOIN pg_attribute att ON att.attrelid = rel.oid AND att.attnum = ANY(c.conkey)
            WHERE rel.relname = fk.tbl
              AND c.contype = 'f'
              AND att.attname = fk.col
              AND c.confrelid = fk.ref_tbl::regclass
        LOOP
            EXECUTE format('ALTER TABLE %I DROP CONSTRAINT %I', fk.tbl, spec.conname);
        END LOOP;

        EXECUTE format(
            'ALTER TABLE %I ADD CONSTRAINT %I FOREIGN KEY (%I) REFERENCES %I(%I) ON DELETE RESTRICT',
            fk.tbl, fk.new_name, fk.col, fk.ref_tbl, fk.ref_col
        );
    END LOOP;
END $$;

CREATE OR REPLACE FUNCTION enforce_member_subtype_disjoint()
RETURNS TRIGGER AS $$
DECLARE
    has_other BOOLEAN := FALSE;
BEGIN
    IF TG_TABLE_NAME = 'admin' THEN
        SELECT EXISTS(SELECT 1 FROM customer WHERE member_id = NEW.member_id)
            OR EXISTS(SELECT 1 FROM restaurant_manager WHERE member_id = NEW.member_id)
        INTO has_other;
    ELSIF TG_TABLE_NAME = 'customer' THEN
        SELECT EXISTS(SELECT 1 FROM admin WHERE member_id = NEW.member_id)
            OR EXISTS(SELECT 1 FROM restaurant_manager WHERE member_id = NEW.member_id)
        INTO has_other;
    ELSIF TG_TABLE_NAME = 'restaurant_manager' THEN
        SELECT EXISTS(SELECT 1 FROM admin WHERE member_id = NEW.member_id)
            OR EXISTS(SELECT 1 FROM customer WHERE member_id = NEW.member_id)
        INTO has_other;
    END IF;

    IF has_other THEN
        RAISE EXCEPTION 'Disjoint subtype violation: member % already belongs to another role', NEW.member_id
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_admin_disjoint ON admin;
CREATE TRIGGER trg_admin_disjoint
    BEFORE INSERT OR UPDATE OF member_id ON admin
    FOR EACH ROW EXECUTE FUNCTION enforce_member_subtype_disjoint();

DROP TRIGGER IF EXISTS trg_customer_disjoint ON customer;
CREATE TRIGGER trg_customer_disjoint
    BEFORE INSERT OR UPDATE OF member_id ON customer
    FOR EACH ROW EXECUTE FUNCTION enforce_member_subtype_disjoint();

DROP TRIGGER IF EXISTS trg_manager_disjoint ON restaurant_manager;
CREATE TRIGGER trg_manager_disjoint
    BEFORE INSERT OR UPDATE OF member_id ON restaurant_manager
    FOR EACH ROW EXECUTE FUNCTION enforce_member_subtype_disjoint();

CREATE OR REPLACE FUNCTION enforce_member_has_subtype()
RETURNS TRIGGER AS $$
DECLARE
    target_mid INT;
    has_role   BOOLEAN := FALSE;
BEGIN
    IF TG_OP = 'DELETE' THEN
        target_mid := OLD.member_id;
    ELSE
        target_mid := NEW.member_id;
    END IF;

    IF EXISTS (SELECT 1 FROM member WHERE member_id = target_mid) THEN
        SELECT EXISTS(SELECT 1 FROM admin WHERE member_id = target_mid)
            OR EXISTS(SELECT 1 FROM customer WHERE member_id = target_mid)
            OR EXISTS(SELECT 1 FROM restaurant_manager WHERE member_id = target_mid)
        INTO has_role;

        IF NOT has_role THEN
            RAISE EXCEPTION 'Total specialization violation: member % must belong to at least one role', target_mid
                USING ERRCODE = 'check_violation';
        END IF;
    END IF;
    RETURN NULL;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_member_total_insert ON member;
CREATE CONSTRAINT TRIGGER trg_member_total_insert
    AFTER INSERT ON member
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION enforce_member_has_subtype();

DROP TRIGGER IF EXISTS trg_admin_total_delete ON admin;
CREATE CONSTRAINT TRIGGER trg_admin_total_delete
    AFTER DELETE OR UPDATE OF member_id ON admin
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION enforce_member_has_subtype();

DROP TRIGGER IF EXISTS trg_customer_total_delete ON customer;
CREATE CONSTRAINT TRIGGER trg_customer_total_delete
    AFTER DELETE OR UPDATE OF member_id ON customer
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION enforce_member_has_subtype();

DROP TRIGGER IF EXISTS trg_manager_total_delete ON restaurant_manager;
CREATE CONSTRAINT TRIGGER trg_manager_total_delete
    AFTER DELETE OR UPDATE OF member_id ON restaurant_manager
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION enforce_member_has_subtype();

-- Verify existing records satisfy {disjoint, total} specialization
DO $$
DECLARE
    orphan_cnt INT;
    dup_cnt    INT;
BEGIN
    SELECT COUNT(*) INTO orphan_cnt
    FROM member m
    WHERE NOT EXISTS (SELECT 1 FROM admin a WHERE a.member_id = m.member_id)
      AND NOT EXISTS (SELECT 1 FROM customer c WHERE c.member_id = m.member_id)
      AND NOT EXISTS (SELECT 1 FROM restaurant_manager rm WHERE rm.member_id = m.member_id);

    SELECT COUNT(*) INTO dup_cnt
    FROM member m
    WHERE (
        (CASE WHEN EXISTS (SELECT 1 FROM admin a WHERE a.member_id = m.member_id) THEN 1 ELSE 0 END) +
        (CASE WHEN EXISTS (SELECT 1 FROM customer c WHERE c.member_id = m.member_id) THEN 1 ELSE 0 END) +
        (CASE WHEN EXISTS (SELECT 1 FROM restaurant_manager rm WHERE rm.member_id = m.member_id) THEN 1 ELSE 0 END)
    ) > 1;

    IF orphan_cnt > 0 OR dup_cnt > 0 THEN
        RAISE EXCEPTION 'Existing member data violates subtype rules (orphans=%, overlaps=%)', orphan_cnt, dup_cnt;
    END IF;
END $$;

COMMIT;
