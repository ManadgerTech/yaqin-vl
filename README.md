# Yaqin Verification Layer

An Arabic-first, self-hostable service that attaches **provenance** to a piece of
content and exposes it as public, real-time data.

The layer answers three questions about Arabic content circulating online:

1. **Where did this come from?** — the earliest known publication and the
   republication chain that followed it.
2. **Who is behind this source?** — a machine-readable registry of publishers,
   their ownership, editorial policy and correction history.
3. **Has it been corrected?** — a public, real-time feed of corrections and
   retractions, linked to the affected content.

It is designed for small newsrooms, school media clubs and fact-checkers that
cannot afford a per-seat verification platform, and to run on a single small
server with no third-party dependency.

## What it does

- **Source registry** — `POST /sources` stores a publisher record: domain, name,
  owner, editorial policy, contact and a public trust classification.
- **Provenance resolution** — `POST /items` registers a published item; the
  service fingerprints the normalized Arabic text and links the item to the
  earliest item carrying the same content.
- **Provenance lookup** — `GET /provenance?url=...` returns the chain from the
  item back to its origin, with each source's published trust classification.
- **Claim linking** — `POST /claims` registers a claim; `POST /claims/link`
  attaches it to one or more items; `GET /claims/{id}` reads the record back.
- **Corrections feed** — `POST /corrections` records a correction or retraction;
  `GET /corrections?since=...` returns the public feed.
- **Public endpoint** — `GET /public/item?url=...` is the stable, CORS-open
  provenance endpoint intended for websites, browser extensions and bots.

## What it does not do

- It does **not** decide whether a claim is true. It reports where content came
  from and what has been corrected. The judgement stays with the reader.
- It does **not** store personal data. Records describe publications and
  sources, never readers, journalists or commenters.
- It does **not** scrape or crawl. Items are registered by the operator or by a
  publisher through the API.
- It does **not** ship with a corpus, a dataset or any third-party content. The
  registry you load is yours.
- It is **not** a fact-checking database and makes no claim to completeness: a
  source that is not registered is not tracked.

## Install and run

```bash
git clone https://github.com/ManadgerTech/yaqin-vl.git
cd yaqin-vl
python3 -m venv .venv && . .venv/bin/activate
pip install -e .
yaqin-vl --db yaqin.sqlite3 seed sources.json
yaqin-vl --db yaqin.sqlite3 serve --host 0.0.0.0 --port 8080
```

No third-party packages are required at runtime; the `pip install` step only
installs the console entry point.

## Quick start

```bash
curl -s localhost:8080/health
curl -s -X POST localhost:8080/sources -H 'content-type: application/json' \
  -d '{"domain":"example.org","name":"Example outlet","trust":"unrated"}'
curl -s -X POST localhost:8080/items -H 'content-type: application/json' \
  -d '{"url":"https://example.org/a","domain":"example.org","title":"خبر","body":"نص الخبر"}'
curl -s 'localhost:8080/provenance?url=https://example.org/a'
```

## Arabic normalization

Matching is done on a normalized form of the text: diacritics and tatweel are
removed, alef variants (`أ إ آ ٱ`) are unified to `ا`, `ى` to `ي`, and `ة` to
`ه`. The canonical text is never rewritten; normalization exists only for
matching. Precision and recall of this approach are measured, not assumed — the
evaluation set and results are published as they are produced.

## Seed file

`sources.json` is a plain list of publisher records:

```json
{"sources": [{"domain": "example-news.ma", "name": "Example News",
              "owner": "Example News SARL",
              "editorial_policy": "https://example-news.ma/about",
              "contact": "contact@example-news.ma", "trust": "unrated"}]}
```

## Status

Early. The API is usable and tested; the storage layer is SQLite and not yet
designed for multi-node deployment. See `CONTRIBUTING.md` before sending a pull
request.

## Licence

MIT — see `LICENSE`.
