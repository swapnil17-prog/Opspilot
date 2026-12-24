"""Model router: agent → role → ordered "provider:model" candidates, all from config.

The router picks, per role, the first candidate whose provider is usable (LLM_PROVIDER allows it
and its API key is set). A per-run override is tried first. Providers that LLM_PROVIDER excludes
are ignored; skipping a candidate because its key is missing is a *fallback*, and is reported,
so the UI and traces show which model actually ran and why.
"""

import logging
import tomllib
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Literal

from langchain_core.language_models import BaseChatModel
from pydantic import BaseModel, Field, field_validator

from app.core.config import BACKEND_DIR, Settings
from app.observability.costs import ModelPrice

log = logging.getLogger(__name__)

ModelRole = Literal["fast", "long_context", "writer"]
ROLES: tuple[ModelRole, ...] = ("fast", "long_context", "writer")
Provider = Literal["groq", "google", "openai", "fake"]
PROVIDERS: tuple[Provider, ...] = ("groq", "google", "openai", "fake")
KEY_NAMES: dict[str, str] = {
    "groq": "GROQ_API_KEY",
    "google": "GOOGLE_API_KEY",
    "openai": "OPENAI_API_KEY",
}


class LLMConfigError(RuntimeError):
    pass


class ModelSpec(BaseModel):
    provider: Provider
    model: str = Field(min_length=1)

    @classmethod
    def parse(cls, value: "str | ModelSpec") -> "ModelSpec":
        if isinstance(value, ModelSpec):
            return value
        provider, sep, model = value.partition(":")
        if not sep or not model.strip():
            raise ValueError(f"expected 'provider:model', got {value!r}")
        if provider not in PROVIDERS:
            raise ValueError(f"unknown provider {provider!r} (one of {', '.join(PROVIDERS)})")
        return cls(provider=provider, model=model.strip())  # type: ignore[arg-type]

    def __str__(self) -> str:
        return f"{self.provider}:{self.model}"


class LLMConfig(BaseModel):
    agents: dict[str, ModelRole]
    roles: dict[ModelRole, list[ModelSpec]]
    prices: dict[str, ModelPrice] = Field(default_factory=dict)
    temperature: float = 0.2

    @field_validator("roles", mode="before")
    @classmethod
    def _parse_specs(cls, value: dict[str, list[str]]) -> dict[str, list[ModelSpec]]:
        return {role: [ModelSpec.parse(s) for s in specs] for role, specs in value.items()}

    @field_validator("roles")
    @classmethod
    def _every_role(
        cls, value: dict[ModelRole, list[ModelSpec]]
    ) -> dict[ModelRole, list[ModelSpec]]:
        missing = [r for r in ROLES if not value.get(r)]
        if missing:
            raise ValueError(f"no candidates for role(s): {', '.join(missing)}")
        return value

    def role_for(self, agent: str) -> ModelRole:
        return self.agents.get(agent, "fast")


def resolve_config_path(path: str) -> Path:
    p = Path(path)
    return p if p.is_absolute() else BACKEND_DIR / p


@lru_cache
def _load(path: Path) -> LLMConfig:
    with path.open("rb") as f:
        raw = tomllib.load(f)
    return LLMConfig(
        agents=raw.get("agents", {}),
        roles=raw.get("roles", {}),
        prices=raw.get("prices", {}),
        temperature=raw.get("defaults", {}).get("temperature", 0.2),
    )


def load_llm_config(settings: Settings) -> LLMConfig:
    """The config file, with LLM_ROLE_OVERRIDES / MODEL_PRICE_OVERRIDES applied on top."""
    path = resolve_config_path(settings.llm_config_path)
    try:
        base = _load(path)
    except FileNotFoundError as exc:
        raise LLMConfigError(f"LLM config file not found: {path}") from exc
    if not settings.llm_role_overrides and not settings.model_price_overrides:
        return base
    roles = {**base.roles}
    for role, specs in settings.llm_role_overrides.items():
        roles[role] = [ModelSpec.parse(s) for s in specs]  # type: ignore[index]
    return base.model_copy(
        update={"roles": roles, "prices": {**base.prices, **settings.model_price_overrides}}
    )


@dataclass(frozen=True)
class ResolvedModel:
    role: ModelRole
    provider: Provider
    model: str
    fallback: bool  # a preferred candidate was skipped
    skipped: tuple[str, ...]  # "provider:model (reason)" for each candidate passed over
    overridden: bool = False  # chosen from the per-run override

    @property
    def spec(self) -> str:
        return f"{self.provider}:{self.model}"

    def describe(self) -> dict[str, object]:
        return {
            "role": self.role,
            "provider": self.provider,
            "model": self.model,
            "fallback": self.fallback,
            "overridden": self.overridden,
            "skipped": list(self.skipped),
        }


class ModelRouter:
    def __init__(
        self,
        settings: Settings,
        config: LLMConfig | None = None,
        overrides: dict[str, str] | None = None,
    ) -> None:
        self.settings = settings
        self.config = config or load_llm_config(settings)
        self.overrides = {r: ModelSpec.parse(s) for r, s in (overrides or {}).items()}

    def _allowed(self, provider: str) -> bool:
        """LLM_PROVIDER limits which providers are considered at all ("auto": any real one)."""
        forced = self.settings.llm_provider
        if forced == "auto":
            return provider != "fake"
        return provider == forced

    def _unusable(self, provider: str) -> str | None:
        """Why a provider can't be used right now, or None if it can."""
        forced = self.settings.llm_provider
        if provider == "fake":
            return None if forced == "fake" else "fake models need LLM_PROVIDER=fake"
        if forced not in ("auto", provider):
            return f"LLM_PROVIDER={forced}"
        if not getattr(self.settings, f"{provider}_api_key"):
            return f"{KEY_NAMES[provider]} not set"
        return None

    def resolve(self, role: ModelRole) -> ResolvedModel:
        override = self.overrides.get(role)
        candidates = ([override] if override else []) + list(self.config.roles[role])
        skipped: list[str] = []
        for i, spec in enumerate(candidates):
            if not self._allowed(spec.provider):
                if override is not None and i == 0:  # asked for explicitly: say why it's unused
                    skipped.append(f"{spec} (LLM_PROVIDER={self.settings.llm_provider})")
                continue  # config candidates excluded by LLM_PROVIDER on purpose: no fallback
            reason = self._unusable(spec.provider)
            if reason is None:
                if skipped:
                    log.info("Model router: %s → %s (skipped %s)", role, spec, "; ".join(skipped))
                return ResolvedModel(
                    role=role,
                    provider=spec.provider,
                    model=spec.model,
                    fallback=bool(skipped),
                    skipped=tuple(skipped),
                    overridden=override is not None and i == 0,
                )
            skipped.append(f"{spec} ({reason})")
        if not skipped:
            raise LLMConfigError(
                f"No {self.settings.llm_provider!r} candidate for role {role!r} in the LLM config"
            )
        raise LLMConfigError(
            f"No usable model for role {role!r}: "
            + "; ".join(skipped)
            + ". Set an API key, or LLM_PROVIDER=fake for a demo."
        )

    def resolve_agent(self, agent: str) -> ResolvedModel:
        return self.resolve(self.config.role_for(agent))

    def build(self, resolved: ResolvedModel) -> BaseChatModel:
        s, temperature = self.settings, self.config.temperature
        if resolved.provider == "fake":
            from app.llm.demo import demo_fake_model

            return demo_fake_model(resolved.model)
        if resolved.provider == "groq":
            from langchain_groq import ChatGroq

            return ChatGroq(model=resolved.model, api_key=s.groq_api_key, temperature=temperature)
        if resolved.provider == "google":
            from langchain_google_genai import ChatGoogleGenerativeAI

            return ChatGoogleGenerativeAI(
                model=resolved.model, google_api_key=s.google_api_key, temperature=temperature
            )
        from langchain_openai import ChatOpenAI

        return ChatOpenAI(model=resolved.model, api_key=s.openai_api_key, temperature=temperature)

    def model(self, role: ModelRole) -> BaseChatModel:
        return self.build(self.resolve(role))

    def for_agent(self, agent: str) -> BaseChatModel:
        return self.build(self.resolve_agent(agent))

    def routing_table(self) -> dict[str, dict[str, object]]:
        """agent → the model it will use, for run results and the UI."""
        return {agent: self.resolve_agent(agent).describe() for agent in self.config.agents}
