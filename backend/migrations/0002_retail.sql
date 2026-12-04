-- Synthetic retail data for SoleStreet. Text IDs for fixtures (CUS-001, ORD-001 ...),
-- public order numbers (SS-10482) kept separate. Money is integer cents; timestamps are UTC.

create table customers (
  id text primary key,
  demo_key text not null unique,
  display_name text not null,
  email text not null unique check (email like '%@example.invalid'),
  verification_secret_hash text not null,
  created_at timestamptz not null default now()
);

create table memberships (
  id text primary key,
  customer_id text not null unique references customers(id),
  tier text not null check (tier in ('standard', 'gold', 'elite')),
  subscription_status text not null
    check (subscription_status in ('active', 'past_due', 'cancelled')),
  starts_at timestamptz not null,
  updated_at timestamptz not null default now()
);

create table contracts (
  id text primary key,
  membership_id text not null references memberships(id),
  type text not null default 'membership_agreement' check (type = 'membership_agreement'),
  status text not null check (status in ('active', 'expired', 'suspended', 'cancelled')),
  starts_at timestamptz not null,
  ends_at timestamptz,
  terms_version text not null,
  check (ends_at is null or ends_at > starts_at)
);
create index contracts_membership_status on contracts (membership_id, status);

create table products (
  id text primary key,
  name text not null,
  description text not null,
  color text not null,
  base_price_cents integer not null check (base_price_cents >= 0),
  image_url text,
  active boolean not null default true
);

create table inventory (
  sku text primary key,
  product_id text not null references products(id),
  size numeric(4, 1) not null check (size > 0),
  available_qty integer not null check (available_qty >= 0),
  reserved_qty integer not null default 0 check (reserved_qty >= 0),
  unique (product_id, size)
);

create table orders (
  id text primary key,
  order_number text not null unique,
  customer_id text not null references customers(id),
  ordered_at timestamptz not null,
  delivered_at timestamptz,
  status text not null check (status in (
    'processing', 'shipped', 'in_transit', 'out_for_delivery',
    'delivered', 'delayed', 'lost', 'cancelled')),
  currency text not null default 'USD',
  outbound_shipping_cents integer not null default 0 check (outbound_shipping_cents >= 0)
);
create index orders_customer_ordered on orders (customer_id, ordered_at desc);

create table order_items (
  id text primary key,
  order_id text not null references orders(id),
  sku text not null references inventory(sku),
  quantity integer not null check (quantity > 0),
  paid_unit_cents integer not null check (paid_unit_cents >= 0),
  unit_tax_cents integer not null default 0 check (unit_tax_cents >= 0),
  final_sale boolean not null default false,
  customized boolean not null default false,
  returned_qty integer not null default 0 check (returned_qty >= 0),
  check (returned_qty <= quantity)
);
create index order_items_order on order_items (order_id);

create table shipments (
  id text primary key,
  order_id text not null unique references orders(id),
  carrier_name text not null,
  tracking_code text not null,
  status text not null check (status in (
    'processing', 'shipped', 'in_transit', 'out_for_delivery',
    'delivered', 'delayed', 'lost', 'cancelled')),
  eta_start date,
  eta_end date,
  updated_at timestamptz not null,
  events jsonb not null default '[]'::jsonb,
  check (eta_end is null or eta_start is null or eta_end >= eta_start)
);

create table return_requests (
  id text primary key default ('RTN-' || substr(replace(gen_random_uuid()::text, '-', ''), 1, 12)),
  order_item_id text not null references order_items(id),
  customer_id text not null references customers(id),
  quantity integer not null check (quantity > 0),
  status text not null
    check (status in ('awaiting_item', 'pending_inspection', 'completed', 'cancelled')),
  expected_refund_cents integer not null check (expected_refund_cents >= 0),
  fee_cents integer not null check (fee_cents >= 0),
  policy_version text not null,
  idempotency_key text not null unique,
  created_at timestamptz not null default now()
);
-- At most one open return per order item (MVP: one unit per action).
create unique index return_requests_one_open_per_item on return_requests (order_item_id)
  where status in ('awaiting_item', 'pending_inspection');

create table refunds (
  id text primary key default ('RFD-' || substr(replace(gen_random_uuid()::text, '-', ''), 1, 12)),
  return_id text not null unique references return_requests(id),
  amount_cents integer not null check (amount_cents >= 0),
  status text not null default 'pending_inspection' check (status in ('pending_inspection')),
  created_at timestamptz not null default now()
);

-- Exchange workflow is a stretch goal; the table exists so conflict checks can include it.
create table exchanges (
  id text primary key default ('EXC-' || substr(replace(gen_random_uuid()::text, '-', ''), 1, 12)),
  order_item_id text not null references order_items(id),
  target_sku text not null references inventory(sku),
  customer_id text not null references customers(id),
  quantity integer not null check (quantity > 0),
  status text not null check (status in ('reserved', 'awaiting_item', 'completed', 'cancelled')),
  idempotency_key text not null unique,
  created_at timestamptz not null default now()
);
create unique index exchanges_one_open_per_item on exchanges (order_item_id)
  where status in ('reserved', 'awaiting_item');
