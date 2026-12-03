# Chaptarr import automation

Glossleaf can annotate new Chaptarr EPUB imports with its offline dictionary.
It writes a new EPUB to a separate output tree. It never changes, replaces, or
uploads the Chaptarr source file. Glossleaf handles new EPUB imports and
ignores Chaptarr upgrade events and non-EPUB media.

The receiver is for a trusted, private Docker network. Do not publish its port
to a host or the internet.

## Run with Docker Compose

Use `ghcr.io/ben-ranford/glossleaf:1.0.1` for Linux AMD64 or ARM64. Add the
receiver service and the `books-internal` network to your Chaptarr Compose
project. Set `GLOSSLEAF_CHAPTARR_PASSWORD` to a strong printable ASCII password
in a private `.env` file or export it in the shell that runs Compose. Keep the
password out of version control.

Replace the example host paths with your library and output paths. Mount the
same host library that Chaptarr exposes as `/ebooks` read-only in the receiver.
Mount a separate writable directory for annotated copies. Set `PUID` and
`PGID` to a host user that can read the library and write the output directory.

```yaml
services:
  glossleaf-chaptarr:
    image: ghcr.io/ben-ranford/glossleaf:1.0.1
    user: "${PUID:?Set PUID}:${PGID:?Set PGID}"
    command:
      - glossleaf-chaptarr
      - --container
      - --bind
      - 0.0.0.0
      - --port
      - "8766"
    environment:
      GLOSSLEAF_CHAPTARR_PASSWORD: "${GLOSSLEAF_CHAPTARR_PASSWORD:?Set the Chaptarr webhook password}"
      GLOSSLEAF_CHAPTARR_INPUT_ROOT: /books
      GLOSSLEAF_CHAPTARR_OUTPUT_ROOT: /annotated
      GLOSSLEAF_CHAPTARR_PATH_PREFIX: /ebooks
      # Optional: a local offline-only Glossleaf profile inside the image.
      # GLOSSLEAF_CHAPTARR_PROFILE: /config/reader.toml
    volumes:
      - /srv/chaptarr/ebooks:/books:ro
      - /srv/glossleaf/annotated:/annotated
      # If GLOSSLEAF_CHAPTARR_PROFILE is set, mount that local profile read-only.
      # - ./reader.toml:/config/reader.toml:ro
    networks:
      - books-internal
    healthcheck:
      test:
        - CMD
        - python
        - -c
        - >-
          from urllib.request import urlopen;
          urlopen('http://127.0.0.1:8766/health', timeout=3).read()
      interval: 30s
      timeout: 5s
      retries: 3
      start_period: 10s

networks:
  books-internal:
    internal: true
```

Add `books-internal` to the existing Chaptarr service. Keep its current
networks so Chaptarr can still reach its indexers and download clients. If
Chaptarr uses the implicit default network, list `default` explicitly when
you add `books-internal`.

```yaml
services:
  chaptarr:
    networks:
      - default
      - books-internal
```

Keep the Glossleaf receiver on `books-internal` only. Chaptarr reaches the
receiver by its service name on that network. Do not add a `ports:` entry.
The receiver listens on port 8766 and reports readiness at `GET /health`.

Create the output directory first and make it writable by `PUID:PGID`. For
example, on Linux:

```sh
export PUID="$(id -u)" PGID="$(id -g)"
sudo install -d -m 0750 -o "$PUID" -g "$PGID" /srv/glossleaf/annotated
docker compose up -d chaptarr glossleaf-chaptarr
docker compose ps glossleaf-chaptarr
```

If your Chaptarr service has a different name, use that name in the command.
Wait for `glossleaf-chaptarr` to report `healthy` before you configure the webhook.

To test a local Glossleaf build, run `docker build -t glossleaf:local .` from
the Glossleaf checkout. Set `image: glossleaf:local` in the receiver service,
then run the same Compose commands from the Chaptarr project.

## Update an existing receiver

Keep your existing library and output mounts, profile, webhook and password.
Change the Glossleaf image tag to `1.0.1`, then run these commands from
the Chaptarr Compose project.

```sh
docker compose pull glossleaf-chaptarr
docker compose up -d glossleaf-chaptarr
docker compose ps glossleaf-chaptarr
```

When the receiver reports `healthy`, use **Test** in Chaptarr. If Chaptarr
sends an import again, Glossleaf skips EPUBs already in the output directory.

## Connect Chaptarr

Set `GLOSSLEAF_CHAPTARR_PASSWORD` to a private printable-ASCII secret and use
the same value in Chaptarr. In Chaptarr, open **Settings**, then **Connect**,
add a **Webhook**, and configure:

| Setting | Value |
| --- | --- |
| URL | `http://glossleaf-chaptarr:8766/chaptarr` |
| Method | `POST` |
| Username | `glossleaf` |
| Password | The `GLOSSLEAF_CHAPTARR_PASSWORD` value |
| On Release Import | Enabled |
| On Upgrade | Disabled |

Save the webhook and use **Test**. A successful Test checks authenticated
connectivity. It does not send an EPUB or make an annotated copy.
Chaptarr can warn that this private receiver URL is not public. Acknowledge that
warning only when the URL is the trusted receiver on `books-internal`; do not
disable Chaptarr's address safeguards.
Make sure the imported book paths use the `/ebooks` prefix. If Chaptarr uses
a different library path inside its container, set
`GLOSSLEAF_CHAPTARR_PATH_PREFIX` to that path.

## Results and retries

Each Release Import request is synchronous. The receiver has a bounded work
time so Chaptarr can receive a result before its request timeout. It processes
at most four distinct EPUBs from one event and validates every generated EPUB
with EPUBCheck before it is published.

The output mirrors the source path under `GLOSSLEAF_CHAPTARR_OUTPUT_ROOT`.
For example, `/ebooks/Author/Book.epub` becomes
`/annotated/Author/Book.epub`. Existing regular output files are left intact,
so retrying an event after a timeout or partial error is safe: completed books
are skipped and remaining books can finish. If no offline hints are selected,
the receiver leaves no output file.

Do not configure an advanced provider in `GLOSSLEAF_CHAPTARR_PROFILE`; the
receiver accepts offline profiles only. Keep the password and receiver network
private, and inspect Chaptarr's event result before retrying a failed import.
