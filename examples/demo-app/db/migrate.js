import sql from './client.js'

await sql`
  create table if not exists notes (
    id         bigint generated always as identity primary key,
    title      text not null,
    body       text not null default '',
    done       boolean not null default false,
    created_at timestamptz not null default now()
  )`
await sql.end()
