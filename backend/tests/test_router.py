"""Model router: agent roles and role candidates come from config; missing keys fall back."""

from pathlib import Path

import pytest

from app.core.config import Settings
from app.llm.fake import FakeChatModel
from app.llm.router import LLMConfig, LLMConfigError, ModelRouter, ModelSpec, load_llm_config

CONFIG = LLMConfig(
    agents={"planner": "fast", "doc_analyst": "long_context", "writer": "writer"},
    roles={
        "fast": ["groq:llama-3.3-70b-versatile", "openai:gpt-4.1-mini", "fake:fake-fast"],
        "long_context": ["google:gemini-2.5-flash", "openai:gpt-4.1-mini"],
        "writer": ["openai:gpt-4.1", "google:gemini-2.5-pro"],
    },  # type: ignore[arg-type]
)
NO_KEYS = {"groq_api_key": None, "google_api_key": None, "openai_api_key": None}


def settings(**kw: object) -> Settings:
    return Settings(**{"llm_provider": "auto", **NO_KEYS, **kw})  # type: ignore[arg-type]


def test_picks_the_first_configured_candidate_when_all_keys_are_set() -> None:
    r = ModelRouter(settings(groq_api_key="g", google_api_key="k", openai_api_key="o"), CONFIG)
    assert r.resolve_agent("planner").spec == "groq:llama-3.3-70b-versatile"
    assert r.resolve_agent("doc_analyst").spec == "google:gemini-2.5-flash"
    writer = r.resolve_agent("writer")
    assert writer.spec == "openai:gpt-4.1" and not writer.fallback
    assert r.resolve_agent("unknown_agent").role == "fast"  # unmapped agents use "fast"


def test_falls_back_when_a_key_is_missing() -> None:
    r = ModelRouter(settings(openai_api_key="o"), CONFIG)  # no Groq, no Google
    fast = r.resolve("fast")
    assert fast.spec == "openai:gpt-4.1-mini" and fast.fallback
    assert fast.skipped == ("groq:llama-3.3-70b-versatile (GROQ_API_KEY not set)",)
    assert r.resolve("long_context").spec == "openai:gpt-4.1-mini"
    assert r.resolve("writer").spec == "openai:gpt-4.1"

    r = ModelRouter(settings(google_api_key="k"), CONFIG)
    assert r.resolve("writer").spec == "google:gemini-2.5-pro"


def test_no_usable_model_is_a_clear_error() -> None:
    with pytest.raises(LLMConfigError, match=r"GOOGLE_API_KEY not set.*OPENAI_API_KEY not set"):
        ModelRouter(settings(groq_api_key="g"), CONFIG).resolve("long_context")


def test_llm_provider_restricts_the_router_to_one_provider() -> None:
    all_keys = {"groq_api_key": "g", "google_api_key": "k", "openai_api_key": "o"}
    r = ModelRouter(settings(llm_provider="openai", **all_keys), CONFIG)
    fast = r.resolve("fast")
    # Excluded on purpose by LLM_PROVIDER: not reported as a fallback.
    assert (fast.spec, fast.fallback, fast.skipped) == ("openai:gpt-4.1-mini", False, ())
    # fake candidates are never picked unless LLM_PROVIDER=fake
    r = ModelRouter(settings(llm_provider="fake"), CONFIG)
    assert r.resolve("fast").spec == "fake:fake-fast" and not r.resolve("fast").fallback
    with pytest.raises(LLMConfigError, match="No 'fake' candidate for role 'writer'"):
        r.resolve("writer")
    assert isinstance(r.for_agent("planner"), FakeChatModel)
    assert r.for_agent("planner").model_name == "fake-fast"  # type: ignore[attr-defined]


def test_per_run_override_is_tried_first_and_falls_back_without_a_key() -> None:
    s = settings(groq_api_key="g", openai_api_key="o")
    r = ModelRouter(s, CONFIG, overrides={"writer": "groq:llama-3.1-8b-instant"})
    w = r.resolve("writer")
    assert (w.spec, w.overridden, w.fallback) == ("groq:llama-3.1-8b-instant", True, False)

    r = ModelRouter(s, CONFIG, overrides={"writer": "google:gemini-2.5-pro"})  # no Google key
    w = r.resolve("writer")
    assert (w.spec, w.overridden, w.fallback) == ("openai:gpt-4.1", False, True)


def test_builds_real_provider_clients_without_network() -> None:
    r = ModelRouter(settings(groq_api_key="gsk_test", openai_api_key="sk-test"), CONFIG)
    assert type(r.for_agent("planner")).__name__ == "ChatGroq"
    writer = r.for_agent("writer")
    assert type(writer).__name__ == "ChatOpenAI" and writer.model_name == "gpt-4.1"  # type: ignore[attr-defined]


def test_model_spec_parsing() -> None:
    assert str(ModelSpec.parse("openai:gpt-4.1")) == "openai:gpt-4.1"
    for bad in ("gpt-4.1", "azure:gpt-4", "openai:"):
        with pytest.raises(ValueError):
            ModelSpec.parse(bad)


def test_config_file_drives_routing_and_prices(tmp_path: Path) -> None:
    path = tmp_path / "llm.toml"
    path.write_text(
        """
[agents]
writer = "writer"
[roles]
fast = ["fake:tiny"]
long_context = ["fake:tiny"]
writer = ["fake:big-writer"]
[prices]
"big-writer" = { input = "3", output = "9" }
"tiny" = { input = "0.1", output = "0.2" }
""",
        encoding="utf-8",
    )
    s = settings(llm_provider="fake", llm_config_path=str(path))
    config = load_llm_config(s)
    assert ModelRouter(s).resolve_agent("writer").spec == "fake:big-writer"
    assert str(config.prices["big-writer"].output) == "9"

    # Environment overrides sit on top of the file.
    s2 = settings(
        llm_provider="fake",
        llm_config_path=str(path),
        llm_role_overrides={"writer": ["fake:tiny"]},
        model_price_overrides={"tiny": {"input": "1", "output": "1"}},
    )
    assert ModelRouter(s2).resolve("writer").spec == "fake:tiny"
    assert str(load_llm_config(s2).prices["tiny"].input) == "1"


def test_shipped_config_is_valid_and_every_role_can_fall_back_to_fake() -> None:
    config = load_llm_config(settings(model_price_overrides={}))
    assert set(config.agents) >= {"planner", "researcher", "writer", "critic", "memory"}
    for role, specs in config.roles.items():
        assert specs[-1].provider == "fake", role


async def test_task_api_validates_and_applies_model_overrides(make_client) -> None:  # type: ignore[no-untyped-def]
    async with make_client() as (client, app):
        bad = await client.post(
            "/api/tasks", json={"prompt": "Research Globex", "model_overrides": {"bogus": "x:y"}}
        )
        bad_spec = await client.post(
            "/api/tasks", json={"prompt": "Research Globex", "model_overrides": {"writer": "gpt"}}
        )
        # LLM_PROVIDER=fake in tests: an OpenAI override has no usable key → config fallback.
        ok = await client.post(
            "/api/tasks",
            json={
                "prompt": "Prepare me for a pitch to Globex",
                "model_overrides": {"writer": "openai:gpt-4.1"},
            },
        )
        await app.state.task_runner.wait_idle()
        task = (await client.get(f"/api/tasks/{ok.json()['id']}")).json()
        routing = (await client.get("/api/models")).json()
        trace = (await client.get(f"/api/runs/{task['run']['id']}/trace")).json()
    assert bad.status_code == 422 and bad_spec.status_code == 422
    assert task["run"]["status"] == "succeeded"
    writer = task["run"]["result_data"]["models"]["writer"]
    assert writer["model"] == "fake-writer" and writer["fallback"]
    assert any("openai:gpt-4.1" in s for s in writer["skipped"])
    assert routing["llm_provider"] == "fake"
    assert routing["roles"]["writer"]["selected"] == "fake:fake-writer"
    assert trace["models"]["writer"]["model"] == "fake-writer"

    # The trace says which model handled each step.
    steps = {s["name"]: s for s in trace["spans"] if s["kind"] == "step"}
    assert steps["writer"]["models"] == ["fake-writer"]
    assert steps["critic"]["models"] == ["fake-fast"]
    root = next(s for s in trace["spans"] if s["kind"] == "run")
    assert set(root["models"]) == {"fake-fast", "fake-writer"}
    assert all(s["models"] == [s["model"]] for s in trace["spans"] if s["kind"] == "llm")
