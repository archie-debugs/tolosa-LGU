import os
import sys
from pathlib import Path
from dotenv import load_dotenv
from sqlalchemy import create_engine, event
from sqlalchemy.orm import declarative_base, sessionmaker

PROJECT_ROOT = Path(__file__).resolve().parents[2]
load_dotenv(dotenv_path=PROJECT_ROOT / ".env", override=False)

# Require an explicit DATABASE_URL so the real application cannot silently fall back
# to SQLite. Tests may still set DATABASE_URL to sqlite:// for isolated coverage.
DATABASE_URL = os.getenv("DATABASE_URL")
if not DATABASE_URL:
    raise RuntimeError(
        "DATABASE_URL is required. PostgreSQL is the authoritative application database; "
        "SQLite is not an allowed silent fallback in production."
    )

engine_kwargs = {}
if DATABASE_URL.startswith("sqlite://"):
    engine_kwargs["connect_args"] = {"check_same_thread": False}
elif DATABASE_URL.startswith("postgresql"):
    # Sessions run in UTC whatever the server's TimeZone is, so naive values and
    # date functions mean UTC. Local (LGU) days are computed explicitly in Python.
    engine_kwargs["connect_args"] = {"options": "-c timezone=utc"}

engine = create_engine(DATABASE_URL, **engine_kwargs)


# Test helpers empty every table. tests/conftest.py isolates them, but only under pytest, so
# the engine itself refuses to serve test code unless the database is a disposable one.
TESTS_DIR = os.path.normcase(PROJECT_ROOT / "tests") + os.sep


def _is_disposable(url):
    return url.get_backend_name() == "sqlite" or (url.database or "").endswith("_test")


def _test_code_loaded():
    files = (getattr(module, "__dict__", {}).get("__file__") for module in list(sys.modules.values()))
    return any(os.path.normcase(os.path.realpath(file)).startswith(TESTS_DIR)
               for file in files if file and "tests" in file.lower())


@event.listens_for(engine, "checkout")
def _keep_tests_off_the_real_database(*_):
    if not _is_disposable(engine.url) and _test_code_loaded():
        raise RuntimeError(
            f"Refusing to use the database {engine.url.database!r}: test code is loaded and would erase it. "
            "Run tests with `python -m pytest`."
        )

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()

# Dependency to manage opening and closing DB connections safely
def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def get_database_info():
    return {
        "dialect": engine.url.get_dialect().name,
        "url": str(engine.url),
    }