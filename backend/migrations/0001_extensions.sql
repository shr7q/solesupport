-- pgvector for policy embeddings; pgcrypto for gen_random_uuid() on older Postgres.
create extension if not exists vector;
create extension if not exists pgcrypto;
