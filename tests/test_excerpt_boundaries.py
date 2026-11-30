from dataclasses import replace

import pytest
from test_render import publication

from glossleaf.advanced import resolve_advanced
from glossleaf.render import plan_book
from glossleaf.selection import AdvancedSettings, Profile


@pytest.mark.parametrize("language", ["en", "es"])
def test_short_excerpt_retains_the_complete_local_idiom(language: str) -> None:
    book = publication("<body><p>I drew a blank when asked for her name.</p></body>")
    profile = Profile(
        schema_version=3,
        reading_level="A1",
        hint_type="translate",
        language=language,
        density="dense",
        advanced=AdvancedSettings(enabled=True, source_token_limit=1),
    )
    local = plan_book(book, profile)
    assert [candidate.hint.word for candidate in local.candidates] == ["drew a blank"]

    def unexpected_call(_payload: dict[str, object]) -> str:
        pytest.fail("A phrase longer than the excerpt limit must stay local.")

    result = resolve_advanced(book, local, dispatch=unexpected_call, model="test")
    assert result.plan == local
    assert (result.fallbacks, result.omitted, result.requests) == (1, 0, 0)

    # A missing local equivalent leaves the phrase unannotated.
    empty = replace(local.candidates[0].hint, text="")
    unavailable = replace(local, candidates=(replace(local.candidates[0], hint=empty),))
    result = resolve_advanced(book, unavailable, dispatch=unexpected_call, model="test")
    assert not result.plan.candidates
    assert (result.fallbacks, result.omitted, result.requests) == (0, 1, 0)
