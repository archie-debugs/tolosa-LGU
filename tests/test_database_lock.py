import pytest
from sqlalchemy.engine import make_url

from Backends.backend import database


@pytest.mark.parametrize("url, disposable", [
    ("postgresql+psycopg2://u:p@localhost/legi_sys", False),
    ("postgresql+psycopg2://u:p@localhost/legi_sys_test", True),
    ("sqlite:///throwaway.sqlite", True),
])
def test_only_sqlite_and_test_databases_are_disposable(url, disposable):
    assert database._is_disposable(make_url(url)) is disposable


def test_test_code_cannot_connect_to_a_real_database(monkeypatch):
    monkeypatch.setattr(database, "_is_disposable", lambda url: False)
    with pytest.raises(RuntimeError, match="Refusing to use the database"):
        database.engine.connect()


def test_the_app_itself_can_connect_to_a_real_database(monkeypatch, tmp_path):
    monkeypatch.setattr(database, "_is_disposable", lambda url: False)
    monkeypatch.setattr(database, "TESTS_DIR", str(tmp_path))  # as if no test code were loaded
    database.engine.connect().close()
