import os
from dotenv import load_dotenv, find_dotenv
from sqlmodel import create_engine, SQLModel, Session as DBSession
from sqlalchemy import event, text
from sqlalchemy.exc import OperationalError

load_dotenv(find_dotenv())

DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///tpauth.db")

engine = create_engine(DATABASE_URL, echo=False, connect_args={"check_same_thread": False})


@event.listens_for(engine, "connect")
def _enable_sqlite_foreign_keys(dbapi_connection, _connection_record):
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.close()


def init_db():
    SQLModel.metadata.create_all(engine)
    with engine.connect() as conn:
        conn.execute(text("PRAGMA journal_mode=WAL"))
        conn.commit()
        for sql in [
            "ALTER TABLE users ADD COLUMN is_admin BOOLEAN NOT NULL DEFAULT 0",
            "ALTER TABLE users ADD COLUMN password_hash TEXT",
            "ALTER TABLE users ADD COLUMN totp_secret TEXT",
            "ALTER TABLE sessions ADD COLUMN totp_verified BOOLEAN NOT NULL DEFAULT 1",
            "ALTER TABLE sessions ADD COLUMN auth_method TEXT NOT NULL DEFAULT 'passkey'",
            "ALTER TABLE sessions ADD COLUMN device_info TEXT",
            "ALTER TABLE sessions ADD COLUMN location TEXT",
            "ALTER TABLE sessions ADD COLUMN client_type TEXT NOT NULL DEFAULT 'web'",
            "ALTER TABLE sessions ADD COLUMN remember BOOLEAN NOT NULL DEFAULT 0",
            "ALTER TABLE sessions ADD COLUMN last_seen_at DATETIME",
            "ALTER TABLE sessions ADD COLUMN last_ip TEXT",
            "ALTER TABLE sessions ADD COLUMN approved_by TEXT",
            "ALTER TABLE users ADD COLUMN failures_reviewed_at DATETIME",
            "ALTER TABLE users ADD COLUMN language TEXT",
            "ALTER TABLE sessions ADD COLUMN name TEXT",
            "ALTER TABLE sessions ADD COLUMN kind TEXT",
            "ALTER TABLE passkey_credentials ADD COLUMN rp_id TEXT",
            "ALTER TABLE passkey_credentials ADD COLUMN sign_count INTEGER NOT NULL DEFAULT 0",
            "ALTER TABLE sessions ADD COLUMN reauth_at DATETIME",
            "ALTER TABLE sessions ADD COLUMN pending_enrollment BOOLEAN NOT NULL DEFAULT 0",
            "ALTER TABLE users ADD COLUMN password_failures INTEGER NOT NULL DEFAULT 0",
            "ALTER TABLE users ADD COLUMN code_failures INTEGER NOT NULL DEFAULT 0",
            "ALTER TABLE users ADD COLUMN last_failure_at DATETIME",
            "ALTER TABLE users ADD COLUMN locked_until DATETIME",
        ]:
            try:
                conn.execute(text(sql))
                conn.commit()
            except OperationalError as e:
                if "duplicate column name" not in str(e).lower():
                    raise
        _hash_plain_session_tokens(conn)
        _seal_plain_totp_secrets(conn)


def _seal_plain_totp_secrets(conn) -> None:
    """Two-step verification secrets stored before they were encrypted: encrypted now."""
    from secrets_box import is_sealed, seal

    rows = conn.execute(text("SELECT id, totp_secret FROM users WHERE totp_secret IS NOT NULL")).fetchall()
    plain = [(row_id, secret) for row_id, secret in rows if not is_sealed(secret)]
    for row_id, secret in plain:
        conn.execute(text("UPDATE users SET totp_secret = :s WHERE id = :id"), {"s": seal(secret), "id": row_id})
    if plain:
        conn.commit()


def _hash_plain_session_tokens(conn) -> None:
    """Sessions made before tokens were hashed kept the token itself (32 hex characters): stored as
    its hash from now on, so nobody is signed out and the database holds no usable token."""
    from security import hash_token

    rows = conn.execute(text("SELECT id, session_id FROM sessions WHERE length(session_id) = 32")).fetchall()
    for row_id, token in rows:
        conn.execute(text("UPDATE sessions SET session_id = :h WHERE id = :id"), {"h": hash_token(token), "id": row_id})
    if rows:
        conn.commit()


def get_session():
    with DBSession(engine) as session:
        yield session
