# syntax=docker/dockerfile:1
# ADLC readiness lab: scanner + per-part lab + Copilot runtime in one image.
#
#   REPO=/path/to/repo docker compose up --build        then open http://127.0.0.1:8000
#
# Scan only works without any token. For assessments, pass COPILOT_GITHUB_TOKEN (a fine-grained
# personal access token with the Copilot Requests permission) when you start the container.
# The token is read at run time and never stored in the image.

# Any Debian-based Python 3.11+ image works. To use an AF-KLM golden image from Nexus:
#   docker compose build --build-arg BASE_IMAGE=<nexus>/<golden-python-image>:<tag>
ARG BASE_IMAGE=python:3.12-slim
FROM ${BASE_IMAGE}

# Behind a proxy or a Nexus mirror, pass these at build time (docker compose build --build-arg ...).
# HTTPS_PROXY and NO_PROXY are passed through by Docker without being declared.
ARG PIP_INDEX_URL
ARG COPILOT_CLI_DOWNLOAD_BASE_URL

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    COPILOT_CLI_EXTRACT_DIR=/opt/copilot-runtime

# git: the scan reads the history (hotspots, freshness of the context file). Read-only commands only.
RUN apt-get update \
 && apt-get install -y --no-install-recommends git ca-certificates \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY lab/requirements.txt lab/requirements.txt
# The Copilot runtime (~230 MB, platform-specific) is downloaded now, at build time, so the
# container never needs to reach GitHub releases when it starts.
RUN [ -n "$PIP_INDEX_URL" ] || unset PIP_INDEX_URL; \
    [ -n "$COPILOT_CLI_DOWNLOAD_BASE_URL" ] || unset COPILOT_CLI_DOWNLOAD_BASE_URL; \
    pip install -r lab/requirements.txt \
 && python -m copilot download-runtime --in-process \
 && chmod -R a+rX /opt/copilot-runtime

COPY scripts/ scripts/
COPY lab/ lab/

RUN useradd --create-home --uid 10001 lab
USER lab

ENV HOST=0.0.0.0 \
    PORT=8000 \
    ADLC_CONTAINER=1 \
    ADLC_REPO=/repo \
    ADLC_ROOTS=/repo:/repos \
    COPILOT_SKIP_CLI_DOWNLOAD=1

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=10s --start-period=30s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=8)"

WORKDIR /app/lab
CMD ["python", "server.py"]
