"""Settings from the repository .env (same layout and keys as ris_kpi_golden_new_logic_modular_dhms).

An environment variable of the same name wins over the value in .env.
"""
import os
from dataclasses import dataclass
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[1]
ENV_FILE = ROOT_DIR / ".env"


def load_env(path=ENV_FILE):
    """KEY=VALUE lines of the .env file into os.environ (variables already set win; # comments, quotes allowed).
    Returns True when the file exists."""
    path = Path(path)
    if not path.is_file():
        return False
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.split(" #", 1)[0].strip().strip('"').strip("'")
        os.environ.setdefault(key.strip(), value)
    return True


def env_bool(name, default):
    """True / False setting from the environment (.env): true/false, yes/no, 1/0 (any case)."""
    value = (os.getenv(name) or "").strip().lower()
    if not value:
        return default
    if value in ("1", "true", "yes", "y"):
        return True
    if value in ("0", "false", "no", "n"):
        return False
    raise ValueError(f"{name} must be True or False (in {ENV_FILE} or the environment), not {value!r}")


def env_str(name, default=""):
    return (os.getenv(name) or "").strip() or default


ENV_FILE_FOUND = load_env()


@dataclass
class Settings:
    # Input: DB tables exported by the DB export job; master_upc_project.csv is read from this folder
    s3_db_tables_dir: str = env_str("S3_DB_TABLES_DIR", "s3://dhms-new-stgae/NSV/DHMS/DIC_Staging/Latest").rstrip("/")
    master_upc_file: str = env_str("MASTER_UPC_FILE", "master_upc_project.csv")

    # Excel with the corrected lanes (relative to the repository root, or an absolute path)
    excel_path: str = str(ROOT_DIR / env_str("EXCEL_PATH", "lane_updated_project_master.xlsx"))
    excel_sheet: str = env_str("EXCEL_SHEET", "0")  # sheet name or index
    excel_upc_col: str = env_str("EXCEL_UPC_COL", "UPC")
    excel_lanes_col: str = env_str("EXCEL_LANES_COL", "No of Lanes")

    # Target DB (PostgreSQL)
    db_host: str = env_str("DB_HOST")
    db_port: int = int(env_str("DB_PORT", "5432"))
    db_name: str = env_str("DB_NAME")
    db_user: str = env_str("DB_USER")
    db_password: str = env_str("DB_PASSWORD")
    db_schema: str = env_str("DB_SCHEMA", "public")
    db_table: str = env_str("DB_TABLE", "master_upc_project")
    db_upc_col: str = env_str("DB_UPC_COL", "upc")
    db_target_col: str = env_str("DB_TARGET_COL", "lane_config")
    touch_updated_at: bool = env_bool("TOUCH_UPDATED_AT", True)

    output_dir: str = str(ROOT_DIR / env_str("OUTPUT_DIR", "output"))

    @property
    def s3_master_csv_uri(self) -> str:
        return f"{self.s3_db_tables_dir}/{self.master_upc_file}"

    @property
    def db_configured(self) -> bool:
        return all([self.db_host, self.db_name, self.db_user, self.db_password])

    @property
    def sheet(self):
        return int(self.excel_sheet) if self.excel_sheet.isdigit() else self.excel_sheet
