# Chaptarr import automation

Glossleaf can annotate new Chaptarr EPUB imports with its offline dictionary.
It writes a new EPUB to a separate output tree. It never changes, replaces, or
uploads the Chaptarr source file. This first integration handles new EPUB
imports only; upgrades and non-EPUB media are ignored.

The receiver is for a trusted, private Docker network. Do not publish its port
to a host or the internet.

## Build and run

Build the image from a Glossleaf checkout:

```sh
docker build -t glossleaf:local .
```

Add this service to the same Compose project as Chaptarr, or attach an existing
Chaptarr service to the `books-internal` network. Put a strong printable-ASCII
webhook password in a private `.env` file or export it in the shell that runs
Compose; do not commit that file.

```sh
printf 'GLOSSLEAF_CHAPTARR_PASSWORD=%s\n' "replace-with-a-private-secret" >> .env
```

Use the same host library directory that Chaptarr exposes as `/ebooks`, but
mount it read-only in the Glossleaf receiver. Mount a different, writable
directory for annotated copies. Set `PUID` and `PGID` to a host user that can
write the output directory. The input does not need write permission.

```yaml
services:
  glossleaf-chaptarr:
    image: glossleaf:local
    user: "${PUID}:${PGID}"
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

This overrides the image's normal browser command and its port-8765 health
check. The receiver listens on port 8766 and reports health at `GET /health`.
Do not add a `ports:` entry: Chaptarr reaches the receiver by its service name
on `books-internal`.

Create the output directory first and make it writable by `PUID:PGID`. For
example, on Linux:

```sh
install -d -m 0750 -o "$(id -u)" -g "$(id -g)" /srv/glossleaf/annotated
PUID="$(id -u)" PGID="$(id -g)" docker compose up -d glossleaf-chaptarr
```

Keep the input and output directories separate. The receiver rejects unsafe
paths, but dedicated mounts and ordinary host file permissions remain the
operator's protection boundary.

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
connectivity only; it has no EPUB file and does not make an annotated copy.
Chaptarr can warn that this private receiver URL is not public. Acknowledge that
warning only when the URL is the trusted receiver on `books-internal`; do not
disable Chaptarr's address safeguards.
Ensure the Chaptarr container also joins `books-internal` and that its imported
book paths use the `/ebooks` prefix. Change `GLOSSLEAF_CHAPTARR_PATH_PREFIX`
only when Chaptarr reports a different container path.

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
