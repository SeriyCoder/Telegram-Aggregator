ALTER TABLE tags ADD COLUMN definition TEXT NOT NULL DEFAULT '';
ALTER TABLE tags ADD COLUMN verified INTEGER NOT NULL DEFAULT 0
    CHECK (verified IN (0, 1));

CREATE TABLE tag_groups (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    key TEXT NOT NULL UNIQUE
);

CREATE TABLE tag_group_members (
    tag_id INTEGER NOT NULL REFERENCES tags (id) ON DELETE CASCADE,
    group_id INTEGER NOT NULL REFERENCES tag_groups (id) ON DELETE CASCADE,
    PRIMARY KEY (tag_id, group_id)
);

CREATE INDEX tag_group_members_group_idx ON tag_group_members (group_id, tag_id);

CREATE TABLE tag_examples (
    id INTEGER PRIMARY KEY,
    tag_id INTEGER NOT NULL REFERENCES tags (id) ON DELETE CASCADE,
    source_id INTEGER NOT NULL,
    message_id INTEGER NOT NULL,
    fragment_start INTEGER NOT NULL CHECK (fragment_start >= 0),
    fragment_end INTEGER NOT NULL CHECK (fragment_end > fragment_start),
    created_at TEXT NOT NULL,
    UNIQUE (tag_id, source_id, message_id, fragment_start, fragment_end),
    FOREIGN KEY (source_id, message_id)
        REFERENCES posts (source_id, message_id) ON DELETE CASCADE
);

CREATE INDEX tag_examples_tag_idx ON tag_examples (tag_id, id);

ALTER TABLE tagging_runs ADD COLUMN assignment_scope TEXT NOT NULL DEFAULT 'all'
    CHECK (assignment_scope IN ('untagged', 'lt2', 'lt3', 'all'));

DROP INDEX tag_suggestions_status_idx;
ALTER TABLE tag_suggestions RENAME TO tag_suggestions_v9;

CREATE TABLE tag_suggestions (
    id INTEGER PRIMARY KEY,
    source_id INTEGER REFERENCES sources (id) ON DELETE CASCADE,
    run_id INTEGER REFERENCES tagging_runs (id) ON DELETE SET NULL,
    name TEXT NOT NULL,
    key TEXT NOT NULL,
    score REAL NOT NULL CHECK (score >= 0 AND score <= 1),
    occurrences INTEGER NOT NULL CHECK (occurrences >= 0),
    evidence TEXT NOT NULL DEFAULT '[]',
    evidence_complete INTEGER NOT NULL DEFAULT 0
        CHECK (evidence_complete IN (0, 1)),
    origin TEXT NOT NULL DEFAULT 'local'
        CHECK (origin IN ('local', 'imported')),
    definition TEXT NOT NULL DEFAULT '',
    aliases_json TEXT NOT NULL DEFAULT '[]',
    groups_json TEXT NOT NULL DEFAULT '[]',
    stale INTEGER NOT NULL DEFAULT 0 CHECK (stale IN (0, 1)),
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'approved', 'merged', 'rejected')),
    tag_id INTEGER REFERENCES tags (id) ON DELETE SET NULL,
    created_at TEXT NOT NULL,
    resolved_at TEXT,
    UNIQUE (source_id, key)
);

INSERT INTO tag_suggestions (
    id, source_id, run_id, name, key, score, occurrences, evidence,
    evidence_complete, origin, stale, status, tag_id, created_at, resolved_at
)
SELECT
    id, source_id, run_id, name, key, score, occurrences, evidence,
    0, 'local', 0, status, tag_id, created_at, resolved_at
FROM tag_suggestions_v9;

DROP TABLE tag_suggestions_v9;

CREATE UNIQUE INDEX tag_suggestions_global_key_idx
ON tag_suggestions (key) WHERE source_id IS NULL;

CREATE INDEX tag_suggestions_status_idx
ON tag_suggestions (status, source_id, score DESC);

CREATE TABLE tag_suggestion_examples (
    suggestion_id INTEGER NOT NULL REFERENCES tag_suggestions (id) ON DELETE CASCADE,
    source_id INTEGER NOT NULL,
    message_id INTEGER NOT NULL,
    fragment_start INTEGER NOT NULL CHECK (fragment_start >= 0),
    fragment_end INTEGER NOT NULL CHECK (fragment_end > fragment_start),
    PRIMARY KEY (suggestion_id, source_id, message_id, fragment_start, fragment_end),
    FOREIGN KEY (source_id, message_id)
        REFERENCES posts (source_id, message_id) ON DELETE CASCADE
);

CREATE TABLE tag_suggestion_evidence_spans (
    suggestion_id INTEGER NOT NULL REFERENCES tag_suggestions (id) ON DELETE CASCADE,
    source_id INTEGER NOT NULL,
    message_id INTEGER NOT NULL,
    fragment_start INTEGER NOT NULL CHECK (fragment_start >= 0),
    fragment_end INTEGER NOT NULL CHECK (fragment_end > fragment_start),
    PRIMARY KEY (suggestion_id, source_id, message_id, fragment_start, fragment_end),
    FOREIGN KEY (source_id, message_id)
        REFERENCES posts (source_id, message_id) ON DELETE CASCADE
);

CREATE TABLE tag_evidence_reviews (
    suggestion_id INTEGER NOT NULL REFERENCES tag_suggestions (id) ON DELETE CASCADE,
    source_id INTEGER NOT NULL,
    message_id INTEGER NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('correct', 'incorrect')),
    updated_at TEXT NOT NULL,
    PRIMARY KEY (suggestion_id, source_id, message_id),
    FOREIGN KEY (source_id, message_id)
        REFERENCES posts (source_id, message_id) ON DELETE CASCADE
);
