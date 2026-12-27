# Notes

A small to-do app that shows Pulo at work: one Node server, Postgres for the notes, Valkey for a page-view counter, and about 100 MB of seed data. It needs Node 20 or later.

Pulo works on a Git repository of its own, so copy this folder out first:

```sh
cp -R examples/demo-app ~/notes && cd ~/notes
git init && git add . && git commit -m "Start"
pulo trust
pulo new agent-1
```

Then break the database and bring it back:

```sh
url=$(pulo env agent-1 | sed -n 's/^DATABASE_URL=//p')
psql "$url" -c 'drop table notes'      # the page now fails
pulo reset agent-1
```

`pulo.yaml` says what runs. `db/migrate.js` makes the table and `db/seed.js` fills it.
