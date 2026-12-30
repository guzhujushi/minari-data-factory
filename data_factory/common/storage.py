"""SQLite single-writer transactions and immutable content-addressed artifacts."""
import os
import re
import sqlite3
from pathlib import Path

from .schema import canonical, digest, parse, validate

SECRET = re.compile(r"(?i)((?<![a-zA-Z0-9_-])sk-[a-zA-Z0-9_-]{20,}|bearer\s+\S+|(?:api_key|password|authorization)\s*[:=]\s*\S+)")


def safe(value):
    def inspect(item):
        if isinstance(item, dict):
            for key, child in item.items():
                if key.lower() in {"api_key", "password", "authorization", "access_token", "private_key"} and child:
                    raise ValueError("sensitive field rejected before persistence")
                inspect(child)
        elif isinstance(item, list):
            for child in item:
                inspect(child)
    inspect(value)
    # Preserve the match boundaries used by the sensitive payload check.
    serialized = canonical(value, escape_surrogates=False)
    if SECRET.search(serialized):
        raise ValueError("sensitive payload quarantined before persistence")
    return value


class Store:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS records(channel TEXT, id TEXT, hash TEXT,
                    payload TEXT, PRIMARY KEY(channel,id));
                CREATE TABLE IF NOT EXISTS heads(name TEXT PRIMARY KEY, revision TEXT);
                CREATE TABLE IF NOT EXISTS ledger(id INTEGER PRIMARY KEY, endpoint TEXT, cost REAL, kind TEXT NOT NULL DEFAULT 'original');
                CREATE TABLE IF NOT EXISTS cache(key TEXT PRIMARY KEY, payload TEXT);
            """)
            columns = {row[1] for row in db.execute("PRAGMA table_info(ledger)")}
            if "kind" not in columns:
                # Older stores predate per-call accounting kind; preserve every
                # existing row as an original call and only label new rows.
                db.execute("ALTER TABLE ledger ADD COLUMN kind TEXT NOT NULL DEFAULT 'original'")

    def connect(self):
        db = sqlite3.connect(self.root / "index.sqlite", timeout=10)
        db.execute("PRAGMA busy_timeout=10000")
        return db

    def artifact(self, value):
        safe(value)
        ref = digest(value)
        directory = self.root / "artifacts"
        directory.mkdir(exist_ok=True)
        path = directory / (ref + ".json")
        content = canonical(value)
        # Exclusive creation + complete bytes under a SQLite writer lock.
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if path.exists():
                if path.read_text() != content:
                    raise ValueError("corrupt artifact")
            else:
                temp = directory / (ref + f".{os.getpid()}.tmp")
                try:
                    with temp.open("w") as handle:
                        handle.write(content)
                        handle.flush()
                        os.fsync(handle.fileno())
                    os.replace(temp, path)
                finally:
                    temp.unlink(missing_ok=True)
        return ref

    def read(self, ref):
        if not re.fullmatch("[a-f0-9]{64}", ref):
            raise ValueError("invalid artifact ID")
        result = parse((self.root / "artifacts" / (ref + ".json")).read_text())
        if digest(result) != ref:
            raise ValueError("artifact hash mismatch")
        return result

    def append(self, channel, record_id, value):
        if channel not in {"raw", "projects", "review", "primitives", "primitive_promotions",
                           "reverse", "events", "tasks", "quarantine", "d2_runs", "m3_runs",
                           "workspace_runs", "workspace_events"}:
            raise ValueError("unknown fixed channel")
        safe(value)
        payload = canonical(value)
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            previous = db.execute("SELECT hash FROM records WHERE channel=? AND id=?", (channel, record_id)).fetchone()
            if previous:
                if previous[0] != digest(value):
                    raise ValueError(f"conflicting immutable record ID: channel={channel}, id={record_id}, "
                                     f"stored={previous[0]}, incoming={digest(value)}")
                return "duplicate"
            db.execute("INSERT INTO records VALUES(?,?,?,?)", (channel, record_id, digest(value), payload))
        return "saved"

    def records(self, channel):
        with self.connect() as db:
            return [parse(row[0]) for row in db.execute(
                "SELECT payload FROM records WHERE channel=? ORDER BY id", (channel,))]

    def get(self, channel, record_id):
        with self.connect() as db:
            found = db.execute("SELECT payload, hash FROM records WHERE channel=? AND id=?",
                               (channel, record_id)).fetchone()
        if found is None:
            return None
        payload = parse(found[0])
        if digest(payload) != found[1]:
            raise ValueError("stored record hash mismatch")
        return payload

    def publish_projects(self):
        destination = self.root / "review"
        destination.mkdir(exist_ok=True)
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            rows = db.execute("SELECT payload FROM records WHERE channel='projects' ORDER BY id").fetchall()
            temp = destination / "projects.jsonl.tmp"
            temp.write_text("".join(row[0] + "\n" for row in rows))
            os.replace(temp, destination / "projects.jsonl")

    def save_project_candidate(self, arguments):
        validate("tools/save_project_candidate", arguments)
        row = arguments["record"]
        safe(row)
        from ..discover_projects import exclusion
        if exclusion(row["repo"]["url"]) or exclusion(row["repo"].get("fork") or "") or any(
                risk.startswith("screening: excluded") for risk in row["quality"]["risks"]):
            return {"record_id": row["record_id"], "status": "excluded"}
        identity = digest(row["repo"]["url"].rstrip("/").lower())
        status = self.append("projects", identity, row)
        self.publish_projects()
        return {"record_id": row["record_id"], "status": status}

    def review(self, record_id, decision, *, reviewer):
        if not reviewer or decision not in ("approved", "rejected", "pending"):
            raise ValueError("trusted reviewer and valid decision required")
        event = {"record_id": record_id, "decision": decision, "reviewer": reviewer}
        return self.append("review", digest(event), event)

    def commit(self, name, expected, bundle):
        ref = self.artifact(bundle)
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT revision FROM heads WHERE name=?", (name,)).fetchone()
            current = row[0] if row else None
            if current != expected:
                raise ValueError("stale revision")
            db.execute("INSERT OR REPLACE INTO heads VALUES(?,?)", (name, ref))
        return ref
