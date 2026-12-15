"""Per-table change counters, kept by PostgreSQL triggers.

`table_versions` holds one counter per table. A statement-level trigger bumps it
after every INSERT, UPDATE, DELETE or TRUNCATE, whoever made the change (this
app, another server process, the importer or manual SQL). The SQL repository
uses the counter to know when its in-memory copy of a table is still current.
"""

from app.db.models import MODELS

FUNCTION = """
CREATE OR REPLACE FUNCTION bump_table_version() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    INSERT INTO table_versions (table_name, version) VALUES (TG_TABLE_NAME, 1)
    ON CONFLICT (table_name) DO UPDATE SET version = table_versions.version + 1;
    RETURN NULL;
END $$
"""


def tracked_tables() -> list[str]:
    return [m.__table__.name for m in MODELS.values()]


def install_statements(tables: list[str] | None = None) -> list[str]:
    """For all current tables, or only the given ones (migrations: the tables of that time)."""
    statements = [
        "CREATE TABLE IF NOT EXISTS table_versions (table_name text PRIMARY KEY, version bigint NOT NULL)",
        FUNCTION,
    ]
    for table in tables or tracked_tables():
        statements += [
            f"INSERT INTO table_versions (table_name, version) VALUES ('{table}', 1) ON CONFLICT DO NOTHING",
            f"DROP TRIGGER IF EXISTS trg_{table}_version ON {table}",
            f"CREATE TRIGGER trg_{table}_version AFTER INSERT OR UPDATE OR DELETE OR TRUNCATE ON {table} "
            "FOR EACH STATEMENT EXECUTE FUNCTION bump_table_version()",
        ]
    return statements


def uninstall_statements(tables: list[str] | None = None) -> list[str]:
    return [f"DROP TRIGGER IF EXISTS trg_{t}_version ON {t}" for t in tables or tracked_tables()] + [
        "DROP FUNCTION IF EXISTS bump_table_version()",
        "DROP TABLE IF EXISTS table_versions",
    ]
