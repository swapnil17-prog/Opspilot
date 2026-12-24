"""Application settings. The only place that reads environment variables."""

from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.observability.costs import ModelPrice

# "auto" lets the router use any provider whose key is set; a provider name restricts it to that.
LLMProvider = Literal["auto", "groq", "google", "openai", "fake"]
SearchProvider = Literal["tavily", "fake"]
EmbeddingProvider = Literal["google", "openai", "fake"]
GmailProvider = Literal["google", "fake", "disabled"]

BACKEND_DIR = Path(__file__).resolve().parents[2]  # relative config paths resolve from here

# Fixed by the pgvector column type (migration 0002). Changing it needs a migration + re-embed.
EMBEDDING_DIM = 768


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(".env", "../.env"), env_file_encoding="utf-8", extra="ignore"
    )

    app_env: Literal["dev", "test", "prod"] = "dev"
    log_level: str = "INFO"
    cors_origins: list[str] = Field(default_factory=lambda: ["http://localhost:5173"])

    # Databases
    database_url: str = "postgresql+psycopg://opspilot:opspilot@localhost:5432/opspilot"
    mongo_url: str = "mongodb://localhost:27017"
    mongo_db: str = "opspilot"
    mongo_enabled: bool = True  # tests turn Mongo writes off
    # "postgres" persists LangGraph checkpoints (the app). Tests use "memory", or "sqlite" (needs
    # the dev dependency langgraph-checkpoint-sqlite) to restart the app without Docker.
    checkpointer: Literal["postgres", "memory", "sqlite"] = "postgres"
    checkpoint_sqlite_path: str = "checkpoints.db"

    # LLMs. Routing (agent → role → models) and prices live in the config file, not in code.
    llm_provider: LLMProvider = "auto"
    llm_config_path: str = "config/llm.toml"
    # JSON, e.g. {"writer": ["google:gemini-2.5-pro", "openai:gpt-4.1"]}: replaces a role's list
    llm_role_overrides: dict[str, list[str]] = Field(default_factory=dict)
    groq_api_key: str | None = None
    google_api_key: str | None = None
    openai_api_key: str | None = None

    # Tools
    search_provider: SearchProvider = "tavily"
    tavily_api_key: str | None = None
    search_max_results: int = 5
    scrape_timeout_seconds: float = 15.0
    scrape_max_chars: int = 8000

    # Embeddings / RAG (Phase 2). Dimension is fixed by the pgvector column (migration 0002).
    embedding_provider: EmbeddingProvider = "google"
    google_embedding_model: str = "gemini-embedding-001"
    openai_embedding_model: str = "text-embedding-3-small"
    chunk_size: int = 1000
    chunk_overlap: int = 150
    rag_top_k: int = 4
    upload_max_bytes: int = 20 * 1024 * 1024
    upload_max_pages: int = 300

    # Writer / Critic loop
    critic_pass_score: float = 4.0  # mean rubric score (1-5) needed to accept a draft
    max_revisions: int = 2

    # Cost tracking & budgets (Phase 3)
    default_budget_usd: Decimal = Decimal("0.50")  # per run, unless the task sets budget_usd
    # Prices are in the LLM config file. This JSON adds or replaces entries, e.g.
    # {"gpt-4.1-mini": {"input": "0.40", "output": "1.60"}} (USD per 1M tokens)
    model_price_overrides: dict[str, ModelPrice] = Field(default_factory=dict)
    trace_payload_chars: int = 4000  # truncate span input/output stored in Mongo

    # Gmail (Phase 4). "fake" = canned inbox + an outbox that never delivers (demo/tests).
    gmail_provider: GmailProvider = "google"
    google_oauth_client_id: str | None = None
    google_oauth_client_secret: str | None = None
    # Must match an authorized redirect URI of the OAuth client (goes through the web proxy).
    google_oauth_redirect_uri: str = "http://localhost:5173/api/integrations/google/callback"
    app_base_url: str = "http://localhost:5173"  # where the OAuth callback sends the browser back
    # Fernet key (urlsafe base64, 32 bytes) for OAuth tokens at rest and for OAuth `state`.
    # Generate one: see .env.example (Fernet.generate_key()).
    token_encryption_key: str | None = None
    inbox_max_threads: int = 8
    inbox_lookback_days: int = 180

    # Long-term memory (Phase 5): durable facts per user + company, recalled at run start.
    memory_enabled: bool = True
    memory_top_k: int = 8
    memory_max_facts_per_run: int = 12
    # A new fact this similar (cosine) to a stored one for the same company is a duplicate.
    memory_dedupe_similarity: float = 0.92

    # Evals (Phase 6). Fixtures and rubric live in EVALS_DIR (relative to backend/).
    evals_dir: str = "evals"
    eval_concurrency: int = Field(default=2, ge=1, le=10)  # fixtures run at the same time
    eval_budget_usd: Decimal = Decimal("0.25")  # per fixture, unless the fixture sets its own

    # Demo user (no auth yet; see CLAUDE.md decisions)
    demo_user_email: str = "demo@opspilot.local"

    @property
    def libpq_database_url(self) -> str:
        """Plain libpq URL (no SQLAlchemy driver suffix) for psycopg / LangGraph."""
        return self.database_url.replace("postgresql+psycopg://", "postgresql://")


@lru_cache
def get_settings() -> Settings:
    return Settings()
