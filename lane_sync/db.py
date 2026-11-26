"""PostgreSQL access: live check against the real table, backup, and transactional update."""
import logging

import pandas as pd

from .config import Settings
from .mapper import TO_UPDATE

log = logging.getLogger(__name__)

# Extra statuses produced by the live-DB check / push
LIVE_MISSING = "NOT_IN_LIVE_DB"
LIVE_DUPLICATE = "DUPLICATE_IN_LIVE_DB"
LIVE_UNCHANGED = "UNCHANGED_IN_LIVE_DB"
UPDATED = "UPDATED"
PUSH_FAILED = "PUSH_FAILED"


def connect(cfg: Settings):
    import psycopg2

    if not cfg.db_configured:
        raise RuntimeError("DB credentials missing - set DB_HOST, DB_NAME, DB_USER, DB_PASSWORD in .env")
    log.info("Connecting to %s:%s/%s as %s", cfg.db_host, cfg.db_port, cfg.db_name, cfg.db_user)
    conn = psycopg2.connect(
        host=cfg.db_host, port=cfg.db_port, dbname=cfg.db_name,
        user=cfg.db_user, password=cfg.db_password, connect_timeout=15, application_name="dic_upc_lane_sync",
    )
    conn.autocommit = False
    return conn


def _table(cfg: Settings):
    from psycopg2 import sql

    return sql.Identifier(cfg.db_schema, cfg.db_table)


def fetch_live(conn, cfg: Settings, upcs: list) -> pd.DataFrame:
    """Current lane_config + row count per UPC in the live table."""
    from psycopg2 import sql

    q = sql.SQL(
        "SELECT {upc} AS upc, MAX({col}) AS lane_config, COUNT(*) AS n "
        "FROM {tbl} WHERE {upc} = ANY(%s) GROUP BY {upc}"
    ).format(upc=sql.Identifier(cfg.db_upc_col), col=sql.Identifier(cfg.db_target_col), tbl=_table(cfg))
    with conn.cursor() as cur:
        cur.execute(q, (list(upcs),))
        rows = cur.fetchall()
    conn.rollback()  # end the read-only transaction
    return pd.DataFrame(rows, columns=["upc", "lane_config", "n"])


def apply_live_check(plan: pd.DataFrame, live: pd.DataFrame) -> pd.DataFrame:
    """Re-evaluate TO_UPDATE rows against the live DB (it may differ from the S3 snapshot)."""
    plan = plan.copy()
    live_map = {r.upc: (r.lane_config, int(r.n)) for r in live.itertuples()}
    for i in plan.index[plan["status"] == TO_UPDATE]:
        upc, new, snap = plan.at[i, "upc"], plan.at[i, "excel_no_of_lanes"], plan.at[i, "db_lane_config"]
        if upc not in live_map:
            plan.loc[i, ["status", "reason"]] = [LIVE_MISSING, "UPC is in S3 snapshot but not in live DB table"]
            continue
        cur, n = live_map[upc]
        cur = "" if cur is None else str(cur).strip()
        if n > 1:
            plan.loc[i, ["status", "reason"]] = [LIVE_DUPLICATE, f"UPC has {n} rows in live DB - skipped"]
        elif cur == new:
            plan.loc[i, ["status", "reason"]] = [LIVE_UNCHANGED, "live DB lane_config already equals Excel value"]
        else:
            plan.at[i, "db_lane_config"] = cur
            note = f" (S3 snapshot had '{snap}')" if cur != snap else ""
            plan.at[i, "reason"] = f"'{cur}' -> '{new}'{note}"
    return plan


def push_updates(conn, cfg: Settings, updates: pd.DataFrame) -> set:
    """Write all updates in ONE transaction. Returns the set of UPCs actually updated.

    Rolls back everything if the DB touches a different set of rows than planned.
    """
    from psycopg2 import sql
    from psycopg2.extras import execute_values

    if updates.empty:
        return set()

    set_clause = sql.SQL("{col} = v.new_val").format(col=sql.Identifier(cfg.db_target_col))
    if cfg.touch_updated_at:
        set_clause = sql.SQL("{}, updated_at = now()").format(set_clause)

    q = sql.SQL(
        "UPDATE {tbl} AS t SET {set_clause} "
        "FROM (VALUES %s) AS v(upc, new_val) "
        "WHERE t.{upc} = v.upc AND t.{col} IS DISTINCT FROM v.new_val "
        "RETURNING t.{upc}"
    ).format(tbl=_table(cfg), set_clause=set_clause,
             upc=sql.Identifier(cfg.db_upc_col), col=sql.Identifier(cfg.db_target_col))

    values = list(updates[["upc", "new_lane_config"]].itertuples(index=False, name=None))
    expected = set(updates["upc"])
    try:
        with conn.cursor() as cur:
            returned = execute_values(cur, q.as_string(conn), values, page_size=1000, fetch=True)
        got = [r[0] for r in returned]
        got_set = set(got)
        if len(got) != len(got_set) or not got_set.issubset(expected):
            raise RuntimeError(
                f"Unexpected rows touched (returned={len(got)}, unique={len(got_set)}, "
                f"unexpected={sorted(got_set - expected)[:10]}) - rolling back"
            )
        conn.commit()
        log.info("Committed %d row updates", len(got_set))
        return got_set
    except Exception:
        conn.rollback()
        log.exception("Push failed - transaction rolled back, DB unchanged")
        raise
