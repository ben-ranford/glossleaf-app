"""Protect the complete, ordered projection of the pinned English profiles."""

from hashlib import sha256
from importlib.resources import files

import pytest


@pytest.mark.parametrize(
    ("level", "rows", "digest"),
    [
        (
            "A1",
            1164,
            "68de2acd8ba0726a8abb804cbc00d4d0945c7bee2b58c01fa6def40c6518b741",
        ),
        (
            "A2",
            1411,
            "5892cd9ea7076298c33c3d4b5161eb2961b1ead25d32939e2d6fb5b8e0bf09b9",
        ),
        (
            "B1",
            2446,
            "99e0e67f0ab979b8e76cfa1c9d6f6626948e76dae6e3a88c3463cee1eea996cb",
        ),
        (
            "B2",
            2778,
            "09c2247765cfdfe976837c6225501b8e5929e6b2d8243916886fd1ad0cf912bf",
        ),
        (
            "C1",
            1111,
            "d6cce9dcd70db9fb89daccb398a749144576e7dd008c10ee0bc60b3828e41fcc",
        ),
        (
            "C2",
            1025,
            "9e6e08c32626d2bc5609e15d1b8301c90cc31340e3d4e82c890da5b1a836b8c7",
        ),
    ],
)
def test_packaged_profile(level: str, rows: int, digest: str) -> None:
    raw = files("glossleaf").joinpath(f"data/levels/{level}.tsv").read_bytes()
    assert len(raw.splitlines()) == rows
    assert sha256(raw).hexdigest() == digest
