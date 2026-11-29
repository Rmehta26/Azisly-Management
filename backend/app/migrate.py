"""Schema management with Alembic. Run on startup (and via `python -m app.migrate`).

* New database           -> all migrations are applied.
* Database created before migrations existed (by create_all) -> stamped as the baseline, then upgraded.
  Data is never dropped.
* Up-to-date database    -> nothing happens.
"""
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import inspect

from .db import engine

BASELINE = "0001_baseline"
_INI = Path(__file__).resolve().parent.parent / "alembic.ini"


def _config() -> Config:
    cfg = Config(str(_INI))
    cfg.set_main_option("script_location", str(_INI.parent / "migrations"))
    return cfg


def run_migrations() -> str:
    cfg = _config()
    tables = set(inspect(engine).get_table_names())
    action = "upgraded"
    if "alembic_version" not in tables and "tenants" in tables:
        command.stamp(cfg, BASELINE)  # legacy create_all database: matches the baseline schema
        action = "stamped baseline, then upgraded"
    command.upgrade(cfg, "head")
    return action


if __name__ == "__main__":
    print(run_migrations())
