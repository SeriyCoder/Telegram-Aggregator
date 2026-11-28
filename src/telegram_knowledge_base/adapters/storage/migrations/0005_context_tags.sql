ALTER TABLE tags ADD COLUMN hidden INTEGER NOT NULL DEFAULT 0 CHECK (hidden IN (0, 1));
ALTER TABLE tags ADD COLUMN updated_at TEXT NOT NULL DEFAULT '';
UPDATE tags
SET updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now');

CREATE TABLE tag_aliases (
    id INTEGER PRIMARY KEY,
    tag_id INTEGER NOT NULL REFERENCES tags (id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    key TEXT NOT NULL UNIQUE
);

CREATE INDEX tag_aliases_tag_id_idx ON tag_aliases (tag_id);

INSERT INTO tag_aliases (tag_id, name, key)
SELECT id, name, key FROM tags;

CREATE TABLE tag_suggestions (
    id INTEGER PRIMARY KEY,
    source_id INTEGER NOT NULL REFERENCES sources (id) ON DELETE CASCADE,
    run_id INTEGER,
    name TEXT NOT NULL,
    key TEXT NOT NULL,
    score REAL NOT NULL CHECK (score >= 0 AND score <= 1),
    occurrences INTEGER NOT NULL CHECK (occurrences >= 0),
    evidence TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'approved', 'merged', 'rejected')),
    tag_id INTEGER REFERENCES tags (id) ON DELETE SET NULL,
    created_at TEXT NOT NULL,
    resolved_at TEXT,
    UNIQUE (source_id, key)
);

CREATE INDEX tag_suggestions_status_idx
ON tag_suggestions (status, source_id, score DESC);

CREATE TABLE tagging_runs (
    id INTEGER PRIMARY KEY,
    source_id INTEGER NOT NULL REFERENCES sources (id) ON DELETE CASCADE,
    engine_version TEXT NOT NULL,
    minimum_confidence REAL NOT NULL
        CHECK (minimum_confidence >= 0 AND minimum_confidence <= 1),
    suggestions_count INTEGER NOT NULL DEFAULT 0 CHECK (suggestions_count >= 0),
    assignments_count INTEGER NOT NULL DEFAULT 0 CHECK (assignments_count >= 0),
    status TEXT NOT NULL DEFAULT 'preview'
        CHECK (status IN ('preview', 'applied')),
    created_at TEXT NOT NULL,
    applied_at TEXT
);

CREATE INDEX tagging_runs_source_created_idx
ON tagging_runs (source_id, created_at DESC);

CREATE TABLE tag_assignment_previews (
    run_id INTEGER NOT NULL REFERENCES tagging_runs (id) ON DELETE CASCADE,
    source_id INTEGER NOT NULL,
    message_id INTEGER NOT NULL,
    tag_id INTEGER NOT NULL REFERENCES tags (id) ON DELETE CASCADE,
    confidence REAL NOT NULL CHECK (confidence >= 0 AND confidence <= 1),
    applied_at TEXT,
    PRIMARY KEY (run_id, source_id, message_id, tag_id),
    FOREIGN KEY (source_id, message_id)
        REFERENCES posts (source_id, message_id) ON DELETE CASCADE
);

CREATE TABLE tag_assignments (
    source_id INTEGER NOT NULL,
    message_id INTEGER NOT NULL,
    tag_id INTEGER NOT NULL REFERENCES tags (id) ON DELETE CASCADE,
    origin TEXT NOT NULL CHECK (origin IN ('manual', 'context')),
    confidence REAL CHECK (
        confidence IS NULL OR (confidence >= 0 AND confidence <= 1)
    ),
    run_id INTEGER REFERENCES tagging_runs (id) ON DELETE SET NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (source_id, message_id, tag_id, origin),
    FOREIGN KEY (source_id, message_id)
        REFERENCES posts (source_id, message_id) ON DELETE CASCADE
);

CREATE INDEX tag_assignments_tag_id_idx
ON tag_assignments (tag_id, origin);

INSERT INTO tag_assignments (
    source_id, message_id, tag_id, origin, confidence, run_id, created_at
)
SELECT
    source_id,
    message_id,
    tag_id,
    'manual',
    NULL,
    NULL,
    strftime('%Y-%m-%dT%H:%M:%SZ', 'now')
FROM manual_post_tags;

CREATE TABLE tag_review_overrides (
    source_id INTEGER NOT NULL,
    message_id INTEGER NOT NULL,
    tag_id INTEGER NOT NULL REFERENCES tags (id) ON DELETE CASCADE,
    blocked INTEGER NOT NULL DEFAULT 1 CHECK (blocked IN (0, 1)),
    created_at TEXT NOT NULL,
    PRIMARY KEY (source_id, message_id, tag_id),
    FOREIGN KEY (source_id, message_id)
        REFERENCES posts (source_id, message_id) ON DELETE CASCADE
);

DROP TABLE manual_post_tags;
