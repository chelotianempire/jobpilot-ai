FROM python:3.13-slim

WORKDIR /app

# App code (data/ is a volume — see docker-compose.yml / entrypoint.sh;
# .dockerignore keeps local data, binaries and releases out of the image)
COPY . .

RUN apt-get update \
 && apt-get install -y --no-install-recommends curl ca-certificates \
 && rm -rf /var/lib/apt/lists/* \
 && pip install --no-cache-dir pymupdf python-docx cryptography \
 && chmod +x entrypoint.sh

# JOBPILOT_CLOUD=0: the FULL interactive app online (sign in from anywhere,
# profile/vault/settings/handoffs all work; in-process scheduler scans on
# Settings -> agent interval, approval policy in Settings decides sending).
# Set JOBPILOT_CLOUD=1 for the unattended email-only auto-send pipeline
# instead. JOBPILOT_DATA_KEY (optional) boot-seeds an empty data volume
# from the encrypted cloud-data bundle — see entrypoint.sh.
ENV PYTHONUNBUFFERED=1 \
    JOBPILOT_CLOUD=0 \
    JOBPILOT_HOST=0.0.0.0 \
    JOBPILOT_PORT=8765

EXPOSE 8765
VOLUME ["/app/data"]

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8765/api/health', timeout=3)" || exit 1

ENTRYPOINT ["sh", "entrypoint.sh"]
CMD ["python", "main.py"]
