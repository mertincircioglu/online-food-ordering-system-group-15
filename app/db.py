import os
import re
import textwrap
import time
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import date, datetime
from decimal import Decimal
from typing import Optional

import psycopg2
from psycopg2.extras import RealDictCursor

DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "postgresql://biteflow:biteflow_pass@db:5432/biteflow_db",
)

_sql_log: ContextVar[Optional[list]] = ContextVar("_sql_log", default=None)
_BCRYPT_RE = re.compile(r"^\$2[aby]\$\d{2}\$")


def start_sql_log() -> list:
    queries: list = []
    _sql_log.set(queries)
    return queries


def get_sql_log() -> list:
    return _sql_log.get() or []


def clear_sql_log() -> None:
    _sql_log.set(None)


def _format_param(val):
    if val is None or isinstance(val, (bool, int, float)):
        return repr(val)
    if isinstance(val, Decimal):
        return f"{val}"
    if isinstance(val, (datetime, date)):
        return repr(val.isoformat())
    if isinstance(val, (list, tuple)):
        inner = ", ".join(_format_param(v) for v in list(val)[:8])
        if len(val) > 8:
            inner += f", ... (+{len(val) - 8} more)"
        return f"[{inner}]" if isinstance(val, list) else f"({inner})"
    s = str(val)
    if _BCRYPT_RE.match(s):
        return "'***REDACTED_BCRYPT***'"
    if len(s) > 100:
        s = s[:97] + "..."
    return repr(s)


def _sanitize_params(params) -> str:
    if not params:
        return ""
    if isinstance(params, dict):
        items = [f"{k}={_format_param(v)}" for k, v in params.items()]
        return ", ".join(items)
    if isinstance(params, (list, tuple)):
        return ", ".join(_format_param(v) for v in params)
    return _format_param(params)


def _extract_op(sql_text: str) -> str:
    for line in sql_text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("--"):
            continue
        token = stripped.split(None, 1)[0].upper()
        if token in ("SELECT", "INSERT", "UPDATE", "DELETE"):
            return token
        if token == "WITH":
            return "SELECT"
        return token
    return "SQL"


class LoggingRealDictCursor(RealDictCursor):
    def execute(self, query, vars=None):
        t0 = time.perf_counter()
        try:
            return super().execute(query, vars)
        finally:
            log_list = _sql_log.get()
            if log_list is not None:
                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                raw_sql = query.decode("utf-8", errors="replace") if isinstance(query, (bytes, bytearray)) else str(query)
                cleaned_sql = textwrap.dedent(raw_sql).strip()
                log_list.append(
                    {
                        "op": _extract_op(cleaned_sql),
                        "sql": cleaned_sql,
                        "params": _sanitize_params(vars),
                        "duration_ms": round(elapsed_ms, 2),
                        "rowcount": max(0, self.rowcount) if self.rowcount is not None else 0,
                    }
                )


@contextmanager
def get_db():
    conn = psycopg2.connect(DATABASE_URL, cursor_factory=LoggingRealDictCursor)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def fetch_all(query: str, params=None):
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(query, params or ())
            return cur.fetchall()


def fetch_one(query: str, params=None):
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(query, params or ())
            return cur.fetchone()


def execute_query(query: str, params=None):
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(query, params or ())
            return cur.rowcount
