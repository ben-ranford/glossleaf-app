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
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from time import sleep
from urllib.request import urlopen

ROOT = Path(__file__).parents[1]


class Stub(BaseHTTPRequestHandler):
    requested_models = False

    def log_message(self, format: str, *args: object) -> None:
        pass

    def do_GET(self) -> None:
        if self.path != "/v1/models":
            self.send_error(404)
            return
        type(self).requested_models = True
        body = json.dumps({"data": [{"id": "stub-model"}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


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


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image")
    args = parser.parse_args()
    container = f"glossleaf-e2e-{os.getpid()}"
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

        # Docker reaches the host through its bridge gateway, not host loopback.
        # This transient test-only listener receives requests only from the local
        # container started below.
        with ThreadingHTTPServer(("0.0.0.0", 0), Stub) as stub:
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
                if models != ["stub-model"] or not Stub.requested_models:
                    raise RuntimeError(
                        "Container could not use the isolated LM Studio stub"
                    )
            finally:
                subprocess.run(["docker", "rm", "--force", container], check=False)
                stub.shutdown()


if __name__ == "__main__":
    main()
