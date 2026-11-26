"""Build the update plan: map Excel 'No of Lanes' onto DB lane_config by UPC.

Matching is on the UPC column ONLY (Excel 'UPC' <-> DB 'upc'); alternate UPCs are ignored.

Every DB row and every unmatched Excel row ends up with one status + reason:
    TO_UPDATE   matched, Excel value differs from DB  -> will be written
    UNCHANGED   matched, Excel value already equals DB -> nothing to write
    SKIPPED     matched, but Excel value is blank or conflicting (any other value, incl. 'TBD', is written as-is)
    NOT_IN_EXCEL  DB UPC has no row in Excel
    NOT_IN_DB     Excel UPC has no row in DB
    DUPLICATE_IN_DB  UPC appears more than once in the DB snapshot
"""
import logging

import pandas as pd

from .config import Settings

log = logging.getLogger(__name__)

TO_UPDATE = "TO_UPDATE"
UNCHANGED = "UNCHANGED"
SKIPPED = "SKIPPED"
NOT_IN_EXCEL = "NOT_IN_EXCEL"
NOT_IN_DB = "NOT_IN_DB"
DUPLICATE_IN_DB = "DUPLICATE_IN_DB"

RESULT_COLS = ["upc", "status", "reason", "db_lane_config", "excel_no_of_lanes", "row_source"]


def norm_upc(s: pd.Series) -> pd.Series:
    return s.astype(str).str.strip().str.upper().str.replace(r"\s+", "", regex=True)


def _prepare_excel(xl: pd.DataFrame, cfg: Settings):
    """Return Excel keyed by normalised UPC, with a 'conflict' flag for repeated UPCs."""
    x = pd.DataFrame(
        {
            "upc_raw": xl[cfg.excel_upc_col].astype(str).str.strip(),
            "lanes": xl[cfg.excel_lanes_col].astype(str).str.strip(),
        }
    )
    x["key"] = norm_upc(x["upc_raw"])
    x = x[x["key"] != ""]

    # Duplicate UPCs inside the Excel: fine if they agree, a conflict otherwise.
    conflict_keys = set()
    for key, grp in x[x["key"].duplicated(keep=False)].groupby("key"):
        vals = sorted(set(grp["lanes"]))
        if len(vals) > 1:
            conflict_keys.add(key)
            log.warning("Excel UPC %s has conflicting lanes: %s", key, vals)
    x = x.drop_duplicates("key", keep="first").set_index("key")
    x["conflict"] = x.index.isin(conflict_keys)
    return x


def build_plan(db: pd.DataFrame, xl: pd.DataFrame, cfg: Settings) -> pd.DataFrame:
    x = _prepare_excel(xl, cfg)

    d = pd.DataFrame(
        {
            "upc": db[cfg.db_upc_col].astype(str).str.strip(),
            "db_lane_config": db[cfg.db_target_col].astype(str).str.strip(),
        }
    )
    d["key"] = norm_upc(d["upc"])
    dup_db_keys = set(d.loc[d["key"].duplicated(keep=False), "key"])

    rows = []

    # ---- every DB row ----
    for _, r in d.iterrows():
        key, cur = r["key"], r["db_lane_config"]
        base = {"upc": r["upc"], "db_lane_config": cur, "row_source": "DB"}

        if key in dup_db_keys:
            rows.append({**base, "excel_no_of_lanes": x["lanes"].get(key, ""), "status": DUPLICATE_IN_DB,
                         "reason": "UPC appears more than once in DB table - update would be ambiguous"})
            continue

        if key not in x.index:
            reason = "UPC not present in Excel"
            if key.startswith("DUMMY"):
                reason += " (DUMMY/test project)"
            rows.append({**base, "excel_no_of_lanes": "", "status": NOT_IN_EXCEL, "reason": reason})
            continue

        new = x.at[key, "lanes"]
        base["excel_no_of_lanes"] = new
        if x.at[key, "conflict"]:
            rows.append({**base, "status": SKIPPED,
                         "reason": "UPC repeated in Excel with conflicting 'No of Lanes' values"})
        elif new == "":
            rows.append({**base, "status": SKIPPED, "reason": "Excel 'No of Lanes' is blank"})
        elif new == cur:
            rows.append({**base, "status": UNCHANGED, "reason": "DB lane_config already equals Excel value"})
        else:
            rows.append({**base, "status": TO_UPDATE, "reason": f"'{cur}' -> '{new}'"})

    # ---- Excel rows with no DB match ----
    db_keys = set(d["key"])
    for key, r in x[~x.index.isin(db_keys)].iterrows():
        reason = "Excel UPC not found in DB table"
        rows.append({"upc": r["upc_raw"], "db_lane_config": "", "excel_no_of_lanes": r["lanes"],
                     "row_source": "EXCEL", "status": NOT_IN_DB, "reason": reason})

    return pd.DataFrame(rows, columns=RESULT_COLS)


def updates_from_plan(plan: pd.DataFrame) -> pd.DataFrame:
    """Rows that will actually be written: upc (exact DB spelling) + new value."""
    up = plan[plan["status"] == TO_UPDATE][["upc", "db_lane_config", "excel_no_of_lanes"]]
    return up.rename(columns={"excel_no_of_lanes": "new_lane_config"}).reset_index(drop=True)
