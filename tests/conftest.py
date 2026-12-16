import pytest

from virtual_surgeon.bootstrap import build_repositories


@pytest.fixture
def repos(tmp_path):
    """Real SQLite repositories on a throwaway database (migrations included)."""
    return build_repositories(f"sqlite:///{tmp_path / 'test.db'}", tmp_path / "photos")


@pytest.fixture(autouse=True)
def _no_leftover_log_handlers(monkeypatch, tmp_path):
    """cli.main() installs log handlers: point them at a throwaway file (never the real log),
    and drop them afterwards so later tests don't write to a closed stream."""
    monkeypatch.setenv("VS_LOG", str(tmp_path / "test.log"))
    yield
    from virtual_surgeon.interfaces.cli.main import remove_log_handlers

    remove_log_handlers()
