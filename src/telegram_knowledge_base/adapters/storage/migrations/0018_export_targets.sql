CREATE TABLE export_targets (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL CHECK (length(trim(name)) > 0),
    username TEXT CHECK (username IS NULL OR length(trim(username)) > 0)
);

CREATE INDEX export_targets_username_idx
ON export_targets (username COLLATE NOCASE);
