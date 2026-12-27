import http from 'node:http'
import sql from './db/client.js'
import { valkey } from './valkey.js'

const escape = text => String(text).replace(/[&<>"']/g, c => `&#${c.charCodeAt(0)};`)

async function page() {
  const [notes, [totals], views] = await Promise.all([
    sql`select id, title, done, created_at from notes order by id desc limit 12`,
    sql`select count(*)::int as count, pg_size_pretty(pg_database_size(current_database())) as size from notes`,
    valkey('INCR', 'views'),
  ])
  const rows = notes.map(n => `
      <li class="${n.done ? 'done' : ''}">
        <form method="post" action="/notes/${n.id}/toggle"><button aria-label="Toggle"></button></form>
        <span>${escape(n.title)}</span>
        <time>${n.created_at.toISOString().slice(0, 10)}</time>
      </li>`).join('')
  return `<!doctype html>
<html lang="en">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Notes</title>
<style>
  body { max-width: 34rem; margin: 4rem auto; padding: 0 1.25rem; font: 16px/1.5 system-ui, sans-serif; color: #111; background: #fff; }
  h1 { font-size: 2.5rem; margin: 0 0 1.5rem; letter-spacing: -0.03em; }
  h1::after { content: "."; color: #e5482d; }
  form.add { display: flex; gap: .5rem; margin-bottom: 2rem; }
  input { flex: 1; min-width: 0; padding: .6rem .75rem; font: inherit; border: 2px solid #111; }
  input:focus { outline: 2px solid #e5482d; outline-offset: 2px; }
  .add button { padding: 0 1.25rem; font: inherit; font-weight: 600; color: #fff; background: #111; border: 0; cursor: pointer; }
  .add button:hover { background: #e5482d; }
  ul { list-style: none; padding: 0; margin: 0; border-top: 2px solid #111; }
  li { display: flex; align-items: center; gap: .75rem; padding: .7rem 0; border-bottom: 1px solid #ddd; }
  li span { flex: 1; }
  li button { width: 1.1rem; height: 1.1rem; padding: 0; border: 2px solid #111; background: #fff; cursor: pointer; }
  .done button { background: #e5482d; border-color: #e5482d; }
  .done span { color: #777; text-decoration: line-through; }
  time, footer { font-size: .8rem; color: #777; font-variant-numeric: tabular-nums; }
  footer { margin-top: 1.5rem; }
</style>
<h1>Notes</h1>
<form class="add" method="post" action="/notes">
  <input name="title" placeholder="What needs doing?" required maxlength="200">
  <button>Add</button>
</form>
<ul>${rows}
</ul>
<footer>${totals.count.toLocaleString('en')} notes · ${totals.size} · page views: ${Number(views).toLocaleString('en')}</footer>
</html>`
}

async function body(request) {
  let text = ''
  for await (const part of request) {
    text += part
    if (text.length > 4096) throw new Error('That note is too long')
  }
  return new URLSearchParams(text)
}

async function handle(request, response) {
  const send = (status, type, text) => {
    response.writeHead(status, { 'content-type': `${type}; charset=utf-8` })
    response.end(text)
  }
  const route = `${request.method} ${request.url}`
  const toggle = /^POST \/notes\/(\d{1,18})\/toggle$/.exec(route)

  if (route === 'GET /health') {
    await Promise.all([sql`select id from notes limit 1`, valkey('PING')])
    send(200, 'text/plain', 'ok\n')
  } else if (route === 'GET /') {
    send(200, 'text/html', await page())
  } else if (route === 'POST /notes' || toggle) {
    if (toggle) {
      await sql`update notes set done = not done where id = ${toggle[1]}`
    } else {
      const title = (await body(request)).get('title')?.trim()
      if (title) await sql`insert into notes (title) values (${title})`
    }
    response.writeHead(303, { location: '/' }).end()
  } else {
    send(404, 'text/plain', 'Not found\n')
  }
}

http.createServer((request, response) => {
  handle(request, response).catch(error => {
    console.error(`${request.method} ${request.url}: ${error.message}`)
    response.writeHead(500, { 'content-type': 'text/plain; charset=utf-8' }).end(`${error.message}\n`)
  })
}).listen(Number(process.env.PORT), '127.0.0.1', () => console.log(`listening on port ${process.env.PORT}`))
