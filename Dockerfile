# Copyright 2026 The sidecar developers
# SPDX-License-Identifier: MIT

FROM python:3.13-alpine

# The server uses the standard library only, so there is nothing to install.
RUN adduser -D -u 10001 sidecar
WORKDIR /app
COPY src/sidecar /app/sidecar

USER sidecar
ENV SIDECAR_DATA=/data \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1
VOLUME /data
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s CMD \
    python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/healthz', timeout=3)"
CMD ["python", "-m", "sidecar", "serve"]
