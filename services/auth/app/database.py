import os
from dotenv import load_dotenv, find_dotenv
from sqlmodel import create_engine, SQLModel, Session as DBSession
from sqlalchemy import text

load_dotenv(find_dotenv())

DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///tpauth.db")

engine = create_engine(DATABASE_URL, echo=False, connect_args={"check_same_thread": False})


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
        ]:
            try:
                conn.execute(text(sql))
                conn.commit()
            except Exception:
                pass


def get_session():
    with DBSession(engine) as session:
        yield session
