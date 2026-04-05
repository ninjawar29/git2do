-- Run this in your Supabase SQL Editor (Dashboard → SQL Editor → New Query)

-- 1. Create the todos table
create table public.todos (
  id          uuid        default gen_random_uuid() primary key,
  user_id     uuid        references auth.users(id) on delete cascade not null,
  title       text        not null,
  completed   boolean     default false not null,
  date        date        default current_date not null,
  created_at  timestamptz default now() not null
);

-- 2. Enable Row Level Security
alter table public.todos enable row level security;

-- 3. Policy: users can only read/write their own todos
create policy "Users manage their own todos"
  on public.todos
  for all
  using  (auth.uid() = user_id)
  with check (auth.uid() = user_id);
