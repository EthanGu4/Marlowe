"""How two markets relate, named from market A's side (pairs are stored with A < B by id)."""

from enum import StrEnum


class PairRelation(StrEnum):
    """The answer to "what does one market's outcome say about the other's?".

    ``A_IMPLIES_B``: whenever A resolves Yes, B does too (P(A) <= P(B)).
    ``EQUIVALENT``: they always resolve the same way.
    ``EXCLUDES``: they can never both resolve Yes (P(A) + P(B) <= 1).
    ``NONE``: neither outcome constrains the other.
    ``UNSURE``: a person could not tell from the rules; never used for a link.
    """

    A_IMPLIES_B = "a_implies_b"
    B_IMPLIES_A = "b_implies_a"
    EQUIVALENT = "equivalent"
    EXCLUDES = "excludes"
    NONE = "none"
    UNSURE = "unsure"

    @property
    def is_link(self) -> bool:
        """Whether the relation constrains prices, so a mispricing can be checked."""
        return self not in (PairRelation.NONE, PairRelation.UNSURE)
