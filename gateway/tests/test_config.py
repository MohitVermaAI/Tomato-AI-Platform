def test_neon_url_is_adapted():
    from app.core.config import normalize_database_url  # imported late so test_gateway sets the environment first
    url = "postgresql://user:pw@ep-1.neon.tech/db?sslmode=require&channel_binding=require"
    assert normalize_database_url(url) == "postgresql+asyncpg://user:pw@ep-1.neon.tech/db?ssl=require"


def test_other_urls_are_unchanged():
    from app.core.config import normalize_database_url
    assert normalize_database_url("sqlite+aiosqlite:///./x.db") == "sqlite+aiosqlite:///./x.db"
    assert normalize_database_url("postgres://u:p@h/d").startswith("postgresql+asyncpg://")
