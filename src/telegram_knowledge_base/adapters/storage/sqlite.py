import sqlite3
from contextlib import closing
from pathlib import Path

SCHEMA_VERSION = 21
_MIGRATIONS = {
    1: Path(__file__).with_name("migrations") / "0001_initial.sql",
    2: Path(__file__).with_name("migrations") / "0002_sync.sql",
    3: Path(__file__).with_name("migrations") / "0003_knowledge.sql",
    4: Path(__file__).with_name("migrations") / "0004_web_auth.sql",
    5: Path(__file__).with_name("migrations") / "0005_context_tags.sql",
    6: Path(__file__).with_name("migrations") / "0006_tagging_coverage.sql",
    7: Path(__file__).with_name("migrations") / "0007_tagging_analysis_target.sql",
    8: Path(__file__).with_name("migrations") / "0008_export_imports.sql",
    9: Path(__file__).with_name("migrations") / "0009_hashtag_assignments.sql",
    10: Path(__file__).with_name("migrations") / "0010_tag_workspace.sql",
    11: Path(__file__).with_name("migrations") / "0011_collections.sql",
    12: Path(__file__).with_name("migrations") / "0012_import_directories.sql",
    13: Path(__file__).with_name("migrations") / "0013_feed_workspace.sql",
    14: Path(__file__).with_name("migrations") / "0014_import_jobs.sql",
    15: Path(__file__).with_name("migrations") / "0015_knowledge_jobs.sql",
    16: Path(__file__).with_name("migrations") / "0016_knowledge_job_progress.sql",
    17: Path(__file__).with_name("migrations") / "0017_tag_taxonomy.sql",
    18: Path(__file__).with_name("migrations") / "0018_export_targets.sql",
    19: Path(__file__).with_name("migrations") / "0019_import_exclusions.sql",
    20: Path(__file__).with_name("migrations") / "0020_post_substring_search.sql",
    21: Path(__file__).with_name("migrations") / "0021_unified_favorites.sql",
}


def initialize_database(database: Path) -> None:
    database.parent.mkdir(parents=True, exist_ok=True)

    with closing(sqlite3.connect(database)) as connection, connection:
        connection.execute("PRAGMA foreign_keys = ON")
        version_row = connection.execute("PRAGMA user_version").fetchone()
        if version_row is None:
            raise sqlite3.DatabaseError("Could not read the database schema version.")

        version = version_row[0]
        if version > SCHEMA_VERSION:
            raise ValueError(
                "The database schema is newer than this application supports."
            )
        if version == SCHEMA_VERSION:
            return

        migrations = [
            path.read_text(encoding="utf-8")
            for number, path in _MIGRATIONS.items()
            if number > version
        ]
        if not migrations:
            raise sqlite3.DatabaseError("No migration is available for this schema.")
        script = "\n".join(migrations)
        connection.executescript(
            "BEGIN IMMEDIATE;\n"
            f"{script}\n"
            f"PRAGMA user_version = {SCHEMA_VERSION};\n"
            "COMMIT;"
        )
