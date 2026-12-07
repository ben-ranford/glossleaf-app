import http.client
import json
import shutil
import socket
import subprocess
import threading
import webbrowser
from collections.abc import Callable, Iterator, MutableMapping
from contextlib import contextmanager
from dataclasses import replace
from io import BytesIO
from pathlib import Path
from typing import Any
from zipfile import ZipFile

import pytest

from glossleaf import web
from glossleaf.advanced import AdvancedResult
from glossleaf.archive import Book, parse_xhtml
from glossleaf.cli import ValidationError
from glossleaf.jobs import JobStore
from glossleaf.preview import sample_bytes
from glossleaf.render import AnnotationPlan
from glossleaf.responses import ProviderError

JSON = {"Content-Type": "application/json"}


@contextmanager
def running(store: JobStore) -> Iterator[web.ReaderServer]:
    with web.ReaderServer("127.0.0.1", 0, store) as server:
        thread = threading.Thread(
            target=server.serve_forever, kwargs={"poll_interval": 0.01}
        )
        thread.start()
        try:
            yield server
        finally:
            server.shutdown()
            thread.join(timeout=2)


@pytest.fixture
def server(tmp_path: Path) -> Iterator[web.ReaderServer]:
    with JobStore(tmp_path / "jobs") as store, running(store) as service:
        yield service


def request(
    server: web.ReaderServer,
    method: str,
    path: str,
    body: bytes = b"",
    headers: dict[str, str] | None = None,
) -> tuple[int, bytes]:
    conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=25)
    try:
        conn.request(method, path, body, headers or {})
        response = conn.getresponse()
        assert response.getheader("Cache-Control") == "no-store"
        return response.status, response.read()
    finally:
        conn.close()


def post(
    server: web.ReaderServer, path: str, data: dict[str, object]
) -> tuple[int, bytes]:
    return request(server, "POST", path, json.dumps(data).encode(), JSON)


def sample_url(server: web.ReaderServer) -> str:
    status, body = request(server, "POST", "/api/sample")
    assert status == 201
    return "/api/books/" + str(json.loads(body)["id"])


def advanced_settings(
    *, hint_type: str = "define", language: str = "en", provider: str = "openrouter"
) -> dict[str, object]:
    return {
        "schema_version": 3,
        "reading_level": "A1",
        "hint_type": hint_type,
        "language": language,
        "advanced": {
            "enabled": True,
            "provider": provider,
            "colloquialisms": True,
        },
    }


@pytest.mark.parametrize(
    ("hint_type", "language"), [("define", "en"), ("translate", "ar")]
)
def test_advanced_requires_explicit_action_and_reuses_one_job_budget(
    server: web.ReaderServer,
    monkeypatch: pytest.MonkeyPatch,
    hint_type: str,
    language: str,
) -> None:
    url = sample_url(server)
    routes: list[tuple[int, int]] = []
    resolved: list[tuple[int, int]] = []

    def transport(_: dict[str, object]) -> str:
        raise AssertionError("The test resolver must not dispatch a provider call.")

    def build(plan: AnnotationPlan) -> tuple[Callable[[dict[str, object]], str], str]:
        routes.append((id(plan), id(transport)))
        return transport, "operator-model"

    def resolve(
        book: Book,
        plan: AnnotationPlan,
        *,
        dispatch: Callable[[dict[str, object]], str],
        model: str,
        cache: MutableMapping[str, str],
    ) -> AdvancedResult:
        assert book.entries and model == "operator-model" and dispatch is transport
        resolved.append((id(dispatch), id(cache)))
        return AdvancedResult(
            plan, 1, 0, 1, 1, 0, 0, 0, (("unavailable_or_invalid", 1),)
        )

    monkeypatch.setattr(
        server,
        "configured_providers",
        lambda: [{"id": "openrouter", "label": "OpenRouter"}],
    )
    monkeypatch.setattr(web, "build_provider_dispatch", build)
    monkeypatch.setattr(web, "resolve_advanced", resolve)
    settings = advanced_settings(hint_type=hint_type, language=language)

    status, body = post(server, url + "/preview", settings)
    preview = json.loads(body)
    assert status == 200 and preview["count"] >= 1
    assert not routes and not resolved
    assert post(server, url + "/export", {"revision": preview["revision"]})[0] == 409

    status, body = post(server, url + "/advanced", {"revision": preview["revision"]})
    accepted = json.loads(body)
    assert status == 200 and routes and len(resolved) == 1
    assert accepted["advanced"] == {
        "resolved": 1,
        "omitted": 0,
        "provider_requests": 1,
        "provider_accepted": 1,
        "fallbacks": 0,
        "cache_hits": 0,
        "discoveries": 0,
        "omission_reasons": {"unavailable_or_invalid": 1},
    }
    assert "operator-model" not in body.decode()

    assert post(server, url + "/advanced", {"revision": accepted["revision"]})[0] == 200
    assert len(routes) == 1 and len(resolved) == 1

    refreshed = json.loads(post(server, url + "/preview", settings)[1])
    assert post(server, url + "/export", {"revision": accepted["revision"]})[0] == 409
    assert post(server, url + "/export", {"revision": refreshed["revision"]})[0] == 409
    assert (
        post(server, url + "/advanced", {"revision": refreshed["revision"]})[0] == 200
    )
    assert len(routes) == 1 and len(resolved) == 2
    assert resolved[0] == resolved[1]


def test_advanced_discovery_and_browser_budget_overrides_are_rejected(
    server: web.ReaderServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    def configured(
        plan: AnnotationPlan,
    ) -> tuple[Callable[[dict[str, object]], str], str]:
        advanced = plan.profile.advanced
        assert advanced is not None
        if advanced.provider != "lmstudio":
            raise ValueError("not configured")
        return (lambda _: "{}"), "model"

    monkeypatch.setattr(web, "build_provider_dispatch", configured)
    status, body = request(server, "GET", "/api/providers")
    assert status == 200 and json.loads(body) == {
        "providers": [
            {"id": "openrouter", "label": "OpenRouter", "configured": False},
            {"id": "foundry", "label": "Azure Foundry", "configured": False},
            {"id": "openai", "label": "OpenAI", "configured": False},
            {"id": "azureopenai", "label": "Azure OpenAI", "configured": False},
            {"id": "anthropic", "label": "Anthropic", "configured": False},
            {"id": "ollama", "label": "Ollama", "configured": False},
            {"id": "lmstudio", "label": "LM Studio", "configured": True},
        ]
    }
    settings = advanced_settings()
    settings["advanced"] = {"enabled": True, "cost_limit_nanodollars": 1}
    assert post(server, sample_url(server) + "/preview", settings)[0] == 422


def test_lmstudio_model_list_is_local_and_empty_when_offline(
    server: web.ReaderServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(web, "list_models", lambda: ("local-reader",))
    status, body = request(server, "GET", "/api/lmstudio/models")
    assert status == 200 and json.loads(body) == {"models": ["local-reader"]}

    monkeypatch.setattr(web, "list_models", lambda: ())
    status, body = request(server, "GET", "/api/lmstudio/models")
    assert status == 200 and json.loads(body) == {"models": []}

    def offline() -> tuple[str, ...]:
        raise ProviderError("offline")

    monkeypatch.setattr(web, "list_models", offline)
    status, body = request(server, "GET", "/api/lmstudio/models")
    assert status == 503 and "unavailable" in json.loads(body)["error"]


def test_advanced_rejects_stale_disabled_unconfigured_and_changed_routes(
    server: web.ReaderServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    url = sample_url(server)
    assert post(server, url + "/advanced", {"revision": ""})[0] == 409
    local = json.loads(post(server, url + "/preview", {})[1])
    assert post(server, url + "/advanced", {"revision": local["revision"]})[0] == 422

    def transport(_: dict[str, object]) -> str:
        raise AssertionError("The test resolver must not dispatch a provider call.")

    monkeypatch.setattr(
        server,
        "configured_providers",
        lambda: [
            {"id": "openrouter", "label": "OpenRouter"},
            {"id": "foundry", "label": "Foundry"},
        ],
    )
    monkeypatch.setattr(
        web, "build_provider_dispatch", lambda _: (transport, "operator-model")
    )
    monkeypatch.setattr(
        web,
        "resolve_advanced",
        lambda _, plan, **__: AdvancedResult(plan, 1, 0, 0, 0, 1, 0, 0),
    )
    selected = json.loads(post(server, url + "/preview", advanced_settings())[1])
    accepted = json.loads(
        post(server, url + "/advanced", {"revision": selected["revision"]})[1]
    )
    changed = json.loads(
        post(server, url + "/preview", advanced_settings(provider="foundry"))[1]
    )
    status, body = post(server, url + "/advanced", {"revision": changed["revision"]})
    assert status == 422 and "locked" in json.loads(body)["error"]
    assert accepted["revision"]

    monkeypatch.setattr(server, "configured_providers", lambda: [])
    assert post(server, url + "/advanced", {"revision": changed["revision"]})[0] == 422


def test_advanced_locks_the_selected_lmstudio_model(
    server: web.ReaderServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    url = sample_url(server)
    monkeypatch.setattr(
        server,
        "configured_providers",
        lambda: [{"id": "lmstudio", "label": "LM Studio"}],
    )
    monkeypatch.setattr(
        web, "build_provider_dispatch", lambda _: (lambda _: "{}", "local#first")
    )
    monkeypatch.setattr(
        web,
        "resolve_advanced",
        lambda _, plan, **__: AdvancedResult(plan, 1, 0, 0, 0, 1, 0, 0),
    )
    first = advanced_settings(provider="lmstudio")
    first["advanced"] = {
        "enabled": True,
        "provider": "lmstudio",
        "model": "first",
    }
    selected = json.loads(post(server, url + "/preview", first)[1])
    assert post(server, url + "/advanced", {"revision": selected["revision"]})[0] == 200

    second = advanced_settings(provider="lmstudio")
    second["advanced"] = {
        "enabled": True,
        "provider": "lmstudio",
        "model": "second",
    }
    changed = json.loads(post(server, url + "/preview", second)[1])
    status, body = post(server, url + "/advanced", {"revision": changed["revision"]})
    assert status == 422 and "locked" in json.loads(body)["error"]


def test_advanced_returns_a_safe_zero_result(
    server: web.ReaderServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    url = sample_url(server)
    monkeypatch.setattr(
        server,
        "configured_providers",
        lambda: [{"id": "openrouter", "label": "OpenRouter"}],
    )
    monkeypatch.setattr(
        web, "build_provider_dispatch", lambda _: (lambda _: "{}", "operator-model")
    )
    monkeypatch.setattr(
        web,
        "resolve_advanced",
        lambda _, plan, **__: AdvancedResult(
            replace(plan, candidates=()),
            0,
            1,
            1,
            0,
            0,
            0,
            0,
            (("provider_skipped", 1),),
        ),
    )
    preview = json.loads(post(server, url + "/preview", advanced_settings())[1])
    status, body = post(server, url + "/advanced", {"revision": preview["revision"]})
    assert status == 200
    assert json.loads(body)["message"] == "No Advanced hints qualified."
    assert json.loads(body)["advanced"]["omission_reasons"] == {"provider_skipped": 1}


@pytest.mark.parametrize("placement", ["above", "beside"])
def test_preview_and_cli_publish_the_same_book(
    server: web.ReaderServer, tmp_path: Path, placement: str
) -> None:
    source = tmp_path / "original.epub"
    source.write_bytes(sample_bytes())
    status, body = request(
        server,
        "POST",
        "/api/books",
        source.read_bytes(),
        {"Content-Type": "application/epub+zip"},
    )
    assert status == 201
    url = "/api/books/" + json.loads(body)["id"]
    assert post(server, url + "/export", {"revision": ""})[0] == 409
    status, body = post(server, url + "/preview", {"placement": placement})
    preview = json.loads(body)
    assert status == 200 and preview["count"] >= 1
    assert "".join(segment["text"] for segment in preview["after"]) == preview["before"]
    hinted = [segment for segment in preview["after"] if "hint" in segment]
    assert hinted
    status, content = post(server, url + "/export", {"revision": preview["revision"]})
    assert status == 200
    copy = tmp_path / "web.epub"
    copy.write_bytes(content)
    profile = tmp_path / "reader.toml"
    profile.write_text(f'placement = "{placement}"')
    cli = tmp_path / "cli.epub"
    report = subprocess.check_output(
        [
            "glossleaf",
            "annotate",
            str(source),
            "--output",
            str(cli),
            "--profile",
            str(profile),
            "--json",
        ]
    )
    assert json.loads(report)["hints"] == preview["count"]
    with ZipFile(copy) as ui_book, ZipFile(cli) as cli_book:
        assert ui_book.namelist() == cli_book.namelist()
        for name in ui_book.namelist():
            assert ui_book.read(name) == cli_book.read(name)


def test_schema_two_translation_matches_the_cli(
    server: web.ReaderServer, tmp_path: Path
) -> None:
    source = tmp_path / "original.epub"
    source.write_bytes(sample_bytes())
    status, body = request(
        server,
        "POST",
        "/api/books",
        source.read_bytes(),
        {"Content-Type": "application/epub+zip"},
    )
    assert status == 201
    url = "/api/books/" + json.loads(body)["id"]
    profile = {
        "schema_version": 2,
        "reading_level": "A1",
        "hint_type": "translate",
        "language": "ar",
    }
    status, body = post(server, url + "/preview", profile)
    preview = json.loads(body)
    assert status == 200 and preview["count"] >= 1
    status, content = post(server, url + "/export", {"revision": preview["revision"]})
    assert status == 200
    copy = tmp_path / "web.epub"
    copy.write_bytes(content)
    config = tmp_path / "reader.toml"
    config.write_text(
        "schema_version = 2\n"
        'reading_level = "A1"\n'
        'hint_type = "translate"\n'
        'language = "ar"\n'
    )
    cli = tmp_path / "cli.epub"
    subprocess.run(
        [
            "glossleaf",
            "annotate",
            str(source),
            "--output",
            str(cli),
            "--profile",
            str(config),
        ],
        check=True,
    )
    assert copy.read_bytes() == cli.read_bytes()


def upload_pronunciation_sample(
    server: web.ReaderServer,
    *,
    body: str,
    chapter_language: str,
    languages: tuple[str, ...],
) -> str:
    tags = "</dc:language><dc:language>".join(languages)
    buffer = BytesIO()
    with ZipFile(BytesIO(sample_bytes())) as sample, ZipFile(buffer, "w") as source:
        for entry in sample.infolist():
            content = sample.read(entry)
            if entry.filename == "book.opf":
                content = content.replace(
                    b">en</dc:language>", f">{tags}</dc:language>".encode()
                )
            if entry.filename == "chapter.xhtml":
                content = content.replace(
                    b'lang="en"', f'lang="{chapter_language}"'.encode()
                )
                content = (
                    content.split(b"<p>", 1)[0]
                    + f"<p>{body}</p></body></html>".encode()
                )
            source.writestr(entry, content)
    status, data = request(
        server,
        "POST",
        "/api/books",
        buffer.getvalue(),
        {"Content-Type": "application/epub+zip"},
    )
    assert status == 201
    return "/api/books/" + str(json.loads(data)["id"])


@pytest.mark.parametrize(
    ("placement", "tag", "body", "language", "readings"),
    [
        ("above", "zh-Hans", "我在重庆银行。", "zh-Latn-pinyin", ["chóng", "qìng"]),
        ("beside", "ko", "서울, 한국.", "ko-Latn", ["seoul", "hanguk"]),
    ],
)
def test_pronunciation_preview_and_export(
    server: web.ReaderServer,
    placement: str,
    tag: str,
    body: str,
    language: str,
    readings: list[str],
) -> None:
    url = upload_pronunciation_sample(
        server, body=body, chapter_language=tag, languages=(tag,)
    )
    settings = {
        "schema_version": 2,
        "hint_type": "pronunciation",
        "placement": placement,
    }
    status, data = post(server, url + "/preview", settings)
    preview = json.loads(data)

    assert status == 200, preview
    assert preview["source_language"] == tag.split("-")[0]
    assert preview["language"] == language
    assert preview["before"] == body
    assert "".join(item["text"] for item in preview["after"]) == body
    previewed = [item["hint"] for item in preview["after"] if "hint" in item]
    assert all(reading in " ".join(previewed).split() for reading in readings)
    assert post(server, url + "/advanced", {"revision": preview["revision"]})[0] == 422

    status, exported = post(server, url + "/export", {"revision": preview["revision"]})
    assert status == 200, exported
    with ZipFile(BytesIO(exported)) as result:
        root = parse_xhtml(result.read("chapter.xhtml"), entry_name="chapter.xhtml")
    element = "rt" if placement == "above" else "span"
    visible_readings = [
        node.text
        for node in root.findall(f".//{{http://www.w3.org/1999/xhtml}}{element}")
        if node.get("lang") == language
    ]
    assert visible_readings == (
        previewed
        if placement == "above"
        else [f" ({reading})" for reading in previewed]
    )

    known_words = [item["text"] for item in preview["after"] if "hint" in item]
    status, data = post(
        server, url + "/preview", {**settings, "known_words": known_words}
    )
    empty = json.loads(data)
    assert status == 200 and empty["count"] == 0
    assert "Check the book language" in empty["message"]
    assert post(server, url + "/export", {"revision": preview["revision"]})[0] == 409


@pytest.mark.parametrize("languages", [("en",), ("zh-Hans", "ko")])
def test_pronunciation_can_recover_from_an_incorrect_book_language(
    server: web.ReaderServer, languages: tuple[str, ...]
) -> None:
    url = upload_pronunciation_sample(
        server, body="서울.", chapter_language="en", languages=languages
    )
    settings = {"schema_version": 2, "hint_type": "pronunciation"}

    status, data = post(server, url + "/preview", {})
    if languages == ("en",):
        assert status == 200 and json.loads(data)["count"] == 0
    else:
        assert status == 422 and "English" in json.loads(data)["error"]
    status, data = post(server, url + "/preview", settings)
    assert status == 422
    assert "Select a pronunciation source language" in json.loads(data)["error"]

    status, data = post(server, url + "/preview", {**settings, "source_language": "ko"})
    preview = json.loads(data)
    assert status == 200
    assert preview["before"] == "서울."
    assert preview["after"] == [{"text": "서울", "hint": "seoul"}, {"text": "."}]


def test_revision_and_zero_hints(server: web.ReaderServer) -> None:
    url = sample_url(server)
    _, first = post(server, url + "/preview", {})
    _, second = post(server, url + "/preview", {"density": "dense"})
    assert json.loads(first)["revision"] != json.loads(second)["revision"]
    assert (
        post(server, url + "/export", {"revision": json.loads(first)["revision"]})[0]
        == 409
    )
    # Suppress all choices in the demo by marking its words as known.
    from glossleaf.archive import Book
    from glossleaf.render import plan_book
    from glossleaf.selection import Profile

    with server.jobs.acquire(url.split("/")[-1]) as job:
        plan = plan_book(Book.read(job.source), Profile(density="dense"))
        words = [c.hint.lemma for c in plan.candidates]
    status, body = post(server, url + "/preview", {"known_words": words})
    assert status == 200 and json.loads(body)["count"] == 0
    assert "reading level" in json.loads(body)["message"]
    assert (
        post(server, url + "/export", {"revision": json.loads(body)["revision"]})[0]
        == 422
    )


def test_serves_only_reader_assets(server: web.ReaderServer) -> None:
    for path, status in [
        ("/", 200),
        ("/static/reader.css", 200),
        ("/static/../web.py", 404),
        ("/private", 404),
        ("/static/%20", 404),
    ]:
        assert request(server, "GET", path)[0] == status
    assert request(server, "GET", "/", headers={"Host": "unrelated.invalid"})[0] == 403
    assert request(server, "POST", "/api/sample", headers={"Origin": "null"})[0] == 403
    assert (
        request(
            server, "POST", "/api/sample", headers={"Sec-Fetch-Site": "cross-site"}
        )[0]
        == 403
    )


def test_container_allows_only_loopback_remapped_ports(tmp_path: Path) -> None:
    with JobStore(tmp_path / "jobs") as store:
        with web.ReaderServer("0.0.0.0", 0, store, container=True) as service:
            thread = threading.Thread(target=service.serve_forever)
            thread.start()
            try:
                assert (
                    request(service, "GET", "/", headers={"Host": "127.0.0.1:49152"})[0]
                    == 200
                )
                assert (
                    request(service, "GET", "/", headers={"Host": "localhost:49152"})[0]
                    == 200
                )
                assert (
                    request(
                        service, "GET", "/", headers={"Host": "outside.invalid:49152"}
                    )[0]
                    == 403
                )
            finally:
                service.shutdown()
                thread.join(timeout=2)


def test_serves_the_shared_locale_catalogue(server: web.ReaderServer) -> None:
    status, body = request(server, "GET", "/api/locales")
    assert status == 200
    listing = json.loads(body)
    catalogue = listing["locales"]
    assert {item["tag"] for item in listing["pronunciation_languages"]} == {"zh", "ko"}
    assert len(catalogue) == 31
    assert catalogue[0] == {
        "tag": "en",
        "autonym": "English",
        "direction": "ltr",
        "offline": True,
    }
    assert {locale["tag"] for locale in catalogue} >= {"ar", "zh-Hans", "zh-Hant"}
    assert (
        next(locale for locale in catalogue if locale["tag"] == "ar")["direction"]
        == "rtl"
    )


def test_bad_inputs(server: web.ReaderServer) -> None:
    url = sample_url(server) + "/preview"
    for path, body, headers, expected in [
        ("/api/books", b"", JSON, 415),
        ("/api/sample", b"x", {}, 400),
        ("/unknown", b"", {}, 404),
        (url, b"", {}, 415),
        (url, b"", {**JSON, "Transfer-Encoding": "identity"}, 411),
        (url, b"", {**JSON, "Content-Length": "x"}, 400),
        (url, b"", {**JSON, "Content-Length": str(web.JSON_LIMIT + 1)}, 413),
        (url, b"{", JSON, 400),
        (url, b"[]", JSON, 400),
        (url, b'{"typo":1}', JSON, 422),
        (url, b'{"known_words":[1]}', JSON, 422),
        (url, b'{"density":"other"}', JSON, 422),
        ("/api/books/absent/preview", b"{}", JSON, 410),
    ]:
        assert request(server, "POST", path, body, headers)[0] == expected
    _, data = request(
        server,
        "POST",
        "/api/books",
        b"bad",
        {"Content-Type": "application/octet-stream"},
    )
    status, error = post(
        server, "/api/books/" + json.loads(data)["id"] + "/preview", {}
    )
    assert status == 422 and "ZIP" in json.loads(error)["error"]


def test_cannot_download_failed_export(
    server: web.ReaderServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    url = sample_url(server)
    _, body = post(server, url + "/preview", {})

    def fail(*args: Any, **kwargs: Any) -> None:
        raise ValidationError("EPUBCheck rejected the generated file.", "rejected")

    monkeypatch.setattr(web, "publish", fail)
    status, data = post(
        server, url + "/export", {"revision": json.loads(body)["revision"]}
    )
    assert status == 422 and "EPUBCheck" in json.loads(data)["error"]


def test_capacity(tmp_path: Path) -> None:
    with JobStore(tmp_path, max_jobs=1, max_bytes=8) as jobs, running(jobs) as service:
        assert request(service, "POST", "/api/sample")[0] == 413
        assert (
            request(
                service,
                "POST",
                "/api/books",
                b"abc",
                {"Content-Type": "application/epub+zip"},
            )[0]
            == 201
        )
        assert (
            request(
                service,
                "POST",
                "/api/books",
                b"abc",
                {"Content-Type": "application/epub+zip"},
            )[0]
            == 429
        )


def test_launch(monkeypatch: pytest.MonkeyPatch) -> None:
    def stop(server: web.ReaderServer) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(web.ReaderServer, "serve_forever", stop)
    assert web.main(["--port", "0"]) == 0
    with pytest.raises(SystemExit):
        web.main(["--bind", "0.0.0.0"])
    assert web.main(["--container", "--bind", "0.0.0.0", "--port", "0"]) == 0
    with pytest.raises(SystemExit):
        web.main(["--port", "65536"])


def test_desktop_launch_opens_loopback_browser(monkeypatch: pytest.MonkeyPatch) -> None:
    opened: list[str] = []

    def stop(server: web.ReaderServer) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(web.ReaderServer, "serve_forever", stop)
    monkeypatch.setattr(web, "open_browser", opened.append)
    assert web.main(["--port", "0"], launch_browser=True) == 0
    assert len(opened) == 1
    assert opened[0].startswith("http://127.0.0.1:")


def test_open_browser_uses_system_browser(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(webbrowser, "open", lambda url: url == "http://localhost/")
    assert web.open_browser("http://localhost/")


def test_web_rejects_public_listener() -> None:
    with pytest.raises(SystemExit):
        web.main(["--bind", "8.8.8.8"])


def test_disk_error(server: web.ReaderServer, monkeypatch: pytest.MonkeyPatch) -> None:
    def failed() -> bytes:
        raise OSError

    monkeypatch.setattr(web, "sample_bytes", failed)
    assert request(server, "POST", "/api/sample")[0] == 503


def test_remove_private_book(server: web.ReaderServer) -> None:
    url = sample_url(server)
    assert request(server, "DELETE", "/unrelated")[0] == 404
    assert request(server, "DELETE", url, headers={"Origin": "null"})[0] == 403
    assert request(server, "DELETE", url) == (204, b"")
    assert post(server, url + "/preview", {})[0] == 410


@pytest.mark.parametrize("failure", [BrokenPipeError(), OSError("read error")])
def test_interrupted_download_sends_one_response(
    server: web.ReaderServer, monkeypatch: pytest.MonkeyPatch, failure: OSError
) -> None:
    def interrupted(*args: object) -> None:
        raise failure

    monkeypatch.setattr(shutil, "copyfileobj", interrupted)
    with pytest.raises(http.client.IncompleteRead) as received:
        request(server, "GET", "/static/reader.css")
    assert received.value.partial == b""


def test_startup_uses_the_bound_address_without_dns(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    def unavailable(host: str) -> str:
        raise AssertionError(f"Unexpected hostname lookup for {host}")

    monkeypatch.setattr(socket, "getfqdn", unavailable)
    with JobStore(tmp_path) as jobs, running(jobs) as server:
        assert server.server_name == "127.0.0.1"
        assert request(server, "GET", "/")[0] == 200
