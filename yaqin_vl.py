"""Yaqin Verification Layer.

An Arabic-first, self-hostable service that attaches provenance to a piece of
content and exposes it as public, real-time data.

Components
----------
* source registry      -- machine-readable record per publisher
* provenance resolution-- earliest publication and the republication chain
* claim linking        -- attach a verification record to a claim
* public endpoint      -- stable JSON provenance for any tracked item
* corrections feed     -- real-time stream of corrections and retractions

The module has no third-party dependencies: SQLite and the standard library
only, so it runs on a single small server.

MIT License -- see LICENSE.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sqlite3
import unicodedata
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any, Iterable
from urllib.parse import parse_qs, urlparse

SCHEMA = """
CREATE TABLE IF NOT EXISTS sources (
    id INTEGER PRIMARY KEY,
    domain TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    owner TEXT,
    editorial_policy TEXT,
    contact TEXT,
    trust TEXT NOT NULL DEFAULT 'unrated',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS items (
    id INTEGER PRIMARY KEY,
    url TEXT NOT NULL UNIQUE,
    source_id INTEGER NOT NULL REFERENCES sources(id),
    title TEXT,
    content_hash TEXT NOT NULL,
    published_at TEXT,
    first_seen_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_items_hash ON items(content_hash);
CREATE TABLE IF NOT EXISTS links (
    child_id INTEGER NOT NULL REFERENCES items(id),
    parent_id INTEGER NOT NULL REFERENCES items(id),
    detected_at TEXT NOT NULL,
    PRIMARY KEY (child_id, parent_id)
);
CREATE TABLE IF NOT EXISTS claims (
    id INTEGER PRIMARY KEY,
    text TEXT NOT NULL,
    normalized TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_claims_norm ON claims(normalized);
CREATE TABLE IF NOT EXISTS claim_links (
    claim_id INTEGER NOT NULL REFERENCES claims(id),
    item_id INTEGER NOT NULL REFERENCES items(id),
    note TEXT,
    created_at TEXT NOT NULL,
    PRIMARY KEY (claim_id, item_id)
);
CREATE TABLE IF NOT EXISTS corrections (
    id INTEGER PRIMARY KEY,
    item_id INTEGER NOT NULL REFERENCES items(id),
    kind TEXT NOT NULL,
    note TEXT,
    created_at TEXT NOT NULL
);
"""

_ARABIC_DIACRITICS = re.compile(r"[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED]")
_TATWEEL = "\u0640"


def utcnow() -> str:
    """Current UTC time as an ISO-8601 string."""
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def normalize_arabic(text: str) -> str:
    """Normalize Arabic text for comparison.

    Removes diacritics and tatweel, unifies alef/ya/ta-marbuta variants and
    collapses whitespace. The result is only used for matching, never stored
    as the canonical text.
    """
    text = unicodedata.normalize("NFKC", text or "")
    text = _ARABIC_DIACRITICS.sub("", text).replace(_TATWEEL, "")
    text = re.sub(r"[أإآٱ]", "ا", text)
    text = re.sub(r"[ىي]", "ي", text)
    text = text.replace("ة", "ه")
    text = re.sub(r"[^\w\s\u0600-\u06FF]", " ", text)
    return re.sub(r"\s+", " ", text).strip().lower()


def content_fingerprint(text: str) -> str:
    """Stable hash of normalized content."""
    return hashlib.sha256(normalize_arabic(text).encode("utf-8")).hexdigest()


class Store:
    """SQLite-backed storage for sources, items, links, claims and corrections."""

    def __init__(self, path: str = ":memory:") -> None:
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    # -- sources ---------------------------------------------------------
    def add_source(
        self,
        domain: str,
        name: str,
        owner: str | None = None,
        editorial_policy: str | None = None,
        contact: str | None = None,
        trust: str = "unrated",
    ) -> int:
        cur = self.conn.execute(
            "INSERT INTO sources (domain, name, owner, editorial_policy, contact, trust, created_at)"
            " VALUES (?,?,?,?,?,?,?)"
            " ON CONFLICT(domain) DO UPDATE SET name=excluded.name,"
            " owner=excluded.owner, editorial_policy=excluded.editorial_policy,"
            " contact=excluded.contact, trust=excluded.trust",
            (domain.lower(), name, owner, editorial_policy, contact, trust, utcnow()),
        )
        self.conn.commit()
        row = self.conn.execute("SELECT id FROM sources WHERE domain=?", (domain.lower(),)).fetchone()
        return int(row["id"]) if row else int(cur.lastrowid)

    def source_for_domain(self, domain: str) -> sqlite3.Row | None:
        return self.conn.execute(
            "SELECT * FROM sources WHERE domain=?", (domain.lower(),)
        ).fetchone()

    def list_sources(self) -> list[dict[str, Any]]:
        return [dict(r) for r in self.conn.execute("SELECT * FROM sources ORDER BY domain")]

    # -- items -----------------------------------------------------------
    def add_item(
        self,
        url: str,
        domain: str,
        title: str | None,
        body: str,
        published_at: str | None = None,
    ) -> int:
        source = self.source_for_domain(domain)
        if source is None:
            raise KeyError(f"unknown source domain: {domain}")
        fingerprint = content_fingerprint(body)
        cur = self.conn.execute(
            "INSERT INTO items (url, source_id, title, content_hash, published_at, first_seen_at)"
            " VALUES (?,?,?,?,?,?)"
            " ON CONFLICT(url) DO UPDATE SET title=excluded.title,"
            " content_hash=excluded.content_hash, published_at=excluded.published_at",
            (url, source["id"], title, fingerprint, published_at, utcnow()),
        )
        self.conn.commit()
        row = self.conn.execute("SELECT id FROM items WHERE url=?", (url,)).fetchone()
        item_id = int(row["id"])
        self._resolve_chain(item_id, fingerprint, published_at)
        return item_id

    def _resolve_chain(self, item_id: int, fingerprint: str, published_at: str | None) -> None:
        """Link an item to earlier items carrying the same content."""
        rows = self.conn.execute(
            "SELECT id, published_at FROM items WHERE content_hash=? AND id<>?",
            (fingerprint, item_id),
        ).fetchall()
        if not rows:
            return
        parent = min(
            rows,
            key=lambda r: (r["published_at"] or "9999", r["id"]),
        )
        self.conn.execute(
            "INSERT OR IGNORE INTO links (child_id, parent_id, detected_at) VALUES (?,?,?)",
            (item_id, int(parent["id"]), utcnow()),
        )
        self.conn.commit()

    def item_by_url(self, url: str) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM items WHERE url=?", (url,)).fetchone()

    def provenance(self, url: str) -> dict[str, Any] | None:
        """Return the provenance record for a tracked URL."""
        item = self.item_by_url(url)
        if item is None:
            return None
        chain: list[dict[str, Any]] = []
        current = item
        seen: set[int] = set()
        while current is not None and int(current["id"]) not in seen:
            seen.add(int(current["id"]))
            source = self.conn.execute(
                "SELECT * FROM sources WHERE id=?", (current["source_id"],)
            ).fetchone()
            chain.append(
                {
                    "url": current["url"],
                    "source": source["name"] if source else None,
                    "domain": source["domain"] if source else None,
                    "trust": source["trust"] if source else None,
                    "title": current["title"],
                    "published_at": current["published_at"],
                    "first_seen_at": current["first_seen_at"],
                }
            )
            parent = self.conn.execute(
                "SELECT i.* FROM links l JOIN items i ON i.id = l.parent_id"
                " WHERE l.child_id=?",
                (current["id"],),
            ).fetchone()
            current = parent
        earliest = chain[-1] if chain else None
        corrections = self.conn.execute(
            "SELECT kind, note, created_at FROM corrections WHERE item_id=? ORDER BY created_at",
            (item["id"],),
        ).fetchall()
        return {
            "url": item["url"],
            "content_hash": item["content_hash"],
            "origin": earliest,
            "chain": chain,
            "corrections": [dict(c) for c in corrections],
            "generated_at": utcnow(),
        }

    # -- claims ----------------------------------------------------------
    def add_claim(self, text: str) -> int:
        normalized = normalize_arabic(text)
        cur = self.conn.execute(
            "INSERT INTO claims (text, normalized, created_at) VALUES (?,?,?)",
            (text, normalized, utcnow()),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def link_claim(self, claim_id: int, item_url: str, note: str | None = None) -> None:
        item = self.item_by_url(item_url)
        if item is None:
            raise KeyError(f"unknown item: {item_url}")
        self.conn.execute(
            "INSERT OR IGNORE INTO claim_links (claim_id, item_id, note, created_at) VALUES (?,?,?,?)",
            (claim_id, item["id"], note, utcnow()),
        )
        self.conn.commit()

    def claim_record(self, claim_id: int) -> dict[str, Any] | None:
        claim = self.conn.execute("SELECT * FROM claims WHERE id=?", (claim_id,)).fetchone()
        if claim is None:
            return None
        rows = self.conn.execute(
            "SELECT i.url, s.name AS source, s.domain, s.trust, cl.note"
            " FROM claim_links cl JOIN items i ON i.id = cl.item_id"
            " JOIN sources s ON s.id = i.source_id WHERE cl.claim_id=?",
            (claim_id,),
        ).fetchall()
        return {
            "claim_id": claim["id"],
            "text": claim["text"],
            "normalized": claim["normalized"],
            "created_at": claim["created_at"],
            "sources": [dict(r) for r in rows],
        }

    # -- corrections -----------------------------------------------------
    def add_correction(self, item_url: str, kind: str, note: str | None = None) -> int:
        if kind not in {"correction", "retraction"}:
            raise ValueError("kind must be 'correction' or 'retraction'")
        item = self.item_by_url(item_url)
        if item is None:
            raise KeyError(f"unknown item: {item_url}")
        cur = self.conn.execute(
            "INSERT INTO corrections (item_id, kind, note, created_at) VALUES (?,?,?,?)",
            (item["id"], kind, note, utcnow()),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def corrections_feed(self, since: str | None = None) -> list[dict[str, Any]]:
        query = (
            "SELECT c.id, c.kind, c.note, c.created_at, i.url, s.name AS source"
            " FROM corrections c JOIN items i ON i.id = c.item_id"
            " JOIN sources s ON s.id = i.source_id"
        )
        params: tuple[Any, ...] = ()
        if since:
            query += " WHERE c.created_at >= ?"
            params = (since,)
        query += " ORDER BY c.created_at DESC"
        return [dict(r) for r in self.conn.execute(query, params)]


def make_handler(store: Store) -> type[BaseHTTPRequestHandler]:
    """Build an HTTP handler bound to a store."""

    class Handler(BaseHTTPRequestHandler):
        server_version = "YaqinVL/0.1"

        def _send(self, payload: Any, status: int = 200) -> None:
            body = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, fmt: str, *args: Any) -> None:  # quieter default
            return

        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            query = parse_qs(parsed.query)
            if parsed.path == "/health":
                return self._send({"status": "ok", "time": utcnow()})
            if parsed.path == "/sources":
                return self._send({"sources": store.list_sources()})
            if parsed.path in {"/provenance", "/public/item"}:
                url = (query.get("url") or [""])[0]
                record = store.provenance(url)
                if record is None:
                    return self._send({"error": "not tracked"}, 404)
                return self._send(record)
            if parsed.path == "/corrections":
                since = (query.get("since") or [None])[0]
                return self._send({"corrections": store.corrections_feed(since)})
            if parsed.path.startswith("/claims/"):
                try:
                    claim_id = int(parsed.path.rsplit("/", 1)[-1])
                except ValueError:
                    return self._send({"error": "bad claim id"}, 400)
                record = store.claim_record(claim_id)
                if record is None:
                    return self._send({"error": "not found"}, 404)
                return self._send(record)
            return self._send({"error": "not found"}, 404)

        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length") or 0)
            try:
                payload = json.loads(self.rfile.read(length) or b"{}")
            except json.JSONDecodeError:
                return self._send({"error": "invalid json"}, 400)
            parsed = urlparse(self.path)
            try:
                if parsed.path == "/sources":
                    source_id = store.add_source(**payload)
                    return self._send({"id": source_id}, 201)
                if parsed.path == "/items":
                    item_id = store.add_item(**payload)
                    return self._send({"id": item_id}, 201)
                if parsed.path == "/claims":
                    claim_id = store.add_claim(payload["text"])
                    return self._send({"claim_id": claim_id}, 201)
                if parsed.path == "/claims/link":
                    store.link_claim(
                        int(payload["claim_id"]), payload["item_url"], payload.get("note")
                    )
                    return self._send({"linked": True}, 201)
                if parsed.path == "/corrections":
                    correction_id = store.add_correction(
                        payload["item_url"], payload["kind"], payload.get("note")
                    )
                    return self._send({"id": correction_id}, 201)
            except (KeyError, TypeError, ValueError) as exc:
                return self._send({"error": str(exc)}, 400)
            return self._send({"error": "not found"}, 404)

    return Handler


def serve(db_path: str, host: str = "127.0.0.1", port: int = 8080) -> None:
    store = Store(db_path)
    httpd = HTTPServer((host, port), make_handler(store))
    print(f"Yaqin Verification Layer listening on http://{host}:{port}")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
        store.close()


def seed(store: Store, path: str) -> int:
    """Load a source registry from a JSON file."""
    with open(path, encoding="utf-8") as handle:
        data = json.load(handle)
    count = 0
    for entry in data.get("sources", []):
        store.add_source(**entry)
        count += 1
    return count


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Yaqin Verification Layer")
    parser.add_argument("--db", default=os.environ.get("YAQIN_VL_DB", "yaqin_vl.sqlite3"))
    sub = parser.add_subparsers(dest="command", required=True)

    serve_cmd = sub.add_parser("serve", help="run the public HTTP API")
    serve_cmd.add_argument("--host", default="127.0.0.1")
    serve_cmd.add_argument("--port", type=int, default=8080)

    seed_cmd = sub.add_parser("seed", help="load a source registry")
    seed_cmd.add_argument("path")

    prov = sub.add_parser("provenance", help="print provenance for a URL")
    prov.add_argument("url")

    args = parser.parse_args(list(argv) if argv is not None else None)
    store = Store(args.db)
    try:
        if args.command == "serve":
            httpd = HTTPServer((args.host, args.port), make_handler(store))
            print(f"listening on http://{args.host}:{args.port}")
            try:
                httpd.serve_forever()
            except KeyboardInterrupt:
                pass
            finally:
                httpd.server_close()
            return 0
        if args.command == "seed":
            print(f"seeded {seed(store, args.path)} sources")
            return 0
        if args.command == "provenance":
            record = store.provenance(args.url)
            if record is None:
                print("not tracked")
                return 1
            print(json.dumps(record, ensure_ascii=False, indent=2))
            return 0
    finally:
        store.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
