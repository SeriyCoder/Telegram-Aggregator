CREATE TABLE tag_taxonomy_nodes (
    id INTEGER PRIMARY KEY,
    level INTEGER NOT NULL CHECK (level IN (1, 2, 3)),
    parent_id INTEGER REFERENCES tag_taxonomy_nodes (id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    key TEXT NOT NULL,
    definition TEXT NOT NULL DEFAULT '',
    tag_id INTEGER REFERENCES tags (id) ON DELETE CASCADE,
    CHECK (
        (level = 1 AND parent_id IS NULL AND tag_id IS NULL)
        OR (level = 2 AND parent_id IS NOT NULL AND tag_id IS NULL)
        OR (level = 3 AND parent_id IS NOT NULL AND tag_id IS NOT NULL)
    )
);

CREATE UNIQUE INDEX tag_taxonomy_nodes_parent_key_idx
ON tag_taxonomy_nodes (ifnull(parent_id, 0), key);
CREATE UNIQUE INDEX tag_taxonomy_nodes_tag_id_idx
ON tag_taxonomy_nodes (tag_id) WHERE tag_id IS NOT NULL;
CREATE INDEX tag_taxonomy_nodes_parent_idx
ON tag_taxonomy_nodes (parent_id, level, key);

CREATE TABLE tag_dictionary_rules (
    id INTEGER PRIMARY KEY,
    tag_id INTEGER NOT NULL REFERENCES tags (id) ON DELETE CASCADE,
    stem TEXT NOT NULL,
    strength TEXT NOT NULL CHECK (strength IN ('strong', 'weak')),
    weight INTEGER NOT NULL CHECK (weight IN (1, 3)),
    match TEXT NOT NULL CHECK (match IN ('word_start', 'whole_word')),
    UNIQUE (tag_id, stem)
);

CREATE TABLE dictionary_tag_runs (
    id INTEGER PRIMARY KEY,
    threshold INTEGER NOT NULL CHECK (threshold IN (3, 4)),
    source_ids TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'preview'
        CHECK (status IN ('preview', 'applied')),
    created_at TEXT NOT NULL,
    applied_at TEXT
);

CREATE TABLE dictionary_tag_previews (
    run_id INTEGER NOT NULL REFERENCES dictionary_tag_runs (id) ON DELETE CASCADE,
    source_id INTEGER NOT NULL,
    message_id INTEGER NOT NULL,
    tag_id INTEGER NOT NULL REFERENCES tags (id) ON DELETE CASCADE,
    score INTEGER NOT NULL CHECK (score > 0),
    matched_terms TEXT NOT NULL,
    applied_at TEXT,
    PRIMARY KEY (run_id, source_id, message_id, tag_id),
    FOREIGN KEY (source_id, message_id)
        REFERENCES posts (source_id, message_id) ON DELETE CASCADE
);

CREATE TABLE tag_assignments_new (
    source_id INTEGER NOT NULL,
    message_id INTEGER NOT NULL,
    tag_id INTEGER NOT NULL REFERENCES tags (id) ON DELETE CASCADE,
    origin TEXT NOT NULL
        CHECK (origin IN ('manual', 'context', 'hashtag', 'dictionary')),
    confidence REAL CHECK (
        confidence IS NULL OR (confidence >= 0 AND confidence <= 1)
    ),
    run_id INTEGER REFERENCES tagging_runs (id) ON DELETE SET NULL,
    dictionary_run_id INTEGER REFERENCES dictionary_tag_runs (id)
        ON DELETE SET NULL,
    created_at TEXT NOT NULL,
    CHECK (
        (origin = 'dictionary' AND run_id IS NULL AND dictionary_run_id IS NOT NULL)
        OR (origin != 'dictionary' AND dictionary_run_id IS NULL)
    ),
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
CREATE INDEX tag_assignments_dictionary_run_idx
ON tag_assignments (dictionary_run_id);
