"""The link record: a logical rule tying two markets' outcomes together."""

import hashlib
from dataclasses import dataclass
from enum import StrEnum


class Relation(StrEnum):
    """How two markets' Yes outcomes constrain each other."""

    IMPLIES = "implies"  # A Yes forces B Yes, so P(A) <= P(B)
    EXCLUDES = "excludes"  # A and B cannot both be Yes, so P(A) + P(B) <= 1


class LinkSource(StrEnum):
    """Where a link came from: read off the venue's own structure, or hand-labeled."""

    STRUCTURAL = "structural"
    HUMAN = "human"


@dataclass(frozen=True)
class Link:
    """A claimed rule between two markets, with the evidence for it.

    For ``implies`` the direction matters: ``market_a`` implies ``market_b``. For ``excludes``
    the pair is unordered and stored with ``market_a < market_b``. Only ``verified`` links may
    reach the paper desk.
    """

    market_a: str
    market_b: str
    relation: Relation
    source: LinkSource
    confidence: float
    evidence: str
    verified: bool
    rules_hash_a: str  # the rules versions the evidence was judged against
    rules_hash_b: str

    @property
    def id(self) -> str:
        """Stable key for the pair and relation, the same however often it is rediscovered."""
        key = f"{self.relation}|{self.market_a}|{self.market_b}"
        return hashlib.sha256(key.encode("utf-8")).hexdigest()[:24]
