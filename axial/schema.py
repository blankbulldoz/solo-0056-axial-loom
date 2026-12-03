DDL = """
CREATE TABLE IF NOT EXISTS signals (
    id TEXT PRIMARY KEY, asset TEXT NOT NULL, channel TEXT NOT NULL,
    observed INTEGER NOT NULL, available INTEGER NOT NULL, value REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS signal_time ON signals(asset, channel, observed DESC, available DESC, id DESC);
CREATE TABLE IF NOT EXISTS labels (
    id TEXT PRIMARY KEY, asset TEXT NOT NULL, tick INTEGER NOT NULL,
    available INTEGER NOT NULL, value INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS label_time ON labels(asset, tick, available DESC, id DESC);
CREATE TABLE IF NOT EXISTS artifacts (
    kind TEXT NOT NULL, id TEXT NOT NULL, document TEXT NOT NULL,
    PRIMARY KEY(kind, id)
);
CREATE TABLE IF NOT EXISTS releases (
    lane TEXT NOT NULL, epoch INTEGER NOT NULL, model TEXT NOT NULL, restored_from INTEGER,
    PRIMARY KEY(lane, epoch)
);
CREATE TABLE IF NOT EXISTS handoff_trust (
    source_id TEXT NOT NULL, key_id TEXT NOT NULL, secret TEXT NOT NULL,
    label TEXT NOT NULL DEFAULT '', trusted_at INTEGER NOT NULL,
    PRIMARY KEY(source_id, key_id)
);
CREATE TABLE IF NOT EXISTS handoff_keys (
    source_id TEXT PRIMARY KEY, key_id TEXT NOT NULL, secret TEXT NOT NULL, created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS handoff_exports (
    package_id TEXT PRIMARY KEY, source_id TEXT NOT NULL, key_id TEXT,
    model_id TEXT NOT NULL, contract_id TEXT NOT NULL, created_at INTEGER NOT NULL, raw TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS handoff_imports (
    attempt_id TEXT PRIMARY KEY, package_id TEXT, source_id TEXT, key_id TEXT,
    model_id TEXT, contract_id TEXT, outcome TEXT NOT NULL, source_verified INTEGER NOT NULL,
    checks TEXT NOT NULL, reason TEXT, received_at INTEGER NOT NULL, raw TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS handoff_imports_model ON handoff_imports(model_id, received_at);
CREATE TABLE IF NOT EXISTS handoff_candidates (
    model_id TEXT PRIMARY KEY, contract_id TEXT NOT NULL, package_id TEXT NOT NULL,
    source_id TEXT, key_id TEXT, source_verified INTEGER NOT NULL, checks TEXT NOT NULL,
    import_count INTEGER NOT NULL DEFAULT 1,
    first_received_at INTEGER NOT NULL, last_received_at INTEGER NOT NULL
);
"""
