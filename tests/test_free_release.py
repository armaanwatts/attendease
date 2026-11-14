from pathlib import Path


def test_free_blueprint_has_no_ephemeral_sqlite_dependency():
    config = (Path(__file__).resolve().parents[1] / "render.yaml").read_text()
    assert "plan: free" in config
    assert "DATABASE_URL" in config
    assert "disk:" not in config
    assert "ATTENDEASE_DEMO_SEED" in config
    assert "ATTENDEASE_BOOTSTRAP_EMAIL" in config


def test_postgres_adapter_is_configured():
    source = (Path(__file__).resolve().parents[1] / "server.py").read_text()
    assert "PostgresCompatibilityConnection" in source
    assert "psycopg.connect" in source
    assert "ATTENDEASE_PERSISTENT_STORAGE_CONFIRMED" in source
