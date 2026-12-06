FROM python:3.15-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
RUN addgroup --system app && adduser --system --ingroup app app
# Pinned dependencies first, in their own layer, so code changes rebuild fast
# and every build installs exactly the versions CI tested.
COPY requirements.lock ./
RUN pip install --no-cache-dir -r requirements.lock
COPY pyproject.toml alembic.ini ./
COPY alembic ./alembic
COPY app ./app
RUN pip install --no-cache-dir --no-deps . \
    && mkdir -p /data/media-cache \
    && chown -R app:app /data
ENV MEDIA_CACHE_DIR=/data/media-cache
USER app
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=5s --start-period=20s --retries=5 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/v1/health', timeout=4)" || exit 1
# One process: the media cache, its fillers and live-conversion slots live in
# memory, and the cache directory lock refuses a second owner.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
