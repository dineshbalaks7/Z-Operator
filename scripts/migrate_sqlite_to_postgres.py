"""Copy Z-Operator data from local SQLite into hosted PostgreSQL (or another empty DB).

Usage:
    # Preview source table counts only
    python scripts/migrate_sqlite_to_postgres.py --dry-run

    # Copy all tables into hosted Postgres
    $env:TARGET_DATABASE_URL = "postgresql://user:pass@host/db?sslmode=require"
    python scripts/migrate_sqlite_to_postgres.py

    # Copy only reusable configuration tables (skip old test runs/logs/sessions)
    python scripts/migrate_sqlite_to_postgres.py --only-core
"""

from __future__ import annotations

import argparse
import os
import sys
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import func, inspect, select
from sqlalchemy.engine import Engine, make_url

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.db import models  # noqa: F401, E402
from app.db.migrations import run_migrations  # noqa: E402
from app.db.session import Base, create_db_engine, normalize_database_url  # noqa: E402

CORE_TABLES = frozenset(
    {
        "workflows",
        "workflow_versions",
        "schedules",
        "website_watchers",
    }
)
SKIP_COPY_TABLES = frozenset({"schema_migrations"})


@dataclass
class TableMigrationReport:
    table: str
    source_rows: int
    copied_rows: int
    target_rows: int


def _safe_url(url: str) -> str:
    try:
        return make_url(url).render_as_string(hide_password=True)
    except Exception:
        return "<invalid-url>"


def migrate_database(
    *,
    source_url: str,
    target_url: str | None = None,
    dry_run: bool = False,
    only_core: bool = False,
    batch_size: int = 200,
    allow_non_empty: bool = False,
) -> list[TableMigrationReport]:
    if batch_size < 1:
        raise ValueError("batch_size must be >= 1")

    src_norm = normalize_database_url(source_url)
    src_engine = create_db_engine(src_norm)
    target_engine: Engine | None = None

    try:
        src_inspector = inspect(src_engine)
        src_table_names = set(src_inspector.get_table_names())
        selected_tables = [
            table
            for table in Base.metadata.sorted_tables
            if table.name not in SKIP_COPY_TABLES
            and (not only_core or table.name in CORE_TABLES)
            and table.name in src_table_names
        ]

        source_counts: dict[str, int] = {}
        with src_engine.connect() as src_conn:
            for table in selected_tables:
                source_counts[table.name] = int(
                    src_conn.execute(select(func.count()).select_from(table)).scalar_one()
                )

        if dry_run:
            return [
                TableMigrationReport(
                    table=t.name,
                    source_rows=source_counts[t.name],
                    copied_rows=0,
                    target_rows=0,
                )
                for t in selected_tables
            ]

        if not target_url:
            raise ValueError("Provide --target or set TARGET_DATABASE_URL / DATABASE_URL.")

        dst_norm = normalize_database_url(target_url)
        if src_norm == dst_norm:
            raise ValueError("Source and target database URLs must be different.")

        target_engine = create_db_engine(dst_norm)
        run_migrations(target_engine)

        # Fail safely before inserting if target already contains rows.
        if not allow_non_empty:
            non_empty: list[str] = []
            with target_engine.connect() as dst_conn:
                for table in selected_tables:
                    existing = int(
                        dst_conn.execute(select(func.count()).select_from(table)).scalar_one()
                    )
                    if existing > 0:
                        non_empty.append(f"{table.name} ({existing})")
            if non_empty:
                raise RuntimeError(
                    "Target database already contains data in: "
                    + ", ".join(non_empty)
                    + ". Use an empty database or pass --allow-non-empty."
                )

        copied_counts: dict[str, int] = {}
        with src_engine.connect() as src_conn, target_engine.begin() as dst_conn:
            for table in selected_tables:
                src_cols = {c["name"] for c in src_inspector.get_columns(table.name)}
                common_cols = [c.name for c in table.columns if c.name in src_cols]
                if not common_cols or source_counts[table.name] == 0:
                    copied_counts[table.name] = 0
                    continue

                copied = 0
                result = src_conn.execute(select(*(table.c[col] for col in common_cols)))
                while True:
                    batch = result.mappings().fetchmany(batch_size)
                    if not batch:
                        break
                    dst_conn.execute(table.insert(), [dict(row) for row in batch])
                    copied += len(batch)
                copied_counts[table.name] = copied

        reports: list[TableMigrationReport] = []
        mismatches: list[str] = []
        with target_engine.connect() as dst_conn:
            for table in selected_tables:
                dst_count = int(
                    dst_conn.execute(select(func.count()).select_from(table)).scalar_one()
                )
                src_count = source_counts[table.name]
                copied = copied_counts[table.name]
                reports.append(
                    TableMigrationReport(
                        table=table.name,
                        source_rows=src_count,
                        copied_rows=copied,
                        target_rows=dst_count,
                    )
                )
                if not allow_non_empty and dst_count != src_count:
                    mismatches.append(f"{table.name}: source={src_count} target={dst_count}")

        if mismatches:
            raise RuntimeError("Row-count verification failed: " + ", ".join(mismatches))
        return reports
    finally:
        src_engine.dispose()
        if target_engine is not None:
            target_engine.dispose()


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Migrate Z-Operator data from SQLite to hosted PostgreSQL."
    )
    parser.add_argument(
        "--source",
        default=os.getenv("SOURCE_DATABASE_URL", "sqlite:///./data/z_operator.db"),
        help="Source SQLite database URL (default: sqlite:///./data/z_operator.db)",
    )
    parser.add_argument(
        "--target",
        default=os.getenv("TARGET_DATABASE_URL") or os.getenv("DATABASE_URL_UNPOOLED") or os.getenv("DATABASE_URL"),
        help="Target Postgres URL (defaults to TARGET_DATABASE_URL, DATABASE_URL_UNPOOLED, or DATABASE_URL)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Inspect source tables and row counts without writing to target.",
    )
    parser.add_argument(
        "--only-core",
        action="store_true",
        help="Copy only reusable config tables: workflows, workflow_versions, schedules, website_watchers.",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=200,
        help="Number of rows per insert batch (default: 200).",
    )
    parser.add_argument(
        "--allow-non-empty",
        action="store_true",
        help="Allow inserting into tables that already contain rows.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    print(f"Source: {_safe_url(args.source)}")
    if not args.dry_run and args.target:
        print(f"Target: {_safe_url(args.target)}")

    reports = migrate_database(
        source_url=args.source,
        target_url=args.target,
        dry_run=args.dry_run,
        only_core=args.only_core,
        batch_size=args.batch_size,
        allow_non_empty=args.allow_non_empty,
    )

    if args.dry_run:
        print("\nDry run summary (source row counts):")
        total = 0
        for r in reports:
            print(f"  {r.table}: {r.source_rows}")
            total += r.source_rows
        print(f"Total rows selected: {total} across {len(reports)} tables.")
        return 0

    print("\nMigration verified:")
    total_copied = 0
    for r in reports:
        print(f"  {r.table}: source={r.source_rows} copied={r.copied_rows} target={r.target_rows}")
        total_copied += r.copied_rows
    print(f"Total rows copied: {total_copied} across {len(reports)} tables.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
