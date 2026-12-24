"""Config, model selection, scraping helpers and migrations."""

import tempfile
from pathlib import Path

import pytest
import sqlalchemy as sa

from app.core.config import Settings
from app.llm.fake import FakeChatModel
from app.llm.models import LLMConfigError, get_chat_model
from app.tools.scrape import UnsafeURLError, assert_public_url, extract_text
from app.tools.search import ToolConfigError, make_search_tool

BACKEND = Path(__file__).resolve().parents[1]


def test_get_chat_model_requires_key() -> None:
    with pytest.raises(LLMConfigError, match="GROQ_API_KEY"):
        get_chat_model("fast", Settings(llm_provider="groq", groq_api_key=None))
    assert isinstance(get_chat_model("fast", Settings(llm_provider="fake")), FakeChatModel)


def test_get_chat_model_builds_groq_without_network() -> None:
    model = get_chat_model("fast", Settings(llm_provider="groq", groq_api_key="gsk_test"))
    assert type(model).__name__ == "ChatGroq"


def test_search_tool_requires_key() -> None:
    with pytest.raises(ToolConfigError, match="TAVILY_API_KEY"):
        make_search_tool(Settings(search_provider="tavily", tavily_api_key=None))


def test_libpq_url() -> None:
    s = Settings(database_url="postgresql+psycopg://u:p@h:5432/db")
    assert s.libpq_database_url == "postgresql://u:p@h:5432/db"


@pytest.mark.parametrize(
    "url",
    ["http://127.0.0.1/admin", "http://localhost:8000", "file:///etc/passwd", "http://10.0.0.5"],
)
async def test_scraper_refuses_internal_urls(url: str) -> None:
    with pytest.raises(UnsafeURLError):
        await assert_public_url(url)


def test_extract_text_strips_scripts_and_limits_length() -> None:
    html = (
        "<html><head><title> Acme </title><script>evil()</script></head>"
        "<body><nav>menu</nav><p>Hello   world</p></body></html>"
    )
    title, text = extract_text(html, max_chars=8)
    assert title == "Acme"
    assert text == "Hello wo"


def test_alembic_upgrade_and_downgrade_on_fresh_db(monkeypatch: pytest.MonkeyPatch) -> None:
    from alembic import command
    from alembic.config import Config

    from app.core.config import get_settings

    db_path = Path(tempfile.mkdtemp()) / "migrate.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{db_path.as_posix()}")
    get_settings.cache_clear()
    try:
        cfg = Config(str(BACKEND / "alembic.ini"))
        cfg.set_main_option("script_location", str(BACKEND / "alembic"))
        command.upgrade(cfg, "head")
        inspector = sa.inspect(sa.create_engine(f"sqlite:///{db_path.as_posix()}"))
        assert {"users", "tasks", "runs", "steps"} <= set(inspector.get_table_names())
        command.downgrade(cfg, "base")
    finally:
        monkeypatch.undo()
        get_settings.cache_clear()
