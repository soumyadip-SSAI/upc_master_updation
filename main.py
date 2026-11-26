"""Overwrite master_upc_project.lane_config with Excel 'No of Lanes', matched on UPC.

Usage
-----
  python main.py                 # DRY RUN (default): S3 + Excel -> plan, live DB check, no writes
  python main.py --push          # dry run, then asks you to type YES, then writes in one transaction
  python main.py --push --yes    # non-interactive push

Options
  --local-csv PATH   use a local copy of master_upc_project.csv instead of S3
  --excel PATH       override EXCEL_PATH
  --no-db-check      dry run only from the S3 snapshot (skip connecting to the DB)
  --show-all         print every 'already same' UPC instead of the first 15
"""
import argparse
import logging
import sys

from lane_sync import db, report
from lane_sync.config import Settings
from lane_sync.mapper import TO_UPDATE, build_plan, updates_from_plan
from lane_sync.readers import read_db_snapshot, read_excel

log = logging.getLogger("lane_sync")


def parse_args():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--push", action="store_true", help="write the changes to the DB after the dry run")
    p.add_argument("--yes", action="store_true", help="skip the interactive YES confirmation on --push")
    p.add_argument("--local-csv", help="local master_upc_project.csv instead of S3")
    p.add_argument("--excel", help="path to lane_updated_project_master.xlsx")
    p.add_argument("--no-db-check", action="store_true", help="dry run without connecting to the DB")
    p.add_argument("--show-all", action="store_true", help="print all UNCHANGED UPCs")
    return p.parse_args()


def main() -> int:
    args = parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(name)s | %(message)s")
    cfg = Settings()
    if args.excel:
        cfg.excel_path = args.excel

    # 1) Read inputs and build the plan from the S3 snapshot
    snapshot = read_db_snapshot(cfg, local_csv=args.local_csv)
    excel = read_excel(cfg)
    plan = build_plan(snapshot, excel, cfg)

    # 2) Live DB check (read-only) - what would really change right now
    conn = None
    if args.push or not args.no_db_check:
        if not cfg.db_configured:
            if args.push:
                log.error("Cannot push: DB credentials missing in .env")
                return 2
            log.warning("DB credentials not set - dry run uses the S3 snapshot only")
        else:
            conn = db.connect(cfg)
            live = db.fetch_live(conn, cfg, plan.loc[plan["status"] == TO_UPDATE, "upc"].tolist())
            plan = db.apply_live_check(plan, live)

    # 3) DRY RUN report
    report.print_report(plan, "DRY RUN - nothing written yet", done_status=TO_UPDATE, show_all=args.show_all)
    report.save(plan, cfg.output_dir, "dry_run_plan")
    updates = updates_from_plan(plan)

    if not args.push:
        print("Dry run complete. Re-run with --push to write these changes to the DB.")
        return 0
    if updates.empty:
        print("Nothing to push - DB already matches the Excel for all mappable UPCs.")
        return 0

    # 4) Confirm, back up, push
    target = f"{cfg.db_schema}.{cfg.db_table}.{cfg.db_target_col}"
    if not args.yes:
        ans = input(f"\nAbout to update {len(updates)} rows of {target} on {cfg.db_host}/{cfg.db_name}.\n"
                    f"Type YES to continue: ").strip()
        if ans != "YES":
            print("Aborted - nothing written.")
            return 1

    backup = updates.rename(columns={"db_lane_config": "old_lane_config"})
    backup_path = report.save(backup, cfg.output_dir, "backup_before_push")
    print(f"Backup of old values (use to roll back): {backup_path}")

    try:
        updated = db.push_updates(conn, cfg, updates)
    finally:
        conn.close()

    # 5) Final report
    final = plan.copy()
    mask = final["status"] == TO_UPDATE
    hit = mask & final["upc"].isin(updated)
    miss = mask & ~final["upc"].isin(updated)
    final.loc[hit, "status"] = db.UPDATED
    final.loc[miss, ["status", "reason"]] = [db.PUSH_FAILED, "row changed/removed between check and push"]
    report.print_report(final, "FINAL PUSH - committed", done_status=db.UPDATED, show_all=args.show_all)
    report.save(final, cfg.output_dir, "push_result")
    return 0


if __name__ == "__main__":
    sys.exit(main())
