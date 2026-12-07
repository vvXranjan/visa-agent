"""Load and validate the Rules Brain from YAML files.

Every corridor is one YAML file in rules/corridors/. A corridor is the full set
of rules for one (nationality, destination) pair. The loader:

- validates the schema (pydantic) and every condition string,
- refuses duplicate corridors,
- in strict mode, refuses to serve any corridor that is still a draft.
"""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Optional

import yaml

from ..models import Corridor, ReviewStatus
from . import conditions

SCHENGEN = {
    "AT", "BE", "BG", "HR", "CZ", "DK", "EE", "FI", "FR", "DE", "GR", "HU", "IS", "IT",
    "LV", "LI", "LT", "LU", "MT", "NL", "NO", "PL", "PT", "RO", "SK", "SI", "ES", "SE", "CH",
}
assert len(SCHENGEN) == 29


def default_rules_dir() -> Path:
    env = os.environ.get("VISA_AGENT_RULES_DIR")
    if env:
        return Path(env)
    # repo layout: <root>/src/visa_agent/rules_brain/loader.py -> <root>/rules
    repo = Path(__file__).resolve().parents[3] / "rules"
    if repo.is_dir():
        return repo
    # installed as a package (e.g. in Docker): use ./rules from the working folder
    return Path.cwd() / "rules"


class RulesError(ValueError):
    pass


class RulesBrain:
    def __init__(self, corridors: list[Corridor], strict: bool = False):
        self.strict = strict
        self._by_key: dict[tuple[str, str], Corridor] = {}
        for c in corridors:
            key = (c.nationality.upper(), c.destination.upper())
            if key in self._by_key:
                raise RulesError(f"duplicate corridor for {key}: {c.id} and {self._by_key[key].id}")
            self._by_key[key] = c

    @classmethod
    def load(cls, rules_dir: Optional[Path] = None, strict: Optional[bool] = None) -> "RulesBrain":
        rules_dir = rules_dir or default_rules_dir()
        if strict is None:
            strict = os.environ.get("VISA_AGENT_STRICT_RULES", "0") == "1"
        files = sorted((rules_dir / "corridors").glob("*.yaml"))
        if not files:
            raise RulesError(f"no corridor files in {rules_dir / 'corridors'}")
        corridors = [load_corridor(f) for f in files]
        return cls(corridors, strict=strict)

    def corridors(self) -> list[Corridor]:
        return list(self._by_key.values())

    def get(self, nationality: str, destination: str) -> Optional[Corridor]:
        dest = destination.upper()
        if dest in SCHENGEN:
            dest = "SCHENGEN"
        c = self._by_key.get((nationality.upper(), dest))
        if c is None:
            return None
        if self.strict and c.status != ReviewStatus.APPROVED:
            return None
        return c


def load_corridor(path: Path) -> Corridor:
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as e:
        raise RulesError(f"{path.name}: bad YAML: {e}") from e
    try:
        corridor = Corridor.model_validate(raw)
    except Exception as e:  # pydantic ValidationError
        raise RulesError(f"{path.name}: {e}") from e
    if corridor.id != path.stem:
        raise RulesError(f"{path.name}: id '{corridor.id}' must match file name '{path.stem}'")
    for opt in corridor.options:
        try:
            conditions.validate(opt.eligible_if)
            for d in opt.documents:
                conditions.validate(d.when)
        except conditions.ConditionError as e:
            raise RulesError(f"{path.name} option {opt.id}: {e}") from e
    return corridor


@lru_cache(maxsize=1)
def get_brain() -> RulesBrain:
    return RulesBrain.load()
