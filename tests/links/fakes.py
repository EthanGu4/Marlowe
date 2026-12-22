"""A stand-in embedding model: deterministic, instant and dependency-free."""

import hashlib
from collections.abc import Sequence

import numpy as np

from marlowe.links.embed import Vectors

DIMENSION = 16


class HashingEncoder:
    """Bag-of-words hashed into a small vector, so texts sharing words come out similar."""

    model_name = "test-hashing-encoder"

    def __init__(self) -> None:
        self.encoded: list[str] = []

    def encode(self, texts: Sequence[str]) -> Vectors:
        self.encoded.extend(texts)
        vectors = np.zeros((len(texts), DIMENSION), dtype=np.float32)
        for row, text in enumerate(texts):
            for word in text.lower().split():
                bucket = int(hashlib.sha256(word.encode()).hexdigest(), 16) % DIMENSION
                vectors[row, bucket] += 1.0
        norms = np.linalg.norm(vectors, axis=1, keepdims=True)
        return vectors / np.where(norms == 0, 1.0, norms)
