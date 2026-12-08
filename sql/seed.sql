INSERT INTO meta (key, value) VALUES
    ('today', '2026-12-01');

INSERT INTO customers (email, name) VALUES
    ('maya@example.com', 'Maya Chen'),
    ('leo@example.com', 'Leo Okafor'),
    ('priya@example.com', 'Priya Nair'),
    ('sam@example.com', 'Sam Rivera'),
    ('nora@example.com', 'Nora Lindqvist'),
    ('omar@example.com', 'Omar Haddad');

INSERT INTO orders (order_id, email, delivered_on) VALUES
    ('1001', 'maya@example.com', '2026-11-21'),
    ('1042', 'maya@example.com', '2026-10-17'),
    ('1043', 'leo@example.com', '2025-10-27'),
    ('1044', 'leo@example.com', '2026-11-01'),
    ('1050', 'priya@example.com', '2026-11-20'),
    ('1051', 'priya@example.com', '2026-11-15'),
    ('1060', 'sam@example.com', '2026-11-27'),
    ('1061', 'sam@example.com', '2026-11-22'),
    ('1062', 'nora@example.com', '2026-11-25'),
    ('1063', 'nora@example.com', '2026-11-18'),
    ('1080', 'omar@example.com', '2026-11-24');

INSERT INTO order_lines (order_id, sku, name, category, unit_price, quantity, final_sale) VALUES
    ('1001', 'LMP-12', 'Desk lamp', 'home', 35.00, 1, false),
    ('1042', 'HP-200', 'Wireless headphones', 'electronics', 89.00, 1, false),
    ('1042', 'LMP-12', 'Desk lamp', 'home', 35.00, 1, false),
    ('1043', 'TAB-10', 'Tablet', 'electronics', 329.00, 1, false),
    ('1044', 'THR-02', 'Throw blanket', 'home', 48.00, 1, false),
    ('1050', 'MUG-01', 'Stoneware mug', 'kitchen', 18.00, 3, false),
    ('1051', 'MUG-01', 'Stoneware mug', 'kitchen', 18.00, 3, false),
    ('1060', 'VAS-07', 'Ceramic vase', 'home', 64.00, 1, true),
    ('1061', 'FRM-04', 'Picture frame', 'home', 22.00, 1, true),
    ('1062', 'CHR-03', 'Lounge chair', 'furniture', 620.00, 1, false),
    ('1063', 'TBL-05', 'Oak side table', 'furniture', 120.00, 5, false),
    ('1080', 'KTL-02', 'Electric kettle', 'kitchen', 42.00, 1, false);

INSERT INTO refunds (refund_id, order_id, status, reason, amount, request_id, created_on) VALUES
    ('R-0001', '1051', 'refunded', 'changed_mind', 36.00, 'req_seed0001', '2026-11-20'),
    ('R-0002', '1063', 'refunded', 'changed_mind', 480.00, 'req_seed0002', '2026-11-25');

INSERT INTO refund_items (refund_id, order_id, sku, quantity, unit_price) VALUES
    ('R-0001', '1051', 'MUG-01', 2, 18.00),
    ('R-0002', '1063', 'TBL-05', 4, 120.00);

SELECT setval('refund_seq', 2);
