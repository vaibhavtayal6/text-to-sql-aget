"""Checkpoint 10 - the knowledge base: datasets, the chats about them, and their messages.

    dataset  (demo / upload / URL)       one warehouse file, owned by one visitor
      └── chat                           bound to exactly ONE dataset, forever
            └── messages                 question, answer, SQL, rows, trace (JSON)

Why a separate SQLite file (history.db) and not the warehouse?
    The warehouse is the USER'S data and the agent only ever opens it read-only.
    Chats are APP data that we write. Mixing them would mean a writable handle on
    the user's data, and a user question could then "see" our chat tables.

Isolation (a dataset must never be reachable from a chat that isn't bound to it):
  * a chat stores a dataset_id, set once at creation; nothing can rebind it;
  * the ONLY way to get a warehouse path is warehouse_for(chat), which checks owner,
    binding, and that the file really lies inside that dataset's own folder (or is
    the shared read-only demo), so a tampered or buggy row can't point anywhere else;
  * the SQL sandbox blocks ATTACH, so a query can't open a second file;
  * follow-up context is built from ONE chat's messages (context_for);
  * every read, rename and delete is filtered by owner.

Results are stored as JSON: enough to redraw the answer card and its activity
timeline exactly, without calling the LLM or re-running the query.
"""

from __future__ import annotations

import json
import shutil
import sqlite3
import time
import uuid
from contextlib import closing
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from agent import AgentResult, StepRecord, StopReason
from config import settings
from guard import QueryResult

_SCHEMA = """
CREATE TABLE IF NOT EXISTS datasets (
    id         TEXT PRIMARY KEY,
    owner      TEXT NOT NULL,        -- user id (auth.py): users never see each other's data
    label      TEXT NOT NULL,        -- 'Demo: SaaS + finance', 'ledger.xlsx', 'HF: owner/name'
    kind       TEXT NOT NULL,        -- demo | upload | url
    folder     TEXT NOT NULL,        -- the dataset's own folder (files + warehouse)
    warehouse  TEXT NOT NULL,        -- the read-only SQLite file the agent queries
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS conversations (
    id         TEXT PRIMARY KEY,
    owner      TEXT NOT NULL,
    dataset_id TEXT NOT NULL REFERENCES datasets(id) ON DELETE CASCADE,
    title      TEXT NOT NULL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS messages (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    conv_id    TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    role       TEXT NOT NULL,        -- user | assistant
    content    TEXT NOT NULL,        -- question, or the answer text
    result     TEXT,                 -- assistant only: the AgentResult as JSON
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ds_owner ON datasets(owner, created_at);
CREATE INDEX IF NOT EXISTS idx_conv_owner ON conversations(owner, dataset_id, updated_at);
CREATE INDEX IF NOT EXISTS idx_msg_conv ON messages(conv_id, id);
"""


@dataclass(frozen=True)
class Dataset:
    id: str
    label: str
    kind: str
    folder: Path
    warehouse: Path
    created_at: float
    chats: int = 0


@dataclass(frozen=True)
class Conversation:
    id: str
    title: str
    dataset_id: str
    updated_at: float


class IsolationError(PermissionError):
    """A chat tried to use a dataset that isn't its own."""


# --- AgentResult <-> JSON ----------------------------------------------------

def result_to_json(r: AgentResult) -> str:
    data = asdict(r)
    data["stop_reason"] = r.stop_reason.value
    return json.dumps(data, default=str)


def result_from_json(text: str) -> AgentResult:
    data: dict[str, Any] = json.loads(text)
    data["stop_reason"] = StopReason(data["stop_reason"])
    data["trace"] = [StepRecord(**s) for s in data.get("trace", [])]
    if data.get("result") is not None:
        data["result"] = QueryResult(**data["result"])
    return AgentResult(**data)


# --- store -------------------------------------------------------------------

class History:
    def __init__(self, path: Path = settings.data_dir / "history.db", data_dir: Path = settings.data_dir,
                 shared_datasets: tuple[Path, ...] = (settings.db_path,)):
        self.path, self.data_dir = Path(path), Path(data_dir)
        self.shared = {Path(p).resolve() for p in shared_datasets}  # read-only demo data, same for everyone
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._conn()) as conn:
            self._migrate(conn)
            conn.executescript(_SCHEMA)

    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path)
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    @staticmethod
    def _migrate(conn: sqlite3.Connection) -> None:
        """v1 stored one warehouse per chat. Turn each into a dataset with one chat."""
        cols = [r[1] for r in conn.execute("PRAGMA table_info(conversations)")]
        if "warehouse" not in cols:
            return
        # FKs off + legacy rename: otherwise SQLite rewrites messages' FK to point at the old table.
        conn.execute("PRAGMA foreign_keys = OFF")
        conn.execute("PRAGMA legacy_alter_table = ON")
        conn.executescript(_SCHEMA.split("CREATE TABLE IF NOT EXISTS conversations")[0])  # datasets table
        old = conn.execute("SELECT id, owner, title, dataset, warehouse, created_at, updated_at "
                           "FROM conversations").fetchall()
        conn.execute("DROP INDEX IF EXISTS idx_conv_owner")
        conn.execute("ALTER TABLE conversations RENAME TO conversations_v1")
        conn.executescript(_SCHEMA)
        for cid, owner, title, label, warehouse, created, updated in old:
            kind = ("demo" if label.startswith("Demo") else
                    "url" if label.startswith(("HF:", "Kaggle:", "File:")) else "upload")
            label = label.removeprefix("Upload: ")
            conn.execute("INSERT INTO datasets VALUES (?,?,?,?,?,?,?)",
                         (cid, owner, label, kind, str(Path(warehouse).parent), warehouse, created))
            conn.execute("INSERT INTO conversations VALUES (?,?,?,?,?,?)", (cid, owner, cid, title, created, updated))
        conn.execute("DROP TABLE conversations_v1")
        conn.commit()
        conn.execute("PRAGMA legacy_alter_table = OFF")
        conn.execute("PRAGMA foreign_keys = ON")

    # --- datasets ---------------------------------------------------------------

    def new_dataset_folder(self) -> tuple[str, Path]:
        dataset_id = uuid.uuid4().hex[:12]
        folder = self.data_dir / "datasets" / dataset_id
        folder.mkdir(parents=True, exist_ok=True)
        return dataset_id, folder

    def add_dataset(self, owner: str, label: str, kind: str, warehouse: Path,
                    folder: Path | None = None, dataset_id: str | None = None) -> str:
        dataset_id = dataset_id or uuid.uuid4().hex[:12]
        folder = folder or Path(warehouse).parent
        with closing(self._conn()) as conn, conn:
            conn.execute("INSERT INTO datasets VALUES (?,?,?,?,?,?,?)",
                         (dataset_id, owner, label[:80], kind, str(folder), str(warehouse), time.time()))
        return dataset_id

    def demo_dataset(self, owner: str, label: str, warehouse: Path) -> str:
        """Each visitor gets one Demo entry (pointing at the shared read-only file)."""
        with closing(self._conn()) as conn:
            row = conn.execute("SELECT id FROM datasets WHERE owner = ? AND kind = 'demo'", (owner,)).fetchone()
        return row[0] if row else self.add_dataset(owner, label, "demo", warehouse)

    def datasets(self, owner: str, search: str = "") -> list[Dataset]:
        sql = ("SELECT d.id, d.label, d.kind, d.folder, d.warehouse, d.created_at, COUNT(c.id) "
               "FROM datasets d LEFT JOIN conversations c ON c.dataset_id = d.id WHERE d.owner = ?")
        params: list[Any] = [owner]
        if search.strip():
            like = f"%{search.strip()}%"
            sql += (" AND (d.label LIKE ? OR EXISTS (SELECT 1 FROM conversations c2 WHERE c2.dataset_id = d.id "
                    "AND c2.title LIKE ?))")
            params += [like, like]
        with closing(self._conn()) as conn:
            rows = conn.execute(sql + " GROUP BY d.id ORDER BY d.created_at DESC", params).fetchall()
        return [Dataset(i, lb, k, Path(f), Path(w), c, n) for i, lb, k, f, w, c, n in rows]

    def dataset(self, dataset_id: str, owner: str) -> Dataset | None:
        return next((d for d in self.datasets(owner) if d.id == dataset_id), None)

    def dataset_path(self, ds: Dataset) -> Path:
        """Verified warehouse of a dataset: inside its own folder under data_dir, or the shared demo."""
        path = ds.warehouse.resolve()
        if path in self.shared:
            return path
        folder = ds.folder.resolve()
        if folder.is_relative_to(self.data_dir.resolve()) and path.is_relative_to(folder):
            return path
        raise IsolationError(f"Dataset '{ds.label}' points outside its own folder.")

    def rename_dataset(self, dataset_id: str, owner: str, label: str) -> None:
        """Only the display name changes: files, warehouse and chats stay bound as they were."""
        label = " ".join(label.split())[:80]
        if not label:
            raise ValueError("A dataset name can't be empty.")
        with closing(self._conn()) as conn, conn:
            conn.execute("UPDATE datasets SET label = ? WHERE id = ? AND owner = ?", (label, dataset_id, owner))

    def delete_dataset(self, dataset_id: str, owner: str) -> None:
        ds = self.dataset(dataset_id, owner)
        if ds is None:
            return
        with closing(self._conn()) as conn, conn:  # chats + messages go with it (ON DELETE CASCADE)
            conn.execute("DELETE FROM datasets WHERE id = ? AND owner = ?", (dataset_id, owner))
        if ds.warehouse.resolve() not in self.shared:
            folder = ds.folder.resolve()
            if folder.is_relative_to(self.data_dir.resolve()) and folder != self.data_dir.resolve():
                shutil.rmtree(folder, ignore_errors=True)

    def transfer(self, from_owner: str, to_owner: str) -> int:
        """Log in from guest mode: the guest's datasets and chats move to the account.
        Both may have the shared Demo: then the guest's demo chats join the account's
        Demo entry instead of creating a second one. Returns the number of chats moved."""
        with closing(self._conn()) as conn, conn:
            demos = dict(conn.execute("SELECT owner, id FROM datasets WHERE kind = 'demo' AND owner IN (?, ?)",
                                      (from_owner, to_owner)).fetchall())
            if from_owner in demos and to_owner in demos:
                conn.execute("UPDATE conversations SET dataset_id = ? WHERE dataset_id = ?",
                             (demos[to_owner], demos[from_owner]))
                conn.execute("DELETE FROM datasets WHERE id = ?", (demos[from_owner],))
            conn.execute("UPDATE datasets SET owner = ? WHERE owner = ?", (to_owner, from_owner))
            return conn.execute("UPDATE conversations SET owner = ? WHERE owner = ?", (to_owner, from_owner)).rowcount

    def delete_owner(self, owner: str) -> None:
        """Everything a user owns: datasets (with their files), chats, messages."""
        for ds in self.datasets(owner):
            self.delete_dataset(ds.id, owner)

    # --- chats ------------------------------------------------------------------

    def create(self, owner: str, dataset_id: str, title: str = "New chat") -> str:
        if self.dataset(dataset_id, owner) is None:
            raise IsolationError("You can only start a chat on one of your own datasets.")
        conv_id, now = uuid.uuid4().hex[:12], time.time()
        with closing(self._conn()) as conn, conn:
            conn.execute("INSERT INTO conversations VALUES (?,?,?,?,?,?)", (conv_id, owner, dataset_id, title, now, now))
        return conv_id

    def list(self, owner: str, search: str = "", dataset_id: str | None = None,
             limit: int | None = None, offset: int = 0) -> list[Conversation]:
        """Newest first. `search` matches the title or any question/answer in the chat.
        `limit`/`offset` page the list ("show the last 20, load more")."""
        sql = "SELECT c.id, c.title, c.dataset_id, c.updated_at FROM conversations c WHERE c.owner = ?"
        params: list[Any] = [owner]
        if dataset_id:
            sql += " AND c.dataset_id = ?"
            params.append(dataset_id)
        if search.strip():
            like = f"%{search.strip()}%"
            sql += (" AND (c.title LIKE ? OR EXISTS (SELECT 1 FROM messages m "
                    "WHERE m.conv_id = c.id AND m.content LIKE ?))")
            params += [like, like]
        with closing(self._conn()) as conn:
            if limit is not None:
                sql += " ORDER BY c.updated_at DESC LIMIT ? OFFSET ?"
                params += [limit, offset]
            else:
                sql += " ORDER BY c.updated_at DESC"
            rows = conn.execute(sql, params).fetchall()
        return [Conversation(*row) for row in rows]

    def get(self, conv_id: str, owner: str) -> Conversation | None:
        with closing(self._conn()) as conn:
            row = conn.execute("SELECT id, title, dataset_id, updated_at FROM conversations "
                               "WHERE id = ? AND owner = ?", (conv_id, owner)).fetchone()
        return Conversation(*row) if row else None

    def warehouse_for(self, conv: Conversation, owner: str) -> tuple[Dataset, Path]:
        """The ONLY way the app gets a chat's data: the dataset this chat is bound to, verified."""
        ds = self.dataset(conv.dataset_id, owner)
        if ds is None:
            raise IsolationError("This chat's dataset no longer exists or isn't yours.")
        return ds, self.dataset_path(ds)

    def context_for(self, conv_id: str, turns: int = 3) -> list[tuple[str, str, str | None]]:
        """(question, answer, sql) of the last answered turns of THIS chat, for follow-ups.
        Out-of-scope replies are skipped: they carry no information about the data."""
        pairs, question = [], None
        for m in self.messages(conv_id):
            if m["role"] == "user":
                question = m["content"]
            elif question is not None:
                r = m["result"]
                if r.stop_reason is StopReason.ANSWERED:
                    pairs.append((question, r.answer, r.sql))
                question = None
        return pairs[-turns:]

    def add_question(self, conv_id: str, question: str) -> None:
        now = time.time()
        with closing(self._conn()) as conn, conn:
            conn.execute("INSERT INTO messages (conv_id, role, content, created_at) VALUES (?,?,?,?)",
                         (conv_id, "user", question, now))
            # The first question becomes the title: free, and what users recognise.
            conn.execute("UPDATE conversations SET title = CASE WHEN title = 'New chat' THEN ? ELSE title END, "
                         "updated_at = ? WHERE id = ?", (_title(question), now, conv_id))

    def add_answer(self, conv_id: str, result: AgentResult) -> None:
        with closing(self._conn()) as conn, conn:
            conn.execute("INSERT INTO messages (conv_id, role, content, result, created_at) VALUES (?,?,?,?,?)",
                         (conv_id, "assistant", result.answer, result_to_json(result), time.time()))
            conn.execute("UPDATE conversations SET updated_at = ? WHERE id = ?", (time.time(), conv_id))

    def messages(self, conv_id: str) -> list[dict[str, Any]]:
        with closing(self._conn()) as conn:
            rows = conn.execute("SELECT role, content, result FROM messages WHERE conv_id = ? ORDER BY id",
                                (conv_id,)).fetchall()
        return [{"role": role, "content": content} if role == "user" else
                {"role": role, "result": result_from_json(result)} for role, content, result in rows]

    def rename(self, conv_id: str, owner: str, title: str) -> None:
        with closing(self._conn()) as conn, conn:
            conn.execute("UPDATE conversations SET title = ? WHERE id = ? AND owner = ?",
                         (title.strip()[:80] or "Untitled", conv_id, owner))

    def delete(self, conv_id: str, owner: str) -> None:
        """Deletes the chat only; its dataset stays in the knowledge base."""
        with closing(self._conn()) as conn, conn:
            conn.execute("DELETE FROM conversations WHERE id = ? AND owner = ?", (conv_id, owner))


def _title(question: str, limit: int = 60) -> str:
    q = " ".join(question.split())
    return q if len(q) <= limit else q[: limit - 1].rsplit(" ", 1)[0] + "…"
