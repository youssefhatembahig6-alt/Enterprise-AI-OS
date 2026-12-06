# syntax=docker/dockerfile:1
# One backend image runs the API, Celery worker, Celery beat (scheduler) and the
# one-shot migrate/seed commands. Dependencies install from the hashed lockfile.
FROM python:3.13.7-slim-bookworm AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONPATH=/app \
    MPLBACKEND=Agg \
    MPLCONFIGDIR=/app/.matplotlib
# Report PDF attachments: Pango/HarfBuzz for WeasyPrint, and local fonts only (nothing is
# fetched while rendering). Noto Sans for Latin text, Noto Sans Arabic and Noto Naskh
# Arabic for Arabic; every other Noto script is removed to keep the image small. DejaVu
# Sans Mono is the monospace face for evidence hashes.
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz-subset0 fontconfig \
        fonts-noto-core fonts-dejavu-core \
    && find /usr/share/fonts/truetype/noto -type f \
        ! -name 'NotoSans-*' ! -name 'NotoSansArabic-*' ! -name 'NotoNaskhArabic-*' -delete \
    && fc-cache -f \
    && rm -rf /var/lib/apt/lists/*
RUN groupadd --gid 10001 app && useradd --uid 10001 --gid app --create-home app
WORKDIR /app
COPY requirements.lock ./
RUN pip install --require-hashes --no-deps -r requirements.lock
COPY pyproject.toml alembic.ini ./
COPY app ./app
COPY fixtures ./fixtures
RUN mkdir -p /app/var /app/.matplotlib && chown app:app /app/var /app/.matplotlib
USER app
# Build Matplotlib's font cache now, so the first report draft does not pay for it.
RUN python -c "import matplotlib.font_manager as f; f.findfont('Noto Sans Arabic', fallback_to_default=False)"
EXPOSE 8000
CMD ["uvicorn", "app.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--no-server-header"]

# The test image is backend/Dockerfile.test (repository-root context, see compose.yaml).
