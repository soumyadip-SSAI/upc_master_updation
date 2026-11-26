"""Readers for the S3 DB snapshot CSV and the lane-updated Excel."""
import io
import logging
from urllib.parse import urlparse

import pandas as pd

from .config import Settings

log = logging.getLogger(__name__)


def _read_csv_bytes(data) -> pd.DataFrame:
    # Everything as string so values like "4" / "4L" / UUIDs are not mangled.
    return pd.read_csv(data, dtype=str, keep_default_na=False, encoding="utf-8-sig")


def read_db_snapshot(cfg: Settings, local_csv: str = None) -> pd.DataFrame:
    """Read master_upc_project export from S3 (or a local copy if given)."""
    if local_csv:
        log.info("Reading DB snapshot from local file: %s", local_csv)
        df = _read_csv_bytes(local_csv)
    else:
        import boto3

        parsed = urlparse(cfg.s3_master_csv_uri)
        bucket, key = parsed.netloc, parsed.path.lstrip("/")
        log.info("Reading DB snapshot from s3://%s/%s", bucket, key)
        # Credentials from the EC2 instance role / default AWS chain (no keys in .env)
        body = boto3.client("s3").get_object(Bucket=bucket, Key=key)["Body"].read()
        df = _read_csv_bytes(io.BytesIO(body))

    for col in (cfg.db_upc_col, cfg.db_target_col):
        if col not in df.columns:
            raise ValueError(f"DB snapshot is missing required column '{col}'")
    log.info("DB snapshot rows: %d", len(df))
    return df


def read_excel(cfg: Settings) -> pd.DataFrame:
    log.info("Reading Excel: %s (sheet=%s)", cfg.excel_path, cfg.sheet)
    df = pd.read_excel(cfg.excel_path, sheet_name=cfg.sheet, dtype=str)
    df = df.fillna("")
    for col in (cfg.excel_upc_col, cfg.excel_lanes_col):
        if col not in df.columns:
            raise ValueError(f"Excel is missing required column '{col}'")
    log.info("Excel rows: %d", len(df))
    return df
