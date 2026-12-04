-- Policy knowledge base: one row per document (current version), section-aware chunks with
-- dense (pgvector) and lexical (FTS) representations.

create table policy_documents (
  id text primary key,                 -- stable document id, e.g. RET-002
  title text not null,
  path text not null,
  category text not null,
  audience text not null check (audience in ('public', 'verified_member')),
  allowed_tiers text[] not null
    check (cardinality(allowed_tiers) > 0
           and allowed_tiers <@ array['standard', 'gold', 'elite']::text[]),
  version text not null,
  effective_from date not null,
  effective_to date,
  checksum text not null,
  active boolean not null default true,
  updated_at timestamptz not null default now(),
  check (effective_to is null or effective_to > effective_from)
);

create table policy_chunks (
  id text primary key,                 -- {doc_id}@{version}#{section_anchor}-{chunk_index}
  document_id text not null references policy_documents(id) on delete cascade,
  section_path text[] not null,
  section_anchor text not null,
  chunk_index integer not null check (chunk_index >= 0),
  content text not null,               -- clean citation text
  search_text text not null,           -- title + section path + content
  token_estimate integer not null check (token_estimate > 0),
  metadata jsonb not null default '{}'::jsonb,
  embedding_model text not null,
  embedding vector(1536) not null,
  search_vector tsvector generated always as (to_tsvector('english', search_text)) stored,
  unique (document_id, section_anchor, chunk_index)
);
create index policy_chunks_fts on policy_chunks using gin (search_vector);
create index policy_chunks_document on policy_chunks (document_id);
-- Corpus is ~100 chunks: exact cosine search is used; no ANN index claimed.

create table policy_index_manifest (
  id boolean primary key default true check (id),
  embedding_model text not null,
  embedding_dimensions integer not null,
  corpus_checksum text not null,
  document_count integer not null,
  chunk_count integer not null,
  ingested_at timestamptz not null default now()
);
