#!/bin/sh
set -eu

if [ "$#" -eq 0 ] || [ "$#" -gt 2 ] || { [ "$#" -eq 2 ] && [ "$2" != "--browser" ]; }; then
  printf '%s\n' 'Usage: packaging/docker/smoke.sh IMAGE [--browser]' >&2
  exit 64
fi

image=$1
temporary=$(mktemp -d)
container="glossleaf-smoke-$$"
run_as="$(id -u):$(id -g)"
cleanup() {
  docker rm -f "$container" >/dev/null 2>&1 || true
  rm -rf "$temporary"
}
trap cleanup EXIT INT TERM

python3 tests/fixtures/rendering/build_fixture.py --plain --output "$temporary/input.epub"
input_sha=$(shasum -a 256 "$temporary/input.epub" | awk '{print $1}')

docker run --rm --user "$run_as" -v "$temporary:/data" "$image" \
  glossleaf annotate /data/input.epub --output /data/output.epub
test -s "$temporary/output.epub"
test "$(shasum -a 256 "$temporary/input.epub" | awk '{print $1}')" = "$input_sha"
docker run --rm --user "$run_as" -v "$temporary:/data" "$image" \
  epubcheck /data/output.epub >/dev/null

docker run --detach --rm --name "$container" --publish 127.0.0.1::8765 "$image" >/dev/null
host_port=$(docker port "$container" 8765/tcp | sed -n 's/.*:\([0-9][0-9]*\)$/\1/p' | head -n 1)
test -n "$host_port"

python3 - "$host_port" "$temporary/browser-output.epub" <<'PY'
import json
import sys
from time import sleep
from urllib.request import Request, urlopen

base = f"http://127.0.0.1:{sys.argv[1]}/"
for _ in range(30):
    try:
        with urlopen(base, timeout=2) as response:
            assert response.status == 200
        break
    except OSError:
        sleep(1)
else:
    raise SystemExit("container web server did not start")
with urlopen(Request(base + "api/sample", data=b""), timeout=10) as response:
    book = json.load(response)["id"]
request = Request(base + f"api/books/{book}/preview", data=b"{}", headers={"Content-Type": "application/json"})
with urlopen(request, timeout=20) as response:
    preview = json.load(response)
assert preview["count"] >= 1
payload = json.dumps({"revision": preview["revision"]}).encode()
request = Request(
    base + f"api/books/{book}/export",
    data=payload,
    headers={"Content-Type": "application/json"},
)
with urlopen(request, timeout=30) as response:
    assert response.status == 200
    assert response.headers["Content-Type"] == "application/epub+zip"
    exported = response.read()
assert exported[:2] == b"PK"
with open(sys.argv[2], "wb") as output:
    output.write(exported)
PY
test -s "$temporary/browser-output.epub"
docker run --rm --user "$run_as" -v "$temporary:/data" "$image" \
  epubcheck /data/browser-output.epub >/dev/null

if [ "${2-}" = "--browser" ]; then
  node scripts/e2e_browser.mjs "http://127.0.0.1:$host_port/" \
    "$temporary/input.epub" "$temporary/downloads" chromium --sample-only
  for name in sample-keyboard-mobile.epub sample-keyboard-wide.epub; do
    docker run --rm --user "$run_as" -v "$temporary:/data" "$image" \
      epubcheck "/data/downloads/$name"
  done
fi

printf '%s\n' "Container smoke passed for $image"
