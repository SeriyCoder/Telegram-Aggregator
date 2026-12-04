ALTER TABLE bookmarks ADD COLUMN expires_at TEXT;

CREATE INDEX bookmarks_expiration_idx ON bookmarks (expires_at, source_id);

INSERT OR IGNORE INTO bookmarks (source_id, message_id, created_at, expires_at)
SELECT source_id, message_id, created_at, expires_at FROM pins;
