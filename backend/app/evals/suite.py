"""Load the eval suite from ``evals/`` (fixtures/*.toml and rubric.toml)."""

import hashlib
import tomllib
from collections.abc import Sequence
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from app.core.config import BACKEND_DIR, Settings
from app.evals.schemas import Fixture, Rubric


class SuiteError(RuntimeError):
    pass


@dataclass(frozen=True)
class Suite:
    fixtures: tuple[Fixture, ...]
    rubric: Rubric
    version: str  # short hash of the files: results are only comparable within one version

    def get(self, fixture_id: str) -> Fixture:
        for f in self.fixtures:
            if f.id == fixture_id:
                return f
        raise SuiteError(f"Unknown eval fixture {fixture_id!r}")

    def select(
        self, ids: Sequence[str] | None = None, categories: Sequence[str] | None = None
    ) -> list[Fixture]:
        for i in ids or ():
            self.get(i)  # raises on unknown ids
        known = {f.category for f in self.fixtures}
        if unknown := set(categories or ()) - known:
            raise SuiteError(
                f"Unknown categories: {', '.join(sorted(unknown))}"
                f" (have {', '.join(sorted(known))})"
            )
        return [
            f
            for f in self.fixtures
            if (not ids or f.id in ids) and (not categories or f.category in categories)
        ]


@lru_cache
def _load(directory: Path) -> Suite:
    files = sorted((directory / "fixtures").glob("*.toml"))
    rubric_path = directory / "rubric.toml"
    if not files or not rubric_path.exists():
        raise SuiteError(f"No eval suite in {directory}")
    digest = hashlib.sha256()
    fixtures: list[Fixture] = []
    for path in files:
        raw = path.read_bytes().replace(b"\r\n", b"\n")
        digest.update(raw)
        for entry in tomllib.loads(raw.decode("utf-8")).get("fixture", []):
            fixtures.append(Fixture.model_validate({"category": path.stem, **entry}))
    ids = [f.id for f in fixtures]
    if dupes := {i for i in ids if ids.count(i) > 1}:
        raise SuiteError(f"Duplicate fixture ids: {', '.join(sorted(dupes))}")
    raw = rubric_path.read_bytes().replace(b"\r\n", b"\n")
    digest.update(raw)
    return Suite(
        fixtures=tuple(fixtures),
        rubric=Rubric.model_validate(tomllib.loads(raw.decode("utf-8"))),
        version=digest.hexdigest()[:10],
    )


def load_suite(settings: Settings) -> Suite:
    path = Path(settings.evals_dir)
    return _load(path if path.is_absolute() else BACKEND_DIR / path)


def get_fixture(settings: Settings, fixture_id: str) -> Fixture:
    return load_suite(settings).get(fixture_id)
