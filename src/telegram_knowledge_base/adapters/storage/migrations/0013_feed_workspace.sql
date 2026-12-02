CREATE TABLE feed_preferences (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    last_filter_json TEXT NOT NULL DEFAULT '{}',
    undo_stack_json TEXT NOT NULL DEFAULT '[]',
    redo_stack_json TEXT NOT NULL DEFAULT '[]'
);

INSERT INTO feed_preferences (id) VALUES (1);

CREATE TABLE saved_feed_filters (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    name_key TEXT NOT NULL UNIQUE,
    criteria_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE feed_tag_suppressions (
    source_id INTEGER NOT NULL,
    message_id INTEGER NOT NULL,
    tag_id INTEGER NOT NULL REFERENCES tags (id) ON DELETE CASCADE,
    PRIMARY KEY (source_id, message_id, tag_id),
    FOREIGN KEY (source_id, message_id)
        REFERENCES posts (source_id, message_id) ON DELETE CASCADE
);
