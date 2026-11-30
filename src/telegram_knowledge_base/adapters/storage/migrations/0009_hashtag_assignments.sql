CREATE TABLE tag_assignments_new (
    source_id INTEGER NOT NULL,
    message_id INTEGER NOT NULL,
    tag_id INTEGER NOT NULL REFERENCES tags (id) ON DELETE CASCADE,
    origin TEXT NOT NULL CHECK (origin IN ('manual', 'context', 'hashtag')),
    confidence REAL CHECK (
        confidence IS NULL OR (confidence >= 0 AND confidence <= 1)
    ),
    run_id INTEGER REFERENCES tagging_runs (id) ON DELETE SET NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (source_id, message_id, tag_id, origin),
    FOREIGN KEY (source_id, message_id)
        REFERENCES posts (source_id, message_id) ON DELETE CASCADE
);

INSERT INTO tag_assignments_new (
    source_id, message_id, tag_id, origin, confidence, run_id, created_at
)
SELECT source_id, message_id, tag_id, origin, confidence, run_id, created_at
FROM tag_assignments;

DROP TABLE tag_assignments;
ALTER TABLE tag_assignments_new RENAME TO tag_assignments;

CREATE INDEX tag_assignments_tag_id_idx
ON tag_assignments (tag_id, origin);

CREATE TABLE hashtag_blocks (
    source_id INTEGER NOT NULL,
    message_id INTEGER NOT NULL,
    normalized_hashtag TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (source_id, message_id, normalized_hashtag),
    FOREIGN KEY (source_id, message_id)
        REFERENCES posts (source_id, message_id) ON DELETE CASCADE
);
