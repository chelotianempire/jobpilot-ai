FROM python:3.13-slim

WORKDIR /app

# Non-root runtime user (uid 10001). entrypoint.sh starts as root only to
# boot-seed/chown the data volume, then drops to this user via gosu.
RUN groupadd -g 10001 app && useradd -u 10001 -g app -m -s /bin/sh app

# App code (data/ is a volume — see docker-compose.yml / entrypoint.sh;
# .dockerignore keeps local data, secrets (.env, keys), binaries and
# releases out of the image)
COPY . .

RUN apt-get update \
 && apt-get install -y --no-install-recommends curl ca-certificates gosu \
 && rm -rf /var/lib/apt/lists/* \
 && pip install --no-cache-dir pymupdf python-docx cryptography \
 && chmod +x entrypoint.sh \
 && mkdir -p /app/data \
 && chown app:app /app/data

# JOBPILOT_CLOUD=0: the FULL interactive app online (sign in from anywhere,
# profile/vault/settings/handoffs all work; in-process scheduler scans on
# Settings -> agent interval, approval policy in Settings decides sending).
# Set JOBPILOT_CLOUD=1 for the unattended email-only auto-send pipeline
# instead. JOBPILOT_DATA_KEY (optional) boot-seeds an empty data volume
# from the encrypted cloud-data bundle — see entrypoint.sh.
# JOBPILOT_DATA_DIR (optional) relocates the data folder (must match the
# volume mount). PORT (Render/Railway/Fly) is honoured by main.py too.
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    JOBPILOT_CLOUD=0 \
    JOBPILOT_HOST=0.0.0.0 \
    JOBPILOT_PORT=8765

EXPOSE 8765
VOLUME ["/app/data"]

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s \
  CMD-SHELL python -c "import os,urllib.request; p=os.environ.get('JOBPILOT_PORT') or os.environ.get('PORT') or '8765'; urllib.request.urlopen(f'http://127.0.0.1:{p}/api/health', timeout=3)"

ENTRYPOINT ["sh", "entrypoint.sh"]
CMD ["python", "main.py"]
