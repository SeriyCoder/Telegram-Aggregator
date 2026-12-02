CREATE TABLE scheduler_settings (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    enabled INTEGER NOT NULL DEFAULT 0 CHECK (enabled IN (0, 1)),
    frequency TEXT NOT NULL DEFAULT '1h' CHECK (
        frequency IN ('15m', '1h', '6h', '12h', '24h')
    ),
    mode TEXT NOT NULL DEFAULT 'preview' CHECK (mode IN ('preview', 'autotag')),
    minimum_confidence REAL NOT NULL DEFAULT 0.65 CHECK (
        minimum_confidence >= 0 AND minimum_confidence <= 1
    ),
    minimum_suggestion_coverage REAL NOT NULL DEFAULT 0.05 CHECK (
        minimum_suggestion_coverage >= 0 AND minimum_suggestion_coverage <= 1
    )
);

INSERT OR IGNORE INTO scheduler_settings (id) VALUES (1);

CREATE TABLE scheduler_exclusions (
    telegram_id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL
);

CREATE TABLE knowledge_job_state (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    job_id TEXT NOT NULL,
    status TEXT NOT NULL CHECK (
        status IN (
            'queued', 'running', 'cancel_requested', 'completed',
            'completed_with_errors', 'cancelled', 'interrupted', 'failed'
        )
    ),
    stage TEXT NOT NULL CHECK (
        stage IN ('queued', 'import', 'hashtags', 'analysis', 'apply', 'completed')
    ),
    started_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    error_category TEXT,
    cancellation_requested INTEGER NOT NULL DEFAULT 0 CHECK (
        cancellation_requested IN (0, 1)
    ),
    imported_files INTEGER NOT NULL DEFAULT 0 CHECK (imported_files >= 0),
    excluded_files INTEGER NOT NULL DEFAULT 0 CHECK (excluded_files >= 0),
    error_files INTEGER NOT NULL DEFAULT 0 CHECK (error_files >= 0),
    remaining_files INTEGER NOT NULL DEFAULT 0 CHECK (remaining_files >= 0),
    new_posts INTEGER NOT NULL DEFAULT 0 CHECK (new_posts >= 0),
    sources_processed INTEGER NOT NULL DEFAULT 0 CHECK (sources_processed >= 0),
    source_errors INTEGER NOT NULL DEFAULT 0 CHECK (source_errors >= 0),
    suggestions INTEGER NOT NULL DEFAULT 0 CHECK (suggestions >= 0),
    applied_assignments INTEGER NOT NULL DEFAULT 0 CHECK (applied_assignments >= 0)
);

CREATE TABLE scheduler_check_times (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    last_full_check_at TEXT,
    last_new_data_at TEXT
);

INSERT OR IGNORE INTO scheduler_check_times (id) VALUES (1);

CREATE TABLE scheduler_source_checks (
    telegram_id TEXT PRIMARY KEY
        REFERENCES sources (telegram_id) ON DELETE CASCADE,
    last_checked_at TEXT NOT NULL
);

CREATE TABLE knowledge_job_sources (
    source_telegram_id TEXT NOT NULL
        REFERENCES sources (telegram_id) ON DELETE CASCADE,
    tagging_run_id INTEGER REFERENCES tagging_runs(id) ON DELETE SET NULL,
    new_posts INTEGER NOT NULL DEFAULT 0 CHECK (new_posts >= 0),
    suggestions INTEGER NOT NULL DEFAULT 0 CHECK (suggestions >= 0),
    applied_assignments INTEGER NOT NULL DEFAULT 0 CHECK (
        applied_assignments >= 0
    ),
    error_category TEXT,
    PRIMARY KEY (source_telegram_id)
);
