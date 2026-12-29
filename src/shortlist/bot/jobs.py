"""The bot's saved jobs, reminders and Telegram offset, in one SQLite file.

A job goes new -> queued -> running -> unsent -> done, or to failed. "new" means that its status
message is not sent yet, "unsent" that its answer is saved but not delivered. Each method opens its own connection, so any thread or process can call it."""
from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path

DEFAULT_PATH = "state/jobs.sqlite"
MAX_ATTEMPTS = 2

_SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
  id INTEGER PRIMARY KEY, update_id INTEGER UNIQUE, name TEXT NOT NULL, tickers TEXT NOT NULL,
  status_id INTEGER, answer TEXT, state TEXT NOT NULL DEFAULT 'new', attempts INTEGER NOT NULL DEFAULT 0,
  created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS reminders (ticker TEXT PRIMARY KEY, day TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS chat_reminders (ticker TEXT, chat TEXT, day TEXT NOT NULL, PRIMARY KEY (ticker, chat));
INSERT OR IGNORE INTO chat_reminders SELECT ticker, '', day FROM reminders;
DELETE FROM reminders;
CREATE TABLE IF NOT EXISTS facts (name TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS cursor (one INTEGER PRIMARY KEY CHECK (one = 1), next INTEGER NOT NULL);
"""
# Added after the first release: an older file gets them at the start.
_NEW_COLUMNS = {"held": "INTEGER NOT NULL DEFAULT 0", "chat": "TEXT NOT NULL DEFAULT ''",
                "user": "TEXT NOT NULL DEFAULT ''", "day": "TEXT NOT NULL DEFAULT ''"}
_PAUSED = "EXISTS (SELECT 1 FROM facts WHERE name = 'paused' AND value > datetime('now'))"
_FROZEN = "EXISTS (SELECT 1 FROM facts WHERE name = 'frozen' AND value > datetime('now'))"
_ACTIVE = "state IN ('new', 'queued', 'running')"


@dataclass(frozen=True)
class Job:
    id: int
    name: str
    tickers: tuple[str, ...]
    status_id: int | None
    state: str
    attempts: int
    held: bool = False          # it waited in a pause, so its answer is a new message
    chat: str = ""              # where it was asked; "" is the chat of the owner
    user: str = ""              # the Telegram user id of the person who asked


def _order(job: Job) -> tuple:
    return job.state != "running", {"screen": 0, "deep": 1}.get(job.name, 2), job.id


class JobStore:
    def __init__(self, path: "str | Path", timeout: float = 10) -> None:
        self.path, self._timeout = Path(path), timeout
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.was_damaged = False
        try:
            self._create()
        except sqlite3.OperationalError:
            raise                       # locked or not writable: the file itself can be good
        except sqlite3.DatabaseError:
            self.was_damaged = True
            self.path.rename(f"{self.path}.damaged")
            self._create()

    def _create(self) -> None:
        with closing(sqlite3.connect(self.path, timeout=self._timeout)) as db:
            db.executescript(_SCHEMA)
            have = {row[1] for row in db.execute("PRAGMA table_info(jobs)")}
            for name, kind in _NEW_COLUMNS.items():
                if name not in have:
                    db.execute(f"ALTER TABLE jobs ADD COLUMN {name} {kind}")
            db.commit()
            if db.execute("PRAGMA quick_check").fetchone() != ("ok",):
                raise sqlite3.DatabaseError("quick_check failed")

    @contextmanager
    def _db(self) -> Iterator[sqlite3.Connection]:
        """One transaction. The write lock comes first, so two processes cannot take one job."""
        with closing(sqlite3.connect(self.path, timeout=self._timeout, isolation_level=None)) as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                yield db
            except BaseException:
                db.execute("ROLLBACK")
                raise
            db.execute("COMMIT")

    @staticmethod
    def _jobs(db: sqlite3.Connection, where: str, args: tuple = ()) -> list[Job]:
        rows = db.execute("SELECT id, name, tickers, status_id, state, attempts, held, chat, user FROM jobs "
                          f"WHERE {where} ORDER BY id", args)
        return [Job(i, n, tuple(json.loads(t)), s, st, a, bool(h), c, u)
                for i, n, t, s, st, a, h, c, u in rows]

    @staticmethod
    def _advance(db: sqlite3.Connection, update_id: int) -> None:
        db.execute("INSERT INTO cursor VALUES (1, ?) ON CONFLICT (one) DO UPDATE "
                   "SET next = excluded.next", (update_id + 1,))

    # --- Telegram updates ---
    def accept(self, update_id: int, name: str, tickers: tuple[str, ...], chat: str = "",
               user: str = "") -> int | None:
        """Save a job together with the offset. None when this update was seen before."""
        with self._db() as db:
            self._advance(db, update_id)
            cur = db.execute("INSERT OR IGNORE INTO jobs (update_id, name, tickers, chat, user, day, held) "
                             f"VALUES (?, ?, ?, ?, ?, date('now'), ? AND {_PAUSED})",
                             (update_id, name, json.dumps(tickers), chat, user, name == "deep"))
            return cur.lastrowid if cur.rowcount else None

    def add(self, name: str, *, queued: bool = False) -> int | None:
        """Save a job of the owner that has no tickers and no Telegram update behind it. None when one
        of this kind already waits or runs. `queued`: it needs no status message."""
        with self._db() as db:
            if self._jobs(db, f"name = ? AND {_ACTIVE}", (name,)):
                return None
            return db.execute("INSERT INTO jobs (name, tickers, state) VALUES (?, '[]', ?)",
                              (name, "queued" if queued else "new")).lastrowid

    def skip(self, update_id: int) -> None:
        with self._db() as db:
            self._advance(db, update_id)

    def offset(self) -> int | None:
        """The next update to ask for; None on the first start."""
        with self._db() as db:
            row = db.execute("SELECT next FROM cursor").fetchone()
        return row[0] if row else None

    # --- jobs ---
    def get(self, job_id: int) -> Job | None:
        with self._db() as db:
            return next(iter(self._jobs(db, "id = ?", (job_id,))), None)

    def ready(self, job_id: int, status_id: int | None) -> None:
        with self._db() as db:
            db.execute("UPDATE jobs SET state = 'queued', status_id = ? WHERE id = ? AND state = 'new'",
                       (status_id, job_id))

    def set_status(self, job_id: int, status_id: int | None) -> None:
        with self._db() as db:
            db.execute("UPDATE jobs SET status_id = ? WHERE id = ?", (status_id, job_id))

    def take(self) -> Job | None:
        """The next queued job, now running. A quick score goes before research, and research
        does not run in a pause. None during an update."""
        with self._db() as db:
            if db.execute(f"SELECT {_FROZEN}").fetchone()[0]:
                return None
            job = min(self._jobs(db, f"state = 'queued' AND (name != 'deep' OR NOT {_PAUSED})"), key=_order, default=None)
            if job is None:
                return None
            db.execute("UPDATE jobs SET state = 'running', attempts = attempts + 1 WHERE id = ?", (job.id,))
            return self._jobs(db, "id = ?", (job.id,))[0]

    def done(self, job_id: int) -> None:
        """The job ended. An undelivered answer stays "unsent", and a held job stays "queued"."""
        with self._db() as db:
            db.execute("UPDATE jobs SET state = 'done' WHERE id = ? AND state NOT IN ('unsent', 'queued')", (job_id,))

    # --- the pause of research at the limit of the AI service ---
    def pause(self, until: datetime) -> None:
        with self._db() as db:
            db.execute("INSERT OR REPLACE INTO facts VALUES ('paused', ?)",
                       (until.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),))
            db.execute("UPDATE jobs SET held = 1 WHERE name = 'deep' AND state IN ('new', 'queued')")

    def paused_until(self) -> datetime | None:
        """The end of the pause (UTC), or None when research can run."""
        with self._db() as db:
            row = db.execute(f"SELECT value FROM facts WHERE name = 'paused' AND {_PAUSED}").fetchone()
        return datetime.fromisoformat(row[0]).replace(tzinfo=timezone.utc) if row else None

    def hold(self, job_id: int) -> bool:
        """Put a running job back, without the use of an attempt. False when the job is more than
        one day old: then it does not wait again."""
        with self._db() as db:
            cur = db.execute("UPDATE jobs SET state = 'queued', held = 1, attempts = attempts - 1 "
                             "WHERE id = ? AND created > datetime('now', '-1 day')", (job_id,))
            return cur.rowcount == 1

    # --- the updater (bot/update.py) ---
    def freeze(self, seconds: int) -> bool:
        """Let no job start for at most `seconds`. False, with no effect, when a job runs."""
        with self._db() as db:
            if self._jobs(db, "state = 'running'"):
                return False
            db.execute("INSERT OR REPLACE INTO facts VALUES ('frozen', datetime('now', ?))",
                       (f"+{seconds} seconds",))
            return True

    def thaw(self) -> None:
        with self._db() as db:
            db.execute("DELETE FROM facts WHERE name = 'frozen'")

    # --- single facts: "polling" (the process id of a bot that got an answer from Telegram),
    # "group" (the id of the allowed group) ---
    def set_fact(self, name: str, value: str) -> None:
        with self._db() as db:
            db.execute("INSERT OR REPLACE INTO facts VALUES (?, ?)", (name, value))

    def fact(self, name: str) -> str | None:
        with self._db() as db:
            row = db.execute("SELECT value FROM facts WHERE name = ?", (name,)).fetchone()
        return row[0] if row else None

    def today(self, name: str) -> list[Job]:
        """The jobs of this kind that were asked for in this UTC day and did not fail."""
        with self._db() as db:
            return self._jobs(db, "name = ? AND day = date('now') AND state != 'failed'", (name,))

    def answered(self, job_id: int, answer: str) -> None:
        """Save the answer before it is sent, so that a crash cannot repeat the paid work."""
        with self._db() as db:
            db.execute("UPDATE jobs SET state = 'unsent', answer = ?, created = CURRENT_TIMESTAMP "
                       "WHERE id = ?", (answer, job_id))

    def sent(self, job_id: int) -> None:
        with self._db() as db:
            db.execute("UPDATE jobs SET state = 'done', answer = NULL WHERE id = ?", (job_id,))

    def unsent(self) -> list[tuple[Job, str]]:
        """The answers to deliver again. After one day an answer is too old to send."""
        with self._db() as db:
            db.execute("UPDATE jobs SET state = 'failed' WHERE state = 'unsent' AND created < "
                       "datetime('now', '-1 day')")
            answers = dict(db.execute("SELECT id, answer FROM jobs WHERE state = 'unsent'").fetchall())
            return [(j, answers[j.id]) for j in self._jobs(db, "state = 'unsent'")]

    def retry(self, job_id: int) -> bool | None:
        """After a crash: True when the job runs again, False when it failed for good, None when it
        was not running (it finished before the crash)."""
        with self._db() as db:
            job = next(iter(self._jobs(db, "id = ? AND state = 'running'", (job_id,))), None)
            if job is None:
                return None
            again = job.attempts < MAX_ATTEMPTS
            db.execute("UPDATE jobs SET state = ? WHERE id = ?", ("queued" if again else "failed", job_id))
            return again

    def recover(self) -> list[Job]:
        """At the start of the bot, before any job runs. Returns the jobs that failed for good."""
        with self._db() as db:
            failed = self._jobs(db, "state = 'running' AND attempts >= ?", (MAX_ATTEMPTS,))
            db.execute("UPDATE jobs SET state = 'failed' WHERE state = 'running' AND attempts >= ?",
                       (MAX_ATTEMPTS,))
            db.execute("UPDATE jobs SET state = 'queued' WHERE state IN ('new', 'running')")
            db.execute("DELETE FROM jobs WHERE state IN ('done', 'failed') AND created < "
                       "datetime('now', '-30 days')")
        return failed

    def line(self) -> list[Job]:
        """The running job and the waiting jobs, in the order in which they run."""
        with self._db() as db:
            return sorted(self._jobs(db, _ACTIVE), key=_order)

    # --- reminders ---
    def remind(self, ticker: str, day: date, chat: str = "") -> None:
        with self._db() as db:
            db.execute("INSERT OR REPLACE INTO chat_reminders VALUES (?, ?, ?)", (ticker, chat, day.isoformat()))

    def due(self, today: date) -> list[tuple[str, date, str]]:
        """(ticker, results day, chat) of the reminders whose results day is before `today`."""
        with self._db() as db:
            rows = db.execute("SELECT ticker, day, chat FROM chat_reminders WHERE day < ? ORDER BY day, ticker",
                              (today.isoformat(),)).fetchall()
        return [(t, date.fromisoformat(d), c) for t, d, c in rows]

    def reminded(self, ticker: str, chat: str = "") -> None:
        with self._db() as db:
            db.execute("DELETE FROM chat_reminders WHERE ticker = ? AND chat = ?", (ticker, chat))
