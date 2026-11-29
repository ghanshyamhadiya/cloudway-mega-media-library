FROM debian:12-slim

ARG MEGACMD_DEB_URL=https://mega.nz/linux/repo/Debian_12/amd64/megacmd-Debian_12_amd64.deb

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    LANG=C.UTF-8

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        ca-certificates \
        curl \
        ffmpeg \
        python3 \
        python3-pip \
        wget \
    && wget --no-verbose -O /tmp/megacmd.deb "${MEGACMD_DEB_URL}" \
    && apt-get install -y --no-install-recommends /tmp/megacmd.deb \
    && rm -f /tmp/megacmd.deb \
    && apt-get purge -y --auto-remove wget \
    && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir --break-system-packages \
        "fastapi==0.116.1" \
        "httpx==0.28.1" \
        "pydantic==2.11.7" \
        "uvicorn==0.35.0"

RUN groupadd --system --gid 10001 mega \
    && useradd --system --uid 10001 --gid mega --create-home --home-dir /home/mega --shell /usr/sbin/nologin mega \
    && mkdir -p /data \
    && chown mega:mega /data \
    && chmod 700 /data

WORKDIR /srv
COPY app.py ./app.py

USER mega
ENV HOME=/home/mega \
    MEGA_DATA_ROOT=/data

EXPOSE 8100

HEALTHCHECK --interval=15s --timeout=5s --start-period=10s --retries=5 \
    CMD curl -sf http://127.0.0.1:8100/health || exit 1

CMD ["python3", "-m", "uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8100"]
