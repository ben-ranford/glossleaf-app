# syntax=docker/dockerfile:1
FROM python:3.11-alpine3.23@sha256:3e6740f02c2a48bfcf675c39ae0f456153667d9d87c1e5bb2e13ff848dba307f

ARG EPUBCHECK_VERSION=5.4.0
ARG EPUBCHECK_SHA256=33350c61038e71dfb3d45a76aed04bf5481e6d5500cb780f6e98db8bbd15a28c
ARG VERSION=1.1.0
ARG SOURCE_SHA=unknown
ARG BUILD_DATE=unknown
ARG SOURCE_URL=https://github.com/ben-ranford/glossleaf-app

LABEL org.opencontainers.image.title="Glossleaf" \
      org.opencontainers.image.description="Local EPUB vocabulary hints" \
      org.opencontainers.image.source="${SOURCE_URL}" \
      org.opencontainers.image.revision="${SOURCE_SHA}" \
      org.opencontainers.image.created="${BUILD_DATE}" \
      org.opencontainers.image.version="${VERSION}" \
      org.opencontainers.image.licenses="MIT"

# EPUBCheck needs the JAR and its sibling lib directory. The wrapper exposes
# the same `epubcheck` command used by source and Homebrew installations.
RUN apk add --no-cache openjdk21-jre-headless curl unzip \
    && addgroup -S glossleaf \
    && adduser -S -G glossleaf -h /var/lib/glossleaf glossleaf \
    && mkdir -p /opt/epubcheck /data /var/lib/glossleaf /tmp/glossleaf \
    && chmod 1777 /tmp/glossleaf \
    && chown -R glossleaf:glossleaf /data /var/lib/glossleaf /tmp/glossleaf

RUN curl --fail --location --retry 3 --output /tmp/epubcheck.zip \
      "https://github.com/w3c/epubcheck/releases/download/v${EPUBCHECK_VERSION}/epubcheck-${EPUBCHECK_VERSION}.zip" \
    && echo "${EPUBCHECK_SHA256}  /tmp/epubcheck.zip" | sha256sum -c - \
    && unzip -q /tmp/epubcheck.zip -d /opt/epubcheck \
    && printf '%s\n' '#!/bin/sh' "exec java -jar /opt/epubcheck/epubcheck-${EPUBCHECK_VERSION}/epubcheck.jar \"\$@\"" > /usr/local/bin/epubcheck \
    && chmod 0755 /usr/local/bin/epubcheck \
    && rm /tmp/epubcheck.zip

WORKDIR /build
COPY --from=ghcr.io/astral-sh/uv:0.6.10@sha256:57da96c4557243fc0a732817854084e81af9393f64dc7d172f39c16465b5e2ba /uv /uvx /bin/
ENV UV_PROJECT_ENVIRONMENT=/opt/venv \
    VIRTUAL_ENV=/opt/venv \
    PATH="/opt/venv/bin:${PATH}"
COPY LICENSE pyproject.toml uv.lock README.md THIRD_PARTY_NOTICES.md ./
COPY src ./src
RUN uv sync --frozen --no-dev --no-editable \
    && mkdir -p /usr/local/share/licenses/glossleaf \
    && cp LICENSE THIRD_PARTY_NOTICES.md /usr/local/share/licenses/glossleaf/ \
    && rm -f /bin/uv /bin/uvx \
    && rm -rf /build

ENV HOME=/var/lib/glossleaf \
    TMPDIR=/tmp/glossleaf \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    GLOSSLEAF_LMSTUDIO_BASE_URL=http://host.docker.internal:1234/v1 \
    GLOSSLEAF_OLLAMA_BASE_URL=http://host.docker.internal:11434

USER glossleaf:glossleaf
WORKDIR /data
VOLUME ["/data"]
EXPOSE 8765
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD python -c 'from urllib.request import urlopen; urlopen("http://127.0.0.1:8765/", timeout=3).read(1)' || exit 1

# The wildcard listener is allowed only through Glossleaf's explicit container flag.
CMD ["glossleaf-web", "--container", "--bind", "0.0.0.0", "--port", "8765"]
