CREATE TABLE saved_collections (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    criteria_json TEXT NOT NULL,
    parent_id INTEGER REFERENCES saved_collections (id) ON DELETE RESTRICT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    refreshed_at TEXT
);

CREATE INDEX saved_collections_parent_idx
ON saved_collections (parent_id, id);

CREATE TABLE saved_collection_items (
    collection_id INTEGER NOT NULL
        REFERENCES saved_collections (id) ON DELETE CASCADE,
    source_id INTEGER NOT NULL,
    message_id INTEGER NOT NULL,
    PRIMARY KEY (collection_id, source_id, message_id),
    FOREIGN KEY (source_id, message_id)
        REFERENCES posts (source_id, message_id) ON DELETE CASCADE
);

CREATE INDEX saved_collection_items_post_idx
ON saved_collection_items (source_id, message_id, collection_id);

CREATE TABLE collection_tags (
    id INTEGER PRIMARY KEY,
    collection_id INTEGER NOT NULL
        REFERENCES saved_collections (id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    key TEXT NOT NULL,
    UNIQUE (collection_id, key),
    UNIQUE (id, collection_id)
);

CREATE TABLE collection_tag_assignments (
    collection_id INTEGER NOT NULL,
    tag_id INTEGER NOT NULL,
    source_id INTEGER NOT NULL,
    message_id INTEGER NOT NULL,
    PRIMARY KEY (collection_id, source_id, message_id, tag_id),
    FOREIGN KEY (tag_id, collection_id)
        REFERENCES collection_tags (id, collection_id) ON DELETE CASCADE,
    FOREIGN KEY (source_id, message_id)
        REFERENCES posts (source_id, message_id) ON DELETE CASCADE
);

CREATE INDEX collection_tag_assignments_lookup_idx
ON collection_tag_assignments (collection_id, tag_id, source_id, message_id);

CREATE TABLE pins (
    source_id INTEGER NOT NULL,
    message_id INTEGER NOT NULL,
    expires_at TEXT,
    created_at TEXT NOT NULL,
    PRIMARY KEY (source_id, message_id),
    FOREIGN KEY (source_id, message_id)
        REFERENCES posts (source_id, message_id) ON DELETE CASCADE
);

CREATE INDEX pins_expiration_idx ON pins (expires_at, source_id);
