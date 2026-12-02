CREATE TABLE ops_team_consilium_diagnosis (
    team_run_id VARCHAR(36) NOT NULL PRIMARY KEY,
    attempt_id VARCHAR(36) NOT NULL,
    target_unit VARCHAR(128) NOT NULL,
    remote_run_id VARCHAR(32),
    state VARCHAR(24) NOT NULL,
    started_at TIMESTAMP(3) NOT NULL,
    updated_at TIMESTAMP(3) NOT NULL,
    audit_json TEXT
);
