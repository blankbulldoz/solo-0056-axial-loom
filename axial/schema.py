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
CREATE TABLE IF NOT EXISTS migrations (
    lane TEXT NOT NULL, asset TEXT NOT NULL, generation INTEGER NOT NULL,
    contract TEXT NOT NULL, release_epoch INTEGER NOT NULL, withdrawn_epoch INTEGER,
    PRIMARY KEY(lane, asset, generation)
);
CREATE INDEX IF NOT EXISTS migration_active ON migrations(lane, asset, generation);
"""
