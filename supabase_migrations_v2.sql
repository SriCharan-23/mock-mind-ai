-- MockMind-AI — additive migration (v2)
-- Run this in Supabase Dashboard -> SQL Editor -> New query, AFTER your
-- existing supabase_schema.sql has already been run once.
-- Safe to re-run: every statement is idempotent (IF NOT EXISTS / drop-then-create).

create extension if not exists "uuid-ossp";

-- ---------------------------------------------------------------------------
-- 1. login_history
--    app.py's _log_login_event() already inserts into this table on every
--    successful login/signup — it currently fails silently (caught by a
--    try/except) because the table doesn't exist yet. Create it to start
--    actually recording login activity.
-- ---------------------------------------------------------------------------
create table if not exists login_history (
    id uuid primary key default uuid_generate_v4(),
    user_id uuid not null references auth.users(id) on delete cascade,
    ip_address text,
    user_agent text,
    created_at timestamptz not null default now()
);
create index if not exists login_history_user_id_idx on login_history(user_id);

alter table login_history enable row level security;
drop policy if exists "Users can read their own login history" on login_history;
drop policy if exists "Users can insert their own login history" on login_history;
create policy "Users can read their own login history" on login_history
    for select to authenticated using (auth.uid() = user_id);
create policy "Users can insert their own login history" on login_history
    for insert to authenticated with check (auth.uid() = user_id);
-- Note: the backend inserts with the service_role key, which bypasses RLS
-- entirely, so this policy only matters if you ever query this table from
-- the browser directly (not currently the case).

-- ---------------------------------------------------------------------------
-- 2. documents
--    Persistent record of every source a user has fed into MockMind-AI
--    (file upload, pasted link, or pasted text) — separate from the
--    in-memory RAG chunk/embedding store in app.py's DOCUMENT_STORE, which
--    stays process-local and is not meant to be durable. This table is for
--    history/audit ("what did I upload last week") and to support the new
--    Link/Text cards once their /api/ingest/* routes are implemented.
-- ---------------------------------------------------------------------------
create table if not exists documents (
    id uuid primary key default uuid_generate_v4(),
    user_id uuid not null references auth.users(id) on delete cascade,
    source_type text not null check (source_type in ('file', 'link', 'text')),
    -- filename for 'file', the URL for 'link', null (or a short label) for 'text'
    source_reference text,
    char_count int,
    chunk_count int,
    created_at timestamptz not null default now()
);
create index if not exists documents_user_id_idx on documents(user_id);

alter table documents enable row level security;
drop policy if exists "Users can read their own documents" on documents;
drop policy if exists "Users can insert their own documents" on documents;
create policy "Users can read their own documents" on documents
    for select to authenticated using (auth.uid() = user_id);
create policy "Users can insert their own documents" on documents
    for insert to authenticated with check (auth.uid() = user_id);

-- Optional: link tests.document_id back to this table once /api/generate
-- also writes a `documents` row per ingested source.
alter table tests add column if not exists document_id uuid references documents(id) on delete set null;

-- ---------------------------------------------------------------------------
-- 3. chat_messages
--    History for the "Ask AI assistant..." bar once /api/chat is implemented.
-- ---------------------------------------------------------------------------
create table if not exists chat_messages (
    id uuid primary key default uuid_generate_v4(),
    user_id uuid not null references auth.users(id) on delete cascade,
    document_id uuid references documents(id) on delete set null,
    role text not null check (role in ('user', 'assistant')),
    mode text not null default 'default' check (mode in ('default', 'explain', 'summarize', 'quiz_me')),
    message text not null,
    created_at timestamptz not null default now()
);
create index if not exists chat_messages_user_id_idx on chat_messages(user_id);
create index if not exists chat_messages_document_id_idx on chat_messages(document_id);

alter table chat_messages enable row level security;
drop policy if exists "Users can read their own chat messages" on chat_messages;
drop policy if exists "Users can insert their own chat messages" on chat_messages;
create policy "Users can read their own chat messages" on chat_messages
    for select to authenticated using (auth.uid() = user_id);
create policy "Users can insert their own chat messages" on chat_messages
    for insert to authenticated with check (auth.uid() = user_id);
