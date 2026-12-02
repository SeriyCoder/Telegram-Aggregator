ALTER TABLE knowledge_job_state
ADD COLUMN total_bytes INTEGER NOT NULL DEFAULT 0 CHECK (total_bytes >= 0);

ALTER TABLE knowledge_job_state
ADD COLUMN completed_bytes INTEGER NOT NULL DEFAULT 0 CHECK (completed_bytes >= 0);

ALTER TABLE knowledge_job_state
ADD COLUMN total_files INTEGER NOT NULL DEFAULT 0 CHECK (total_files >= 0);

ALTER TABLE knowledge_job_state
ADD COLUMN completed_files INTEGER NOT NULL DEFAULT 0 CHECK (completed_files >= 0);

ALTER TABLE knowledge_job_state
ADD COLUMN origin TEXT NOT NULL DEFAULT 'manual' CHECK (
    origin IN ('manual', 'scheduled')
);
