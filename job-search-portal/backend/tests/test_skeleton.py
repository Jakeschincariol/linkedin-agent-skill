import os
import tempfile

from app import database


def test_database_schema_has_application_entities():
    original = database.DATABASE_PATH
    try:
        with tempfile.TemporaryDirectory() as directory:
            database.DATABASE_PATH = os.path.join(directory, "test.sqlite3")
            database.initialize_database()
            connection = database.connect()
            try:
                tables = {
                    row["name"]
                    for row in connection.execute(
                        "SELECT name FROM sqlite_master WHERE type='table'"
                    )
                }
            finally:
                connection.close()
            assert {"jobs", "resumes", "tailoring", "settings", "activity_events", "llm_call_log"} <= tables
    finally:
        database.DATABASE_PATH = original


def test_profile_defaults_are_safe():
    from app.schemas import Profile

    profile = Profile()
    assert profile.years_experience == 0
    assert profile.target_roles == []
