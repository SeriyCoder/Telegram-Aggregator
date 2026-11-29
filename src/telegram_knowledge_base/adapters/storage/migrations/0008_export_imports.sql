CREATE TABLE export_imports (
    content_sha256 TEXT PRIMARY KEY CHECK (length(content_sha256) = 64),
    source_telegram_id TEXT NOT NULL REFERENCES sources (telegram_id) ON DELETE CASCADE,
    new_posts INTEGER NOT NULL CHECK (new_posts >= 0),
    existing_posts INTEGER NOT NULL CHECK (existing_posts >= 0),
    skipped_messages INTEGER NOT NULL CHECK (skipped_messages >= 0),
    imported_at TEXT NOT NULL
);

CREATE INDEX export_imports_imported_at_idx
ON export_imports (imported_at DESC);
