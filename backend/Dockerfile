# syntax=docker/dockerfile:1
FROM python:3.12-slim AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app
COPY pyproject.toml ./
COPY onechat ./onechat
RUN pip install .
COPY alembic.ini ./
COPY migrations ./migrations
RUN useradd --system --uid 10001 onechat && mkdir -p /data/files /data/public && chown -R onechat /data
USER onechat

FROM base AS api
EXPOSE 8000

# The worker converts and reads documents: LibreOffice for legacy Office/RTF/ODT, Tesseract (Bangla + English)
# and poppler (pdftoppm) for scanned pages.
FROM base AS worker
USER root
RUN apt-get update && apt-get install -y --no-install-recommends \
      libreoffice-writer-nogui libreoffice-calc-nogui libreoffice-impress-nogui \
      tesseract-ocr tesseract-ocr-ben tesseract-ocr-eng poppler-utils \
    && rm -rf /var/lib/apt/lists/*
USER onechat
