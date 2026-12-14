"""Tails the gateway's JSON-lines log and loads request events into SQLite."""
import json
import os
import re
import threading
from datetime import datetime, timezone

from . import db

MAX_CHUNK = 4 * 1024 * 1024   # read at most this much per pass
MAX_FIELD = 200               # clip attacker-influenced strings (tool names, reasons, ...)
_FRACTION = re.compile(r"(\.\d{6})\d+")   # Go logs 7+ fractional digits; Python wants <= 6

INSERT_SQL = """
INSERT OR IGNORE INTO events
 (request_id, ts, ts_epoch, client, http_method, path, status, bytes, duration_ms,
  rpc_method, tool, decision, reason, remote)
VALUES
 (:request_id, :ts, :ts_epoch, :client, :http_method, :path, :status, :bytes, :duration_ms,
  :rpc_method, :tool, :decision, :reason, :remote)
"""


def parse_time(s: str):
    s = _FRACTION.sub(r"\1", s.strip())
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    dt = datetime.fromisoformat(s)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.isoformat(), dt.timestamp()


def _s(v, limit=MAX_FIELD):
    return None if v in (None, "") else str(v)[:limit]


def _num(v, cast, default=None):
    try:
        return cast(v)
    except (TypeError, ValueError):
        return default


def parse_line(line: str):
    """Return a row dict for a gateway request line, or None for anything else."""
    try:
        d = json.loads(line)
    except json.JSONDecodeError:
        return None
    if not isinstance(d, dict) or d.get("msg") != "request":
        return None
    request_id, raw_time = d.get("request_id"), d.get("time")
    if not request_id or not raw_time:
        return None
    try:
        ts, epoch = parse_time(str(raw_time))
    except ValueError:
        return None

    status = _num(d.get("status"), int, 0)
    # Older logs have no decision on plain requests; derive it the way the gateway now does.
    decision = _s(d.get("decision"), 40) or ("allow" if status < 400 else "error")
    return {
        "request_id": _s(request_id, 64), "ts": ts, "ts_epoch": epoch,
        "client": _s(d.get("client")), "http_method": _s(d.get("method"), 16),
        "path": _s(d.get("path")), "status": status,
        "bytes": _num(d.get("bytes"), int, 0), "duration_ms": _num(d.get("duration_ms"), float),
        # "rcp_method" tolerates a typo that existed in early gateway builds
        "rpc_method": _s(d.get("rpc_method") or d.get("rcp_method")),
        "tool": _s(d.get("tool")), "decision": decision,
        "reason": _s(d.get("reason"), 400), "remote": _s(d.get("remote"), 64),
    }


class Tailer:
    def __init__(self, log_path: str, db_path: str, poll: float = 0.5):
        self.log_path, self.db_path, self.poll = os.path.abspath(log_path), db_path, poll
        self.stats = {"lines": 0, "skipped": 0, "inserted": 0, "last_error": None}

    def _state_key(self):
        return f"offset:{self.log_path}"

    def run_once(self, conn) -> int:
        """Ingest any complete new lines. Returns the number of lines consumed."""
        try:
            st = os.stat(self.log_path)
        except FileNotFoundError:
            return 0

        saved = (db.get_state(conn, self._state_key()) or "0:0").split(":")
        offset, inode = int(saved[0]), int(saved[1])
        if inode != st.st_ino or st.st_size < offset:   # rotated or truncated: start over
            offset = 0
        if st.st_size == offset:
            return 0

        with open(self.log_path, "rb") as f:
            f.seek(offset)
            chunk = f.read(MAX_CHUNK)
        end = chunk.rfind(b"\n")
        if end == -1:                       # no complete line yet
            if len(chunk) < MAX_CHUNK:
                return 0
            end = len(chunk) - 1            # one absurdly long line: drop it
        raw_lines = chunk[:end].split(b"\n")

        rows = []
        for raw in raw_lines:
            self.stats["lines"] += 1
            row = parse_line(raw.decode("utf-8", "replace").strip())
            if row is None:
                self.stats["skipped"] += 1
            else:
                rows.append(row)

        with conn:   # one transaction: rows and the new offset commit together
            before = conn.total_changes
            conn.executemany(INSERT_SQL, rows)
            self.stats["inserted"] += conn.total_changes - before
            db.set_state(conn, self._state_key(), f"{offset + end + 1}:{st.st_ino}")
        return len(raw_lines)

    def run_forever(self, stop: threading.Event):
        conn = db.connect(self.db_path)
        try:
            while not stop.is_set():
                consumed = 0
                try:
                    consumed = self.run_once(conn)
                except Exception as exc:        # keep tailing; surface it in /api/health
                    self.stats["last_error"] = repr(exc)
                if consumed == 0:
                    stop.wait(self.poll)
        finally:
            conn.close()