-- ============================================================================
-- BiteFlow Expansion Seed Script (Idempotent for Live Database)
-- Expands menu variety on existing 5 restaurants (+20 dishes)
-- Adds 3 new Ankara restaurants + managers + addresses + hours + 20 dishes
-- Total after running: 8 restaurants, 58 dishes across all 4 categories
-- ============================================================================

DO $$
DECLARE
    rid_anatolia  INT;
    rid_napoli    INT;
    rid_smash     INT;
    rid_sakura    INT;
    rid_green     INT;
    rid_bosphorus INT;
    rid_spice     INT;
    rid_pide      INT;
    aid_tmp       INT;
    mid_tmp       INT;
BEGIN
    SELECT restaurant_id INTO rid_anatolia FROM restaurant WHERE name = 'Anatolia Grill House' LIMIT 1;
    SELECT restaurant_id INTO rid_napoli   FROM restaurant WHERE name = 'Napoli Woodfire Pizzeria' LIMIT 1;
    SELECT restaurant_id INTO rid_smash    FROM restaurant WHERE name = 'Smash & Craft Burgers' LIMIT 1;
    SELECT restaurant_id INTO rid_sakura   FROM restaurant WHERE name = 'Sakura Sushi Bar' LIMIT 1;
    SELECT restaurant_id INTO rid_green    FROM restaurant WHERE name = 'Green Bowl Kitchen' LIMIT 1;

    -- ------------------------------------------------------------------------
    -- 1. Add 20 new dishes across existing 5 restaurants
    -- ------------------------------------------------------------------------
    IF rid_anatolia IS NOT NULL THEN
        INSERT INTO product (restaurant_id, product_name, description, category, price, is_available, discount_available, discount_percentage)
        SELECT v.rid, v.pname, v.pdesc, v.cat, v.price, TRUE, v.d_avail, v.d_pct
        FROM (VALUES
            (rid_anatolia, 'Urfa Kebab', 'Hand-minced mildly seasoned lamb skewer served with flatbread and sumac onions', 'Main Course', 270.00::NUMERIC, FALSE, NULL::NUMERIC),
            (rid_anatolia, 'Mixed Grill Platter', 'Assorted lamb shish, Adana kebab, chicken wings, and grilled tomatoes', 'Main Course', 440.00::NUMERIC, FALSE, NULL::NUMERIC),
            (rid_anatolia, 'Lahmacun (2 pcs)', 'Stone-baked thin flatbread topped with spiced minced beef and fresh parsley', 'Other', 150.00::NUMERIC, TRUE, 15.00::NUMERIC),
            (rid_anatolia, 'Kunefe with Pistachio', 'Warm shredded kadayif pastry filled with melted cheese and Antep pistachios', 'Sweets', 185.00::NUMERIC, FALSE, NULL::NUMERIC)
        ) AS v(rid, pname, pdesc, cat, price, d_avail, d_pct)
        WHERE NOT EXISTS (SELECT 1 FROM product p WHERE p.restaurant_id = v.rid AND p.product_name = v.pname);
    END IF;

    IF rid_napoli IS NOT NULL THEN
        INSERT INTO product (restaurant_id, product_name, description, category, price, is_available, discount_available, discount_percentage)
        SELECT v.rid, v.pname, v.pdesc, v.cat, v.price, TRUE, v.d_avail, v.d_pct
        FROM (VALUES
            (rid_napoli, 'Quattro Formaggi', 'Wood-fired pizza with mozzarella, gorgonzola, parmesan, and fontina', 'Main Course', 290.00::NUMERIC, FALSE, NULL::NUMERIC),
            (rid_napoli, 'Truffle Burrata Pizza', 'San Marzano tomatoes, creamy burrata, arugula, and black truffle drizzle', 'Main Course', 340.00::NUMERIC, FALSE, NULL::NUMERIC),
            (rid_napoli, 'Garlic Rosemary Focaccia', 'Warm oven-baked sourdough focaccia with extra virgin olive oil and sea salt', 'Other', 95.00::NUMERIC, TRUE, 15.00::NUMERIC),
            (rid_napoli, 'Panna Cotta Berry Coulis', 'Silky vanilla cream pudding topped with house-simmered forest berries', 'Sweets', 135.00::NUMERIC, FALSE, NULL::NUMERIC)
        ) AS v(rid, pname, pdesc, cat, price, d_avail, d_pct)
        WHERE NOT EXISTS (SELECT 1 FROM product p WHERE p.restaurant_id = v.rid AND p.product_name = v.pname);
    END IF;

    IF rid_smash IS NOT NULL THEN
        INSERT INTO product (restaurant_id, product_name, description, category, price, is_available, discount_available, discount_percentage)
        SELECT v.rid, v.pname, v.pdesc, v.cat, v.price, TRUE, v.d_avail, v.d_pct
        FROM (VALUES
            (rid_smash, 'Crispy Spicy Chicken Burger', 'Buttermilk fried chicken thigh, spicy slaw, pickles, and brioche bun', 'Main Course', 245.00::NUMERIC, FALSE, NULL::NUMERIC),
            (rid_smash, 'BBQ Bacon Cheeseburger', 'Double beef patty, smoked beef bacon, aged cheddar, and hickory BBQ glaze', 'Main Course', 320.00::NUMERIC, FALSE, NULL::NUMERIC),
            (rid_smash, 'Crispy Onion Rings (8 pcs)', 'Beer-battered golden onion rings with smoky chipotle dip', 'Other', 95.00::NUMERIC, FALSE, NULL::NUMERIC),
            (rid_smash, 'Warm Chocolate Brownie', 'Fudgy Belgian dark chocolate square served with sea salt flakes', 'Sweets', 130.00::NUMERIC, TRUE, 10.00::NUMERIC)
        ) AS v(rid, pname, pdesc, cat, price, d_avail, d_pct)
        WHERE NOT EXISTS (SELECT 1 FROM product p WHERE p.restaurant_id = v.rid AND p.product_name = v.pname);
    END IF;

    IF rid_sakura IS NOT NULL THEN
        INSERT INTO product (restaurant_id, product_name, description, category, price, is_available, discount_available, discount_percentage)
        SELECT v.rid, v.pname, v.pdesc, v.cat, v.price, TRUE, v.d_avail, v.d_pct
        FROM (VALUES
            (rid_sakura, 'Spicy Tuna Roll (8 pcs)', 'Sashimi-grade yellowfin tuna, cucumber, scallions, and spicy mayo', 'Main Course', 310.00::NUMERIC, FALSE, NULL::NUMERIC),
            (rid_sakura, 'Dragon Tempura Roll (8 pcs)', 'Crispy shrimp tempura, ripe avocado, tobiko roe, and unagi glaze', 'Main Course', 340.00::NUMERIC, TRUE, 15.00::NUMERIC),
            (rid_sakura, 'Steamed Edamame with Sea Salt', 'Tender soybeans steamed fresh and tossed with flaky sea salt', 'Other', 105.00::NUMERIC, FALSE, NULL::NUMERIC),
            (rid_sakura, 'Mochi Ice Cream Trio', 'Japanese rice dough filled with matcha, mango, and vanilla bean gelato', 'Sweets', 150.00::NUMERIC, FALSE, NULL::NUMERIC)
        ) AS v(rid, pname, pdesc, cat, price, d_avail, d_pct)
        WHERE NOT EXISTS (SELECT 1 FROM product p WHERE p.restaurant_id = v.rid AND p.product_name = v.pname);
    END IF;

    IF rid_green IS NOT NULL THEN
        INSERT INTO product (restaurant_id, product_name, description, category, price, is_available, discount_available, discount_percentage)
        SELECT v.rid, v.pname, v.pdesc, v.cat, v.price, TRUE, v.d_avail, v.d_pct
        FROM (VALUES
            (rid_green, 'Mediterranean Falafel Quinoa Bowl', 'Crispy herb falafel, tri-color quinoa, hummus, avocado, and tahini dressing', 'Main Course', 225.00::NUMERIC, TRUE, 10.00::NUMERIC),
            (rid_green, 'Avocado Salmon Poke Bowl', 'Seared salmon, sushi rice, edamame, mango, avocado, and sesame ponzu', 'Main Course', 310.00::NUMERIC, FALSE, NULL::NUMERIC),
            (rid_green, 'Roasted Pumpkin Soup', 'Velvety roasted squash soup finished with toasted pumpkin seeds', 'Other', 115.00::NUMERIC, FALSE, NULL::NUMERIC),
            (rid_green, 'Iced Hibiscus Berry Tea', 'Chilled herbal infusion of hibiscus petals, rosehip, and fresh mint', 'Drinks', 85.00::NUMERIC, FALSE, NULL::NUMERIC)
        ) AS v(rid, pname, pdesc, cat, price, d_avail, d_pct)
        WHERE NOT EXISTS (SELECT 1 FROM product p WHERE p.restaurant_id = v.rid AND p.product_name = v.pname);

        -- Assign Manager 5 to Green Bowl Kitchen if not already assigned
        IF NOT EXISTS (SELECT 1 FROM member WHERE email = 'manager5@biteflow.com') THEN
            INSERT INTO member (email, first_name, middle_name, last_name, password_hash, phone_number)
            VALUES ('manager5@biteflow.com', 'Selin', NULL, 'Yildiz', crypt('manager123', gen_salt('bf', 12)), '05323000005')
            RETURNING member_id INTO mid_tmp;

            INSERT INTO restaurant_manager (member_id, restaurant_id) VALUES (mid_tmp, rid_green);
        END IF;
    END IF;

    -- ------------------------------------------------------------------------
    -- 2. Restaurant #6: Bosphorus Seafood & Meze (Cankaya / GOP)
    -- ------------------------------------------------------------------------
    SELECT restaurant_id INTO rid_bosphorus FROM restaurant WHERE name = 'Bosphorus Seafood & Meze' LIMIT 1;
    IF rid_bosphorus IS NULL THEN
        INSERT INTO address (address_title, province, district, subdistrict, neighborhood, street, floor, building_no, latitude, longitude, details)
        VALUES ('Bosphorus Seafood House', 'Ankara', 'Cankaya', 'GOP', 'Gaziosmanpasa', 'Arjantin Caddesi', 'G', '27', 39.891400, 32.868900, 'Corner garden terrace')
        RETURNING address_id INTO aid_tmp;

        INSERT INTO restaurant (address_id, name, phone_number, email, min_order_amount)
        VALUES (aid_tmp, 'Bosphorus Seafood & Meze', '03124686600', 'hello@bosphorusseafood.com', 220.00)
        RETURNING restaurant_id INTO rid_bosphorus;

        INSERT INTO restaurant_working_hours (restaurant_id, day, opening_time, closing_time)
        SELECT rid_bosphorus, d.day, '11:00'::TIME, '23:30'::TIME
        FROM (VALUES ('Monday'),('Tuesday'),('Wednesday'),('Thursday'),('Friday'),('Saturday'),('Sunday')) AS d(day);

        INSERT INTO restaurant_delivery_type (restaurant_id, delivery_type) VALUES
        (rid_bosphorus, 'Platform_carrier'), (rid_bosphorus, 'Restaurant_carrier'), (rid_bosphorus, 'Pick_up');

        INSERT INTO restaurant_cuisine (restaurant_id, cuisine_type) VALUES
        (rid_bosphorus, 'Seafood'), (rid_bosphorus, 'Mediterranean');

        INSERT INTO product (restaurant_id, product_name, description, category, price, is_available, discount_available, discount_percentage) VALUES
        (rid_bosphorus, 'Grilled Sea Bass (Levrek)',        'Whole Aegean sea bass grilled with lemon, thyme, and roasted baby potatoes', 'Main Course', 390.00, TRUE, FALSE, NULL),
        (rid_bosphorus, 'Butter Garlic Shrimp Casserole',   'Clay-pot shrimp baked in garlic herb butter and topped with kashar',     'Main Course', 360.00, TRUE, TRUE,  10.00),
        (rid_bosphorus, 'Crispy Calamari Rings',            'Golden fried squid rings served with house tartar sauce and arugula',       'Other',       240.00, TRUE, FALSE, NULL),
        (rid_bosphorus, 'Aegean Meze Trio',                 'Trio of olive-oil fava, smoky eggplant haydari, and sea beans',           'Other',       195.00, TRUE, FALSE, NULL),
        (rid_bosphorus, 'Turnip Juice (Salgam)',            'Traditional chilled fermented black carrot and turnip drink',             'Drinks',       55.00, TRUE, FALSE, NULL),
        (rid_bosphorus, 'Sparkling Mineral Water',          'Chilled Uludag sparkling mineral water with fresh lemon wedge',           'Drinks',       40.00, TRUE, FALSE, NULL),
        (rid_bosphorus, 'Tahini Halva Souffle',             'Warm oven-baked tahini halva pudding with crushed walnuts',               'Sweets',      165.00, TRUE, FALSE, NULL);

        IF NOT EXISTS (SELECT 1 FROM member WHERE email = 'manager6@biteflow.com') THEN
            INSERT INTO member (email, first_name, middle_name, last_name, password_hash, phone_number)
            VALUES ('manager6@biteflow.com', 'Emre', NULL, 'Kaptan', crypt('manager123', gen_salt('bf', 12)), '05323000006')
            RETURNING member_id INTO mid_tmp;
            INSERT INTO restaurant_manager (member_id, restaurant_id) VALUES (mid_tmp, rid_bosphorus);
        END IF;
    END IF;

    -- ------------------------------------------------------------------------
    -- 3. Restaurant #7: Spice Route Indian Kitchen (Cankaya / Cayyolu)
    -- ------------------------------------------------------------------------
    SELECT restaurant_id INTO rid_spice FROM restaurant WHERE name = 'Spice Route Indian Kitchen' LIMIT 1;
    IF rid_spice IS NULL THEN
        INSERT INTO address (address_title, province, district, subdistrict, neighborhood, street, floor, building_no, latitude, longitude, details)
        VALUES ('Spice Route Kitchen', 'Ankara', 'Cankaya', 'Cayyolu', 'Umit', '2432. Cadde', 'G', '42', 39.889100, 32.694200, 'Street-level dining hall')
        RETURNING address_id INTO aid_tmp;

        INSERT INTO restaurant (address_id, name, phone_number, email, min_order_amount)
        VALUES (aid_tmp, 'Spice Route Indian Kitchen', '03122357700', 'orders@spiceroute.com', 190.00)
        RETURNING restaurant_id INTO rid_spice;

        INSERT INTO restaurant_working_hours (restaurant_id, day, opening_time, closing_time)
        SELECT rid_spice, d.day, '11:30'::TIME, '23:00'::TIME
        FROM (VALUES ('Monday'),('Tuesday'),('Wednesday'),('Thursday'),('Friday'),('Saturday'),('Sunday')) AS d(day);

        INSERT INTO restaurant_delivery_type (restaurant_id, delivery_type) VALUES
        (rid_spice, 'Platform_carrier'), (rid_spice, 'Restaurant_carrier'), (rid_spice, 'Pick_up');

        INSERT INTO restaurant_cuisine (restaurant_id, cuisine_type) VALUES
        (rid_spice, 'Indian'), (rid_spice, 'Curry & Tandoori');

        INSERT INTO product (restaurant_id, product_name, description, category, price, is_available, discount_available, discount_percentage) VALUES
        (rid_spice, 'Butter Chicken (Murgh Makhani)', 'Tandoori chicken simmered in spiced tomato-butter sauce with basmati rice', 'Main Course', 310.00, TRUE, TRUE,  10.00),
        (rid_spice, 'Lamb Rogan Josh',                'Slow-braised Kashmiri spiced lamb curry served with steamed saffron rice',   'Main Course', 350.00, TRUE, FALSE, NULL),
        (rid_spice, 'Garlic Butter Naan (2 pcs)',       'Tandoor-baked leavened flatbread brushed with roasted garlic and ghee',     'Other',        85.00, TRUE, FALSE, NULL),
        (rid_spice, 'Crispy Vegetable Samosa (3 pcs)',  'Golden pastries stuffed with spiced potatoes, peas, and mint chutney',      'Other',       120.00, TRUE, FALSE, NULL),
        (rid_spice, 'Mango Lassi',                      'Chilled yogurt smoothie blended with ripe Alphonso mango and cardamom',     'Drinks',       95.00, TRUE, FALSE, NULL),
        (rid_spice, 'Iced Masala Chai',                 'Spiced black milk tea brewed with cinnamon, ginger, and cloves over ice',   'Drinks',       80.00, TRUE, FALSE, NULL),
        (rid_spice, 'Warm Gulab Jamun',                 'Soft caramelized milk dumplings steeped in fragrant rose-cardamom syrup',    'Sweets',      135.00, TRUE, FALSE, NULL);

        IF NOT EXISTS (SELECT 1 FROM member WHERE email = 'manager7@biteflow.com') THEN
            INSERT INTO member (email, first_name, middle_name, last_name, password_hash, phone_number)
            VALUES ('manager7@biteflow.com', 'Arjun', NULL, 'Kapoor', crypt('manager123', gen_salt('bf', 12)), '05323000007')
            RETURNING member_id INTO mid_tmp;
            INSERT INTO restaurant_manager (member_id, restaurant_id) VALUES (mid_tmp, rid_spice);
        END IF;
    END IF;

    -- ------------------------------------------------------------------------
    -- 4. Restaurant #8: Artisan Pide & Lahmacun Firini (Golbasi / Incek)
    -- ------------------------------------------------------------------------
    SELECT restaurant_id INTO rid_pide FROM restaurant WHERE name = 'Artisan Pide & Lahmacun Firini' LIMIT 1;
    IF rid_pide IS NULL THEN
        INSERT INTO address (address_title, province, district, subdistrict, neighborhood, street, floor, building_no, latitude, longitude, details)
        VALUES ('Artisan Stone Oven', 'Ankara', 'Golbasi', 'Incek', 'Kizilcasar', 'Sehit Savci Mehmet Selim Kiraz Blv', 'G', '76', 39.816800, 32.728900, 'Across university boulevard')
        RETURNING address_id INTO aid_tmp;

        INSERT INTO restaurant (address_id, name, phone_number, email, min_order_amount)
        VALUES (aid_tmp, 'Artisan Pide & Lahmacun Firini', '03124628800', 'contact@artisanpide.com', 130.00)
        RETURNING restaurant_id INTO rid_pide;

        INSERT INTO restaurant_working_hours (restaurant_id, day, opening_time, closing_time)
        SELECT rid_pide, d.day, '09:30'::TIME, '22:30'::TIME
        FROM (VALUES ('Monday'),('Tuesday'),('Wednesday'),('Thursday'),('Friday'),('Saturday'),('Sunday')) AS d(day);

        INSERT INTO restaurant_delivery_type (restaurant_id, delivery_type) VALUES
        (rid_pide, 'Platform_carrier'), (rid_pide, 'Restaurant_carrier'), (rid_pide, 'Pick_up');

        INSERT INTO restaurant_cuisine (restaurant_id, cuisine_type) VALUES
        (rid_pide, 'Turkish Pide'), (rid_pide, 'Bakery & Grill');

        INSERT INTO product (restaurant_id, product_name, description, category, price, is_available, discount_available, discount_percentage) VALUES
        (rid_pide, 'Kusbasili Kasarli Pide',          'Oak-fired crispy pide topped with diced beef tenderloin, peppers, and kashar', 'Main Course', 260.00, TRUE, FALSE, NULL),
        (rid_pide, 'Kavurmali Pide',                  'Black Sea style stone-baked pide with slow-cooked braised beef and butter',     'Main Course', 295.00, TRUE, TRUE,  10.00),
        (rid_pide, 'Crispy Antep Lahmacun (3 pcs)',   'Thin wood-fired garlic-spiced lahmacun served with lemon and sumac greens',     'Other',       210.00, TRUE, FALSE, NULL),
        (rid_pide, 'Ezogelin Lentil Soup',            'Slow-simmered red lentil, bulgur, and dried mint soup with toasted bread',      'Other',        90.00, TRUE, FALSE, NULL),
        (rid_pide, 'Homemade Ayran',                  'Traditional copper-cup frothy yogurt drink lightly salted',                      'Drinks',       45.00, TRUE, FALSE, NULL),
        (rid_pide, 'Sutlac (Baked Rice Pudding)',     'Caramelized oven-baked Turkish rice pudding topped with roasted hazelnuts',     'Sweets',      120.00, TRUE, FALSE, NULL);

        IF NOT EXISTS (SELECT 1 FROM member WHERE email = 'manager8@biteflow.com') THEN
            INSERT INTO member (email, first_name, middle_name, last_name, password_hash, phone_number)
            VALUES ('manager8@biteflow.com', 'Yusuf', NULL, 'Karadeniz', crypt('manager123', gen_salt('bf', 12)), '05323000008')
            RETURNING member_id INTO mid_tmp;
            INSERT INTO restaurant_manager (member_id, restaurant_id) VALUES (mid_tmp, rid_pide);
        END IF;
    END IF;

    -- ------------------------------------------------------------------------
    -- 5. Shared Cuisines Across Restaurants (multi-kitchen filtering)
    -- ------------------------------------------------------------------------
    INSERT INTO restaurant_cuisine (restaurant_id, cuisine_type)
    SELECT r.restaurant_id, v.ctype
    FROM (VALUES
        ('Anatolia Grill House',           'Turkish'),
        ('Artisan Pide & Lahmacun Firini', 'Turkish'),
        ('Bosphorus Seafood & Meze',       'Turkish'),
        ('Artisan Pide & Lahmacun Firini', 'Grill & BBQ'),
        ('Smash & Craft Burgers',          'Grill & BBQ'),
        ('Napoli Woodfire Pizzeria',       'Mediterranean'),
        ('Green Bowl Kitchen',             'Mediterranean'),
        ('Sakura Sushi Bar',               'Asian'),
        ('Spice Route Indian Kitchen',     'Asian'),
        ('Sakura Sushi Bar',               'Healthy')
    ) AS v(rname, ctype)
    INNER JOIN restaurant r ON r.name = v.rname
    ON CONFLICT (restaurant_id, cuisine_type) DO NOTHING;
END $$;
