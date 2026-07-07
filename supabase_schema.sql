-- Run this in the Supabase SQL editor (Project -> SQL Editor -> New query)
-- Requires Supabase Auth (enabled by default on every project).

create extension if not exists "uuid-ossp";

-- Stores every generated mock test, owned by the user who created it
create table if not exists tests (
    id uuid primary key default uuid_generate_v4(),
    user_id uuid not null references auth.users(id) on delete cascade,
    title text not null,
    level text not null check (level in ('beginner', 'intermediate', 'advanced')),
    exam_type text not null check (exam_type in ('mcq', 'short_answer', 'fill_blank')),
    questions jsonb not null,
    created_at timestamptz not null default now()
);

-- Stores each attempt/result against a test, owned by the user who took it
create table if not exists results (
    id uuid primary key default uuid_generate_v4(),
    test_id uuid references tests(id) on delete cascade,
    user_id uuid not null references auth.users(id) on delete cascade,
    score int,              -- null for short_answer (self-graded) tests
    total int not null,
    answers jsonb not null,
    created_at timestamptz not null default now()
);

create index if not exists tests_user_id_idx on tests(user_id);
create index if not exists results_user_id_idx on results(user_id);

-- Row Level Security: every user can only see/insert their own rows.
alter table tests enable row level security;
alter table results enable row level security;

drop policy if exists "Allow public insert on tests" on tests;
drop policy if exists "Allow public read on tests" on tests;
drop policy if exists "Allow public insert on results" on results;
drop policy if exists "Allow public read on results" on results;

create policy "Users can insert their own tests" on tests
    for insert to authenticated with check (auth.uid() = user_id);
create policy "Users can read their own tests" on tests
    for select to authenticated using (auth.uid() = user_id);

create policy "Users can insert their own results" on results
    for insert to authenticated with check (auth.uid() = user_id);
create policy "Users can read their own results" on results
    for select to authenticated using (auth.uid() = user_id);
