"""Load recorded API responses. Tests never touch the network."""

import json
from pathlib import Path
from typing import Any

FIXTURES = Path(__file__).parent


def load_fixture(venue: str, name: str) -> Any:
    return json.loads((FIXTURES / venue / name).read_text(encoding="utf-8"))
