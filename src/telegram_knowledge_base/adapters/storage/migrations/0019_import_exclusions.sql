CREATE TABLE import_exclusions (
    telegram_id TEXT PRIMARY KEY NOT NULL,
    title TEXT NOT NULL
);

ALTER TABLE import_job_state
ADD COLUMN excluded_files INTEGER NOT NULL DEFAULT 0
CHECK (excluded_files >= 0);
