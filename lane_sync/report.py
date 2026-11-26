"""Console summary + CSV outputs."""
import logging
from datetime import datetime
from pathlib import Path

import pandas as pd

from .mapper import NOT_IN_DB, TO_UPDATE, UNCHANGED

log = logging.getLogger(__name__)

LINE = "=" * 78


def print_report(plan: pd.DataFrame, title: str, done_status: str, show_all: bool = False) -> None:
    """done_status = TO_UPDATE for dry run, UPDATED after push."""
    db_rows = plan[plan["row_source"] == "DB"]
    total = len(db_rows)
    n_done = int((db_rows["status"] == done_status).sum())
    verb = "WILL BE UPDATED" if done_status == TO_UPDATE else "UPDATED"

    print(f"\n{LINE}\n {title}\n{LINE}")
    print(f" Total rows in DB table          : {total}")
    print(f" Excel UPCs not found in DB      : {int((plan['status'] == NOT_IN_DB).sum())}")
    print(f" >>> {verb:<27}: {n_done} / {total}")
    print(f" >>> NOT updated                 : {total - n_done} / {total}")
    print("\n Breakdown by status (all rows):")
    for status, cnt in plan["status"].value_counts().items():
        print(f"   {status:<22} {cnt:>5}")

    not_done = plan[plan["status"] != done_status]
    if not_done.empty:
        print(f"{LINE}\n")
        return

    print(f"\n{LINE}\n NOT UPDATED - UPC and reason\n{LINE}")
    for (status, reason), grp in not_done.groupby(["status", "reason"], sort=False):
        upcs = grp["upc"].tolist()
        print(f"\n [{status}] {reason}  ({len(upcs)})")
        # 'already same' lists can be long and are harmless - truncate unless asked
        limit = None if show_all or status not in (UNCHANGED,) else 15
        for upc, cur, new in grp[["upc", "db_lane_config", "excel_no_of_lanes"]].values[:limit]:
            print(f"    - {upc:<28} db='{cur}'  excel='{new}'")
        if limit and len(upcs) > limit:
            print(f"    ... {len(upcs) - limit} more (see CSV, or run with --show-all)")
    print(f"{LINE}\n")


def save(df: pd.DataFrame, out_dir: str, name: str) -> Path:
    Path(out_dir).mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    path = Path(out_dir) / f"{name}_{ts}.csv"
    df.to_csv(path, index=False)
    log.info("Saved %s", path)
    return path
