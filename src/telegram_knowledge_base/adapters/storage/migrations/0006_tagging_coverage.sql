ALTER TABLE tagging_runs
ADD COLUMN minimum_suggestion_coverage REAL NOT NULL DEFAULT 0.05
CHECK (minimum_suggestion_coverage >= 0 AND minimum_suggestion_coverage <= 1);
