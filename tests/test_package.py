from importlib.metadata import version

import glossleaf


def test_version() -> None:
    assert glossleaf.__version__ == version("glossleaf")
