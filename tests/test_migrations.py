"""Migrations must keep existing data.

On SQLite, Alembic's batch mode rebuilds a table and DROPs the old one; with
foreign keys enforced that DROP cascades. On 2026-11-28 upgrading to the
follow-ups revision rebuilt `users` and emptied `scans` and `uploads` in a
real database. Every other test migrates an empty database, so this one
fills it first.
"""

import sqlite3

import pytest
from flask_migrate import upgrade

from phytoscan.factory import MIGRATIONS_DIR

FILLED_AT = "fd8b8d4950e6"        # notes: the schema before fields and follow-ups


@pytest.fixture
def filled_db(make_app, tmp_path):
    path = tmp_path / "filled.db"
    app = make_app(SQLALCHEMY_DATABASE_URI="sqlite:///" + str(path).replace("\\", "/"), AUTO_MIGRATE=False)
    with app.app_context():
        upgrade(directory=MIGRATIONS_DIR, revision=FILLED_AT)
    c = sqlite3.connect(path)
    c.executescript("""
        INSERT INTO users (id, email, password_hash, display_name, role, role_status, is_admin,
                           is_moderator, mfa_enabled, created_at, default_visibility)
        VALUES (1, 'kept@example.com', 'x', 'Kept', 'farmer', 'none', 0, 0, 0, '2026-11-27 00:00:00', 'private');
        INSERT INTO uploads (id, user_id, sha256, filename, original_name, filepath, file_size_kb, mime_type, uploaded_at, photo_key)
        VALUES (1, 1, 'abc', 'a.jpg', 'a.jpg', '', 1.0, 'image/jpeg', '2026-11-27 00:00:00', '1/a.jpg');
        INSERT INTO scans (id, user_id, upload_id, crop, disease_id, disease_name, confidence, affected_area,
                           severity, model_source, scanned_at, visibility)
        VALUES (1, 1, 1, 'rice', 'tungro', 'Rice Tungro Disease', 90, 10, 'High', 'vgg16', '2026-11-27 00:00:00', 'public');
        INSERT INTO notes (id, scan_id, author_id, body, visibility, created_at)
        VALUES (1, 1, 1, 'still here', 'public', '2026-11-27 00:00:00');
    """)
    c.commit()
    c.close()
    return app, path


def test_upgrading_a_filled_database_keeps_every_row(filled_db):
    app, path = filled_db
    with app.app_context():
        upgrade(directory=MIGRATIONS_DIR)                       # to head
    c = sqlite3.connect(path)
    counts = {t: c.execute(f"select count(*) from {t}").fetchone()[0]
              for t in ("users", "uploads", "scans", "notes")}
    assert counts == {"users": 1, "uploads": 1, "scans": 1, "notes": 1}
    assert c.execute("PRAGMA foreign_key_check").fetchall() == []
    assert c.execute("select session_version, language from users").fetchone() == (0, "en")
    c.close()


def test_foreign_keys_are_enforced_again_after_migrating(filled_db):
    app, _ = filled_db
    with app.app_context():
        upgrade(directory=MIGRATIONS_DIR)
        from phytoscan.database.models import db
        with db.engine.connect() as conn:
            assert conn.exec_driver_sql("PRAGMA foreign_keys").scalar() == 1
