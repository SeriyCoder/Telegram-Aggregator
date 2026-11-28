ALTER TABLE tagging_runs
ADD COLUMN analysis_target TEXT NOT NULL DEFAULT 'combined'
CHECK (analysis_target IN ('combined', 'suggestions', 'assignments'));
