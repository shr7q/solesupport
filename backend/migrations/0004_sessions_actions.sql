-- Sessions, conversation memory, pending actions, support tickets and trace events.

create table sessions (
  id uuid primary key default gen_random_uuid(),
  token_hash text not null unique,              -- sha256 of the opaque bearer token
  demo_customer_id text not null references customers(id),  -- profile picked in the UI
  verified_customer_id text references customers(id),       -- set only by the verify endpoint
  verified_at timestamptz,
  verify_attempts integer not null default 0 check (verify_attempts >= 0),
  active_order_id text references orders(id),
  created_at timestamptz not null default now(),
  last_seen_at timestamptz not null default now(),
  expires_at timestamptz not null,
  check (verified_customer_id is null or verified_customer_id = demo_customer_id)
);

create table messages (
  id bigint generated always as identity primary key,
  session_id uuid not null references sessions(id) on delete cascade,
  turn_id uuid not null,
  role text not null check (role in ('user', 'assistant')),
  content text not null,
  modality text not null check (modality in ('chat', 'voice')),
  status text not null default 'final' check (status in ('final', 'interrupted', 'failed')),
  citations jsonb not null default '[]'::jsonb,
  created_at timestamptz not null default now(),
  unique (turn_id, role)
);
create index messages_session_created on messages (session_id, created_at);

create table pending_actions (
  id text primary key default ('ACT-' || substr(replace(gen_random_uuid()::text, '-', ''), 1, 12)),
  session_id uuid not null references sessions(id) on delete cascade,
  customer_id text not null references customers(id),
  action_type text not null check (action_type in ('return')),
  canonical_payload jsonb not null,
  payload_hash text not null,
  status text not null check (status in (
    'pending', 'committed', 'cancelled', 'expired', 'superseded', 'failed')),
  expires_at timestamptz not null,
  idempotency_key text not null unique,
  result jsonb,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);
-- Only one active (pending) mutation per session.
create unique index pending_actions_one_active on pending_actions (session_id)
  where status = 'pending';

alter table return_requests
  add column pending_action_id text unique references pending_actions(id),
  add column condition_attested boolean not null default false;

create table support_tickets (
  id text primary key default ('TCK-' || substr(replace(gen_random_uuid()::text, '-', ''), 1, 10)),
  session_id uuid not null references sessions(id) on delete cascade,
  customer_id text references customers(id),
  order_id text references orders(id),
  reason text not null,
  safe_summary text not null check (length(safe_summary) <= 500),
  status text not null default 'open' check (status in ('open', 'closed')),
  priority text not null check (priority in ('normal', 'high')),
  idempotency_key text not null unique,
  created_at timestamptz not null default now()
);

create table trace_events (
  id bigint generated always as identity primary key,
  session_id uuid not null references sessions(id) on delete cascade,
  turn_id uuid not null,
  seq integer not null,
  type text not null,
  sanitized_payload jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now(),
  unique (turn_id, seq)
);
create index trace_events_session_turn on trace_events (session_id, turn_id, seq);
