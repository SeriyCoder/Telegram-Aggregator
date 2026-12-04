CREATE VIRTUAL TABLE IF NOT EXISTS posts_trigram USING fts5(
    text,
    content = 'posts',
    content_rowid = 'rowid',
    tokenize = 'trigram remove_diacritics 1'
);

CREATE TRIGGER IF NOT EXISTS posts_trigram_after_insert
AFTER INSERT ON posts
BEGIN
    INSERT INTO posts_trigram (rowid, text) VALUES (new.rowid, new.text);
END;

CREATE TRIGGER IF NOT EXISTS posts_trigram_after_delete
AFTER DELETE ON posts
BEGIN
    INSERT INTO posts_trigram (posts_trigram, rowid, text)
    VALUES ('delete', old.rowid, old.text);
END;

CREATE TRIGGER IF NOT EXISTS posts_trigram_after_update
AFTER UPDATE OF text ON posts
BEGIN
    INSERT INTO posts_trigram (posts_trigram, rowid, text)
    VALUES ('delete', old.rowid, old.text);
    INSERT INTO posts_trigram (rowid, text) VALUES (new.rowid, new.text);
END;

INSERT INTO posts_trigram (posts_trigram) VALUES ('rebuild');
