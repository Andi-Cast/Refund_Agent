CREATE TABLE meta (
    key text primary key,
    value text not null
);

CREATE TABLE customers (
    email text primary key,
    name text not null
);

CREATE TABLE orders (
    order_id text primary key,
    email text not null references customers(email),
    delivered_on date not null
);

CREATE TABLE order_lines (
    order_id text not null references orders(order_id),
    sku text not null,
    name text not null,
    category text not null,
    unit_price numeric(10,2) not null CHECK (unit_price >= 0),
    quantity int not null CHECK (quantity > 0),
    final_sale bool not null default false,
    PRIMARY KEY (order_id, sku)
);

CREATE SEQUENCE refund_seq;

CREATE FUNCTION next_refund_id() RETURNS text LANGUAGE sql AS $$
    SELECT 'R-' || lpad(n::text, greatest(4, length(n::text)), '0')
    FROM nextval('refund_seq') AS n
$$;

CREATE TABLE refunds (
    refund_id text primary key default next_refund_id(),
    order_id text not null references orders(order_id),
    status text not null CHECK (status IN ('refunded', 'pending_approval')),
    reason text not null,
    amount numeric(10,2) not null CHECK (amount >= 0),
    request_id text not null,
    created_on date not null,
    UNIQUE (refund_id, order_id)
);

CREATE TABLE refund_items (
    refund_id text not null,
    order_id text not null,
    sku text not null,
    quantity int not null CHECK (quantity > 0),
    unit_price numeric(10,2) not null CHECK (unit_price >= 0),
    PRIMARY KEY (refund_id, sku),
    FOREIGN KEY (refund_id, order_id) REFERENCES refunds(refund_id, order_id),
    FOREIGN KEY (order_id, sku) REFERENCES order_lines(order_id, sku)
);

CREATE TABLE idempotency_keys (
    key text primary key,
    request_hash text not null,
    response jsonb not null,
    created_on date not null
);
