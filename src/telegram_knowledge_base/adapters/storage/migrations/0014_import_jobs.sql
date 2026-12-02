CREATE TABLE import_job_state (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    job_id TEXT NOT NULL,
    status TEXT NOT NULL CHECK (
        status IN (
            'queued',
            'running',
            'cancel_requested',
            'completed',
            'completed_with_errors',
            'cancelled',
            'interrupted',
            'failed'
        )
    ),
    started_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    error_category TEXT CHECK (
        error_category IS NULL OR error_category IN (
            'file_errors',
            'unexpected_error',
            'worker_start_failed'
        )
    ),
    total_bytes INTEGER NOT NULL DEFAULT 0 CHECK (total_bytes >= 0),
    completed_bytes INTEGER NOT NULL DEFAULT 0 CHECK (
        completed_bytes >= 0 AND completed_bytes <= total_bytes
    ),
    total_files INTEGER NOT NULL DEFAULT 0 CHECK (total_files >= 0),
    completed_files INTEGER NOT NULL DEFAULT 0 CHECK (
        completed_files >= 0 AND completed_files <= total_files
    ),
    imported_files INTEGER NOT NULL DEFAULT 0 CHECK (imported_files >= 0),
    duplicate_files INTEGER NOT NULL DEFAULT 0 CHECK (duplicate_files >= 0),
    disabled_files INTEGER NOT NULL DEFAULT 0 CHECK (disabled_files >= 0),
    error_files INTEGER NOT NULL DEFAULT 0 CHECK (error_files >= 0),
    remaining_files INTEGER NOT NULL DEFAULT 0 CHECK (remaining_files >= 0)
);
