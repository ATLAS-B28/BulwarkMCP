"""SQLite storage and queries for gateway events."""
import sqlite3
from contextlib import closing

SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    request_id  TEXT UNIQUE,          -- makes re-ingesting the same line harmless
    ts          TEXT NOT NULL,        -- ISO-8601 with offset, as logged
    ts_epoch    REAL NOT NULL,        -- UTC seconds, for range queries
    client      TEXT,
    http_method TEXT,
    path        TEXT,
    status      INTEGER,
    bytes       INTEGER,
    duration_ms REAL,
    rpc_method  TEXT,
    tool        TEXT,
    decision    TEXT NOT NULL,
    reason      TEXT,
    remote      TEXT
);
CREATE INDEX IF NOT EXISTS idx_events_ts       ON events(ts_epoch);
CREATE INDEX IF NOT EXISTS idx_events_client   ON events(client, ts_epoch);
CREATE INDEX IF NOT EXISTS idx_events_decision ON events(decision, ts_epoch);
CREATE TABLE IF NOT EXISTS state (key TEXT PRIMARY KEY, value TEXT);
"""

# Decisions that mean "the gateway stepped in" (everything except plain allow/error).
INTERVENTIONS = ("deny", "block", "flag", "rate_limited", "unauthenticated")
_IV = ",".join(f"'{d}'" for d in INTERVENTIONS)  # fixed constants, safe to inline


def connect(path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(path, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")     # readers don't block the writer
    conn.execute("PRAGMA synchronous=NORMAL")
    return conn


def init(path: str) -> None:
    with closing(connect(path)) as conn:
        conn.executescript(SCHEMA)


def get_state(conn, key):
    row = conn.execute("SELECT value FROM state WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else None


def set_state(conn, key, value):
    conn.execute("INSERT INTO state(key, value) VALUES(?, ?) "
                 "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, str(value)))


def _percentile(sorted_vals, p):
    if not sorted_vals:
        return None
    k = min(len(sorted_vals) - 1, max(0, round(p / 100 * (len(sorted_vals) - 1))))
    return round(sorted_vals[k], 3)


def summary(conn, since_epoch: float) -> dict:
    def rows(sql):
        return [dict(r) for r in conn.execute(sql, (since_epoch,)).fetchall()]

    decisions = {r["decision"]: r["n"] for r in rows(
        "SELECT decision, COUNT(*) AS n FROM events WHERE ts_epoch >= ? GROUP BY decision")}
    durations = sorted(r["duration_ms"] for r in rows(
        "SELECT duration_ms FROM events WHERE ts_epoch >= ? AND duration_ms IS NOT NULL LIMIT 200000"))
    return {
        "total": sum(decisions.values()),
        "decisions": decisions,
        "latency_ms": {"p50": _percentile(durations, 50), "p95": _percentile(durations, 95),
                       "max": round(durations[-1], 3) if durations else None},
        "clients": rows(
            "SELECT COALESCE(client, '(anonymous)') AS client, COUNT(*) AS requests, "
            f"COALESCE(SUM(decision IN ({_IV})), 0) AS interventions "
            "FROM events WHERE ts_epoch >= ? GROUP BY 1 ORDER BY requests DESC LIMIT 10"),
        "tools": rows(
            "SELECT tool, COUNT(*) AS calls, "
            f"COALESCE(SUM(decision IN ({_IV})), 0) AS interventions "
            "FROM events WHERE ts_epoch >= ? AND tool IS NOT NULL "
            "GROUP BY tool ORDER BY calls DESC LIMIT 10"),
        "timeline": rows(
            "SELECT CAST(ts_epoch / 60 AS INTEGER) * 60 AS minute, COUNT(*) AS total, "
            f"COALESCE(SUM(decision IN ({_IV})), 0) AS interventions "
            "FROM events WHERE ts_epoch >= ? GROUP BY minute ORDER BY minute"),
    }


def recent_events(conn, limit: int, decision=None, client=None, tool=None, interventions_only=False) -> list:
    where, args = [], []
    if interventions_only:
        where.append(f"decision IN ({_IV})")
    for col, val in (("decision", decision), ("client", client), ("tool", tool)):  # fixed column names
        if val:
            where.append(f"{col} = ?")
            args.append(val)
    sql = "SELECT * FROM events"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY id DESC LIMIT ?"
    return [dict(r) for r in conn.execute(sql, (*args, limit)).fetchall()]


def count_and_last(conn) -> dict:
    row = conn.execute("SELECT COUNT(*) AS n, MAX(ts) AS last_ts FROM events").fetchone()
    return {"events": row["n"], "last_event_ts": row["last_ts"]}