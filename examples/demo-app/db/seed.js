// About 100 MB of notes, so that resetting the database has real work to undo.
import sql from './client.js'

const [{ empty }] = await sql`select not exists (select from notes) as empty`
if (empty) {
  await sql`
    insert into notes (title, body, done, created_at)
    select (array['Call', 'Email', 'Review', 'Fix', 'Plan', 'Ship'])[1 + n % 6] || ' '
             || (array['the invoice', 'the release', 'the roof', 'the report', 'the demo'])[1 + n % 5]
             || ' #' || n,
           (select string_agg(md5(n || '-' || part), '') from generate_series(1, 12) as part),
           n % 3 = 0,
           now() - (220000 - n) * interval '1 minute'
    from generate_series(1, 220000) as n`
}
const [{ count, size }] = await sql`
  select count(*)::int as count, pg_size_pretty(pg_database_size(current_database())) as size from notes`
console.log(`${count} notes, database ${size}`)
await sql.end()
