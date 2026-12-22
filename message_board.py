"""
message_board.py

A tiny shared "message board" that all agents read from and write to,
backed by SQLite so it's safe for multiple threads/processes to hit at once.

This is the thing that lets a swarm of agents "coordinate their work" --
every agent sees every post (optionally filtered by channel/topic), can
reply to a specific post, and can tell what's already been tried so the
swarm doesn't duplicate effort.
"""

import sqlite3
import threading
import time
from dataclasses import dataclass
from typing import Callable, Optional


SCHEMA = """
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    agent_id TEXT NOT NULL,
    channel TEXT NOT NULL DEFAULT 'main',
    kind TEXT NOT NULL DEFAULT 'note',   -- note | proposal | result | claim | done
    reply_to INTEGER,
    content TEXT NOT NULL
);
"""


@dataclass
class Message:
    id: int
    ts: float
    agent_id: str
    channel: str
    kind: str
    reply_to: Optional[int]
    content: str

    def __str__(self):
        t = time.strftime("%H:%M:%S", time.localtime(self.ts))
        reply = f" (re: #{self.reply_to})" if self.reply_to else ""
        return f"[#{self.id} {t} {self.agent_id}/{self.kind}{reply}] {self.content}"


class MessageBoard:
    """Thread-safe wrapper around a SQLite-backed message board."""

    def __init__(self, path: str = "board.db", on_post: Optional[Callable[["Message"], None]] = None):
        self.path = path
        self._lock = threading.Lock()
        # check_same_thread=False because multiple agent threads share one file;
        # the lock above serializes actual access.
        self._conn = sqlite3.connect(path, check_same_thread=False)
        with self._lock:
            self._conn.execute(SCHEMA)
            self._conn.commit()
        # Optional live-streaming hook: called with each new Message right after
        # it's posted (e.g. to relay it into a Slack thread as it happens, so
        # people can watch the agents' reasoning unfold in real time instead of
        # only seeing a final summary).
        self.on_post = on_post

    def post(
        self,
        agent_id: str,
        content: str,
        channel: str = "main",
        kind: str = "note",
        reply_to: Optional[int] = None,
    ) -> int:
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO messages (ts, agent_id, channel, kind, reply_to, content) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (time.time(), agent_id, channel, kind, reply_to, content),
            )
            self._conn.commit()
            new_id = cur.lastrowid

        # Fire the callback outside the lock so a slow callback (e.g. a Slack
        # API call) never blocks other agents from reading/writing the board.
        if self.on_post:
            try:
                self.on_post(Message(new_id, time.time(), agent_id, channel, kind, reply_to, content))
            except Exception:
                pass  # streaming is best-effort; never let it break the swarm

        return new_id

    def since(self, last_id: int, channel: Optional[str] = None, limit: int = 200):
        """All messages with id > last_id, oldest first."""
        with self._lock:
            if channel:
                rows = self._conn.execute(
                    "SELECT * FROM messages WHERE id > ? AND channel = ? "
                    "ORDER BY id ASC LIMIT ?",
                    (last_id, channel, limit),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM messages WHERE id > ? ORDER BY id ASC LIMIT ?",
                    (last_id, limit),
                ).fetchall()
        return [Message(*r) for r in rows]

    def all(self, channel: Optional[str] = None):
        return self.since(0, channel=channel, limit=10_000)

    def latest_id(self) -> int:
        with self._lock:
            row = self._conn.execute("SELECT MAX(id) FROM messages").fetchone()
        return row[0] or 0

    def dump_text(self, channel: Optional[str] = None) -> str:
        return "\n".join(str(m) for m in self.all(channel=channel))
