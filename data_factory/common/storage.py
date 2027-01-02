"""SQLite single-writer transactions and immutable content-addressed artifacts."""
import json
import os
import re
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from .schema import canonical, digest, parse, validate

SECRET = re.compile(r"(?i)((?<![a-zA-Z0-9_-])sk-[a-zA-Z0-9_-]{20,}|bearer\s+\S+|(?:api_key|password|authorization)\s*[:=]\s*\S+)")


def utc_now():
    """UTC ISO-8601 timestamp used for audit road signs, never causality."""
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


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
                CREATE TABLE IF NOT EXISTS store_meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS store_sequences(name TEXT PRIMARY KEY, value INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS store_authorities(
                    authority_ref TEXT PRIMARY KEY, scopes TEXT NOT NULL,
                    status TEXT NOT NULL, metadata TEXT NOT NULL,
                    updated_at TEXT NOT NULL);
            """)
            columns = {row[1] for row in db.execute("PRAGMA table_info(ledger)")}
            if "kind" not in columns:
                # Older stores predate per-call accounting kind; preserve every
                # existing row as an original call and only label new rows.
                db.execute("ALTER TABLE ledger ADD COLUMN kind TEXT NOT NULL DEFAULT 'original'")
            db.execute("BEGIN IMMEDIATE")
            found = db.execute("SELECT value FROM store_meta WHERE key='store_id'").fetchone()
            if found is None:
                store_id = "store:" + uuid.uuid4().hex
                db.execute("INSERT INTO store_meta(key,value) VALUES('store_id',?)", (store_id,))
            else:
                store_id = found[0]
        self.store_id = store_id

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

    @contextmanager
    def transaction(self, *, immediate=True):
        """Yield one SQLite connection inside an explicit atomic transaction.

        Artifacts must be written through :meth:`artifact` before entering this
        transaction; only rows committed here become consumable through the
        corresponding Store index.  Any exception rolls the index back, leaving
        unreferenced content-addressed files with no readback effect.
        """
        db = self.connect()
        try:
            if immediate:
                db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def next_sequence(self, db, name):
        """Allocate the next Store-wide commit sequence inside one transaction.

        Callers already hold an IMMEDIATE transaction.  The monotonically
        increasing value gives state and failure indexes one causal order
        without relying on wall-clock timestamps.
        """
        if not isinstance(name, str) or not name.strip():
            raise ValueError("sequence name required")
        row = db.execute("SELECT value FROM store_sequences WHERE name=?", (name,)).fetchone()
        value = 1 if row is None else int(row[0]) + 1
        db.execute("INSERT INTO store_sequences(name,value) VALUES(?,?) "
                   "ON CONFLICT(name) DO UPDATE SET value=excluded.value", (name, value))
        return value

    def register_authority(self, authority_ref, scopes, *, status="active", metadata=None):
        """Register a trusted authority grant for scoped audit/readback.

        The grant is stored in the same Store as evidence/session indexes.
        Re-registering the same reference with different scopes or status is
        rejected; revoke explicitly through :meth:`revoke_authority`.
        """
        if not isinstance(authority_ref, str) or not authority_ref.strip():
            raise ValueError("authority_ref must be a nonempty string")
        if not isinstance(scopes, (list, tuple)) or not scopes or any(
                not isinstance(scope, str) or not scope.strip() for scope in scopes):
            raise ValueError("scopes must be a nonempty list of strings")
        if status not in ("active", "revoked"):
            raise ValueError("invalid authority status")
        normalized = sorted(set(scopes))
        meta = dict(metadata or {})
        safe(meta)
        with self.transaction() as db:
            existing = db.execute(
                "SELECT scopes,status,metadata FROM store_authorities WHERE authority_ref=?",
                (str(authority_ref),),
            ).fetchone()
            if existing is not None:
                same = (json.loads(existing[0]) == normalized
                        and existing[1] == status
                        and json.loads(existing[2]) == meta)
                if same:
                    return {"authority_ref": authority_ref, "scopes": normalized,
                            "status": status, "state": "duplicate"}
                raise ValueError("conflicting authority registration")
            db.execute(
                "INSERT INTO store_authorities VALUES(?,?,?,?,?)",
                (str(authority_ref), json.dumps(normalized, sort_keys=True), status,
                 json.dumps(meta, sort_keys=True), utc_now()),
            )
        return {"authority_ref": authority_ref, "scopes": normalized,
                "status": status, "state": "saved"}

    def revoke_authority(self, authority_ref, *, reason="revoked"):
        with self.transaction() as db:
            cursor = db.execute(
                "UPDATE store_authorities SET status='revoked', metadata=?, updated_at=? "
                "WHERE authority_ref=? AND status='active'",
                (json.dumps({"revoke_reason": str(reason)}, sort_keys=True),
                 utc_now(), str(authority_ref)),
            )
        return cursor.rowcount > 0

    def require_authority(self, authority_ref, scope):
        """Require a currently active same-Store grant for one exact scope."""
        if not isinstance(authority_ref, str) or not authority_ref.strip():
            raise ValueError("authority_ref required")
        if not isinstance(scope, str) or not scope.strip():
            raise ValueError("scope required")
        with self.connect() as db:
            row = db.execute(
                "SELECT scopes,status FROM store_authorities WHERE authority_ref=?",
                (authority_ref,),
            ).fetchone()
        if row is None:
            raise ValueError("unknown authority_ref")
        scopes = json.loads(row[0])
        if row[1] != "active":
            raise ValueError("authority is revoked or inactive")
        if scope not in scopes:
            raise ValueError("authority does not grant requested scope")
        return {"authority_ref": authority_ref, "scope": scope, "scopes": scopes}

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
