"""Exercise the Alpine container with isolated mounts and a local LM Studio stub."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path
from time import sleep
from urllib.request import Request, urlopen

from e2e_chaptarr import exercise as exercise_chaptarr
from e2e_lmstudio_stub import LMStudioStub

ROOT = Path(__file__).parents[1]


def run(*command: str) -> None:
    subprocess.run(command, check=True)


def available_url(container: str) -> str:
    for _ in range(30):
        port = subprocess.run(
            ["docker", "port", container, "8765/tcp"],
            check=True,
            text=True,
            capture_output=True,
        ).stdout.strip()
        if port:
            host_port = port.rsplit(":", 1)[1]
            url = f"http://127.0.0.1:{host_port}/"
            try:
                with urlopen(url, timeout=2) as response:
                    if response.status == 200:
                        return url
            except OSError:
                pass
        sleep(1)
    raise RuntimeError("Docker web server did not become available")


def chaptarr_url(container: str) -> str:
    for _ in range(30):
        port = subprocess.run(
            ["docker", "port", container, "8766/tcp"],
            check=True,
            text=True,
            capture_output=True,
        ).stdout.strip()
        if port:
            url = f"http://127.0.0.1:{port.rsplit(':', 1)[1]}/"
            try:
                with urlopen(url + "health", timeout=2) as response:
                    if response.status == 200 and json.load(response) == {
                        "status": "ok"
                    }:
                        return url
            except OSError:
                pass
        sleep(1)
    raise RuntimeError("Docker Chaptarr receiver did not become available")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image")
    args = parser.parse_args()
    container = f"glossleaf-e2e-{os.getpid()}"
    chaptarr_container = f"glossleaf-chaptarr-e2e-{os.getpid()}"
    with tempfile.TemporaryDirectory(prefix="glossleaf-docker-e2e-") as temporary:
        root = Path(temporary)
        source_dir = root / "source"
        output_dir = root / "output"
        source_dir.mkdir()
        output_dir.mkdir()
        source = source_dir / "original.epub"
        run(
            sys.executable,
            str(ROOT / "tests/fixtures/rendering/build_fixture.py"),
            "--plain",
            "--output",
            str(source),
        )
        original_hash = hashlib.sha256(source.read_bytes()).digest()
        user = f"{os.getuid()}:{os.getgid()}"
        run(
            "docker",
            "run",
            "--rm",
            "--user",
            user,
            "--mount",
            f"type=bind,source={source_dir},target=/input,readonly",
            "--mount",
            f"type=bind,source={output_dir},target=/output",
            args.image,
            "glossleaf",
            "annotate",
            "/input/original.epub",
            "--output",
            "/output/annotated.epub",
        )
        if hashlib.sha256(source.read_bytes()).digest() != original_hash:
            raise RuntimeError("Container CLI changed the original EPUB")
        annotated = output_dir / "annotated.epub"
        if not annotated.is_file() or not annotated.read_bytes().startswith(b"PK"):
            raise RuntimeError("Container CLI did not write an EPUB")
        run(
            "docker",
            "run",
            "--rm",
            "--user",
            user,
            "--mount",
            f"type=bind,source={output_dir},target=/output,readonly",
            args.image,
            "epubcheck",
            "/output/annotated.epub",
        )

        chaptarr_output = root / "chaptarr-output"
        chaptarr_output.mkdir()
        relative_book = Path("library") / source.name
        (source_dir / relative_book.parent).mkdir()
        source.rename(source_dir / relative_book)
        chaptarr_password = "e2e-password"

        def validate_chaptarr(path: Path) -> None:
            run(
                "docker",
                "run",
                "--rm",
                "--user",
                user,
                "--mount",
                f"type=bind,source={path.parent},target=/output,readonly",
                args.image,
                "epubcheck",
                f"/output/{path.name}",
            )

        try:
            run(
                "docker",
                "run",
                "--detach",
                "--rm",
                "--name",
                chaptarr_container,
                "--user",
                user,
                "--health-cmd",
                "python -c 'from urllib.request import urlopen; "
                'urlopen("http://127.0.0.1:8766/health", timeout=3).read(1)\'',
                "--publish",
                "127.0.0.1::8766",
                "--mount",
                f"type=bind,source={source_dir},target=/input,readonly",
                "--mount",
                f"type=bind,source={chaptarr_output},target=/output",
                "--env",
                f"GLOSSLEAF_CHAPTARR_PASSWORD={chaptarr_password}",
                "--env",
                "GLOSSLEAF_CHAPTARR_INPUT_ROOT=/input",
                "--env",
                "GLOSSLEAF_CHAPTARR_OUTPUT_ROOT=/output",
                args.image,
                "glossleaf-chaptarr",
                "--container",
                "--bind",
                "0.0.0.0",
                "--port",
                "8766",
            )
            exercise_chaptarr(
                chaptarr_url(chaptarr_container),
                password=chaptarr_password,
                input_root=source_dir,
                output_root=chaptarr_output,
                relative_book=relative_book,
                validate=validate_chaptarr,
            )
        finally:
            subprocess.run(["docker", "rm", "--force", chaptarr_container], check=False)

        # Docker reaches the host through its bridge gateway, not host loopback.
        # This transient test-only listener receives requests only from the local
        # container started below.
        LMStudioStub.requested_models = False
        LMStudioStub.requested_chat = False
        with ThreadingHTTPServer(("0.0.0.0", 0), LMStudioStub) as stub:
            thread = threading.Thread(target=stub.serve_forever, daemon=True)
            thread.start()
            try:
                run(
                    "docker",
                    "run",
                    "--detach",
                    "--rm",
                    "--name",
                    container,
                    "--add-host",
                    "host.docker.internal:host-gateway",
                    "--publish",
                    "127.0.0.1::8765",
                    "--env",
                    f"GLOSSLEAF_LMSTUDIO_BASE_URL=http://host.docker.internal:{stub.server_port}/v1",
                    "--env",
                    "GLOSSLEAF_LMSTUDIO_MODEL=stub-model",
                    args.image,
                )
                url = available_url(container)
                with urlopen(url + "api/lmstudio/models", timeout=10) as response:
                    models = json.load(response)["models"]
                if models != ["stub-model"] or not LMStudioStub.requested_models:
                    raise RuntimeError(
                        "Container could not use the isolated LM Studio stub"
                    )
                with urlopen(
                    Request(url + "api/sample", data=b""), timeout=10
                ) as response:
                    identifier = json.load(response)["id"]
                settings = {
                    "schema_version": 3,
                    "reading_level": "A1",
                    "hint_type": "define",
                    "language": "en",
                    "advanced": {
                        "enabled": True,
                        "provider": "lmstudio",
                        "model": "stub-model",
                    },
                }
                preview_request = Request(
                    url + f"api/books/{identifier}/preview",
                    data=json.dumps(settings).encode(),
                    headers={"Content-Type": "application/json"},
                )
                with urlopen(preview_request, timeout=20) as response:
                    revision = json.load(response)["revision"]
                advanced_request = Request(
                    url + f"api/books/{identifier}/advanced",
                    data=json.dumps({"revision": revision}).encode(),
                    headers={"Content-Type": "application/json"},
                )
                with urlopen(advanced_request, timeout=20) as response:
                    advanced = json.load(response)["advanced"]
                    if (
                        advanced["provider_requests"] < 1
                        or advanced["provider_accepted"] < 1
                    ):
                        raise RuntimeError("Container did not dispatch Advanced hints")
                if not LMStudioStub.requested_chat:
                    raise RuntimeError("Container did not dispatch the LM Studio stub")
            finally:
                subprocess.run(["docker", "rm", "--force", container], check=False)
                stub.shutdown()


if __name__ == "__main__":
    main()
