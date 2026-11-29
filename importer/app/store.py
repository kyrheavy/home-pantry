"""Remember aliases and pasted batches in SQLite. No Grocy or web code here."""

import json
import sqlite3
import uuid
from contextlib import contextmanager

from app.matching import normalize

SCHEMA = """
CREATE TABLE IF NOT EXISTS aliases (
    name TEXT PRIMARY KEY,
    product_id INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS batches (
    id TEXT PRIMARY KEY,
    claimed INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS rows (
    batch_id TEXT NOT NULL REFERENCES batches (id),
    idx INTEGER NOT NULL,
    data TEXT NOT NULL,
    status TEXT,
    message TEXT,
    PRIMARY KEY (batch_id, idx)
);
CREATE TABLE IF NOT EXISTS row_errors (
    batch_id TEXT NOT NULL REFERENCES batches (id),
    position INTEGER NOT NULL,
    reason TEXT NOT NULL
);
"""


class Store:
    """Safe to share between threads and processes: each operation has its own connection."""

    def __init__(self, path):
        self.path = path
        with self._connect() as db:
            db.executescript(SCHEMA)

    @contextmanager
    def _connect(self):
        """Yield a connection, commit on success, roll back on error, then close."""
        db = sqlite3.connect(self.path, timeout=30)
        try:
            with db:
                yield db
        finally:
            db.close()

    def aliases(self) -> dict[str, int]:
        with self._connect() as db:
            return dict(db.execute("SELECT name, product_id FROM aliases"))

    def remember(self, name: str, product_id: int) -> None:
        with self._connect() as db:
            db.execute(
                "INSERT INTO aliases (name, product_id) VALUES (?, ?) "
                "ON CONFLICT (name) DO UPDATE SET product_id = excluded.product_id",
                (normalize(name), product_id),
            )

    def create_batch(self, rows: list[dict], row_errors: list[dict] = ()) -> str:
        """Save the readable rows, and {"position", "reason"} for each unreadable one."""
        batch_id = uuid.uuid4().hex
        with self._connect() as db:
            db.execute("INSERT INTO batches (id) VALUES (?)", (batch_id,))
            db.executemany(
                "INSERT INTO rows (batch_id, idx, data) VALUES (?, ?, ?)",
                [(batch_id, index, json.dumps(row)) for index, row in enumerate(rows)],
            )
            db.executemany(
                "INSERT INTO row_errors (batch_id, position, reason) VALUES (?, ?, ?)",
                [(batch_id, error["position"], error["reason"]) for error in row_errors],
            )
        return batch_id

    def rows(self, batch_id: str) -> list[dict]:
        """Return the rows as given to create_batch, or [] for an unknown batch."""
        with self._connect() as db:
            found = db.execute(
                "SELECT data FROM rows WHERE batch_id = ? ORDER BY idx", (batch_id,)
            ).fetchall()
        return [json.loads(data) for (data,) in found]

    def row_errors(self, batch_id: str) -> list[dict]:
        """Return the batch's unreadable rows in pasted order."""
        with self._connect() as db:
            found = db.execute(
                "SELECT position, reason FROM row_errors "
                "WHERE batch_id = ? ORDER BY position",
                (batch_id,),
            ).fetchall()
        return [{"position": position, "reason": reason} for position, reason in found]

    def results(self, batch_id: str) -> list[dict]:
        """Return each row's saved outcome in order, or [] for an unknown batch.

        A row without a result has status "pending" and message "".
        """
        with self._connect() as db:
            found = db.execute(
                "SELECT idx, data, status, message FROM rows "
                "WHERE batch_id = ? ORDER BY idx",
                (batch_id,),
            ).fetchall()
        return [
            {
                "index": index,
                "name": json.loads(data).get("name"),
                "status": status or "pending",
                "message": message or "",
            }
            for index, data, status, message in found
        ]

    def claim(self, batch_id: str) -> bool:
        """Return True to exactly one caller per batch; False if taken or unknown."""
        with self._connect() as db:
            claimed = db.execute(
                "UPDATE batches SET claimed = 1 WHERE id = ? AND claimed = 0",
                (batch_id,),
            )
            return claimed.rowcount == 1

    def set_result(self, batch_id: str, index: int, status: str, message: str) -> None:
        with self._connect() as db:
            updated = db.execute(
                "UPDATE rows SET status = ?, message = ? WHERE batch_id = ? AND idx = ?",
                (status, message, batch_id, index),
            )
            if updated.rowcount != 1:
                raise KeyError(f"no row {index} in batch {batch_id}")
