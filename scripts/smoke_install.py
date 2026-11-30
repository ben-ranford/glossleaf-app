"""Exercise both distributions away from the source checkout."""

import json
import selectors
import signal
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.request import Request, urlopen


def check_web(executable: Path, root: Path) -> None:
    """Start the installed server and exercise its packaged assets and demo."""
    with subprocess.Popen(
        [executable, "--port", "0"], cwd=root, stdout=subprocess.PIPE, text=True
    ) as server:
        try:
            assert server.stdout is not None
            with selectors.DefaultSelector() as selector:
                selector.register(server.stdout, selectors.EVENT_READ)
                if not selector.select(timeout=20):
                    raise RuntimeError("Installed web server did not start")
            url = server.stdout.readline().strip().removeprefix("Open ")
            for route in ["", "static/reader.js", "static/reader.css"]:
                with urlopen(url + route, timeout=10) as response:
                    if not response.read():
                        raise RuntimeError(f"Missing installed web asset: {route}")
            with urlopen(Request(url + "api/sample", data=b""), timeout=10) as created:
                identifier = json.load(created)["id"]
            preview = Request(
                f"{url}api/books/{identifier}/preview",
                data=b"{}",
                headers={"Content-Type": "application/json"},
            )
            with urlopen(preview, timeout=20) as result:
                if json.load(result)["count"] < 1:
                    raise RuntimeError("Installed sample produced no hints")
        finally:
            server.send_signal(signal.SIGINT)
            server.wait(timeout=20)


def main() -> None:
    artifacts = [Path(arg).resolve() for arg in sys.argv[1:]]
    if len(artifacts) != 2:
        raise SystemExit("Pass the wheel and source archive to smoke_install.py")
    fixture = Path("tests/fixtures/rendering/build_fixture.py").resolve()
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        source = root / "plain.epub"
        subprocess.run(
            [sys.executable, str(fixture), "--plain", "--output", str(source)],
            check=True,
        )
        for index, artifact in enumerate(artifacts):
            environment = root / f"environment-{index}"
            subprocess.run(
                ["uv", "venv", "--python", sys.executable, environment], check=True
            )
            subprocess.run(
                [
                    "uv",
                    "pip",
                    "install",
                    "--python",
                    environment / "bin/python",
                    artifact,
                ],
                check=True,
                cwd=root,
            )
            output = root / f"annotated-{index}.epub"
            subprocess.run(
                [environment / "bin/glossleaf", "annotate", source, "--output", output],
                cwd=root,
                check=True,
            )
            check_web(environment / "bin/glossleaf-web", root)
            if not output.is_file():
                raise RuntimeError(f"{artifact.name} produced no output")


if __name__ == "__main__":
    main()
