"""Temporary (demo) accounts: users.expires_at holds when a demo account may be wiped.
Real accounts leave it empty. The partial index serves the cleanup that finds expired
demo accounts, and stays empty in the main database, where every account is real.
"""

VERSION = 2


def up(conn):
    conn.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS expires_at TIMESTAMPTZ")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_users_expires_at ON users(expires_at) WHERE expires_at IS NOT NULL")
