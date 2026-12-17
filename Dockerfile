FROM python:3.13-slim

WORKDIR /app

# App code (data/ is a volume — see docker-compose.yml)
COPY . .

RUN pip install --no-cache-dir pymupdf python-docx

ENV PYTHONUNBUFFERED=1 \
    JOBPILOT_CLOUD=1 \
    JOBPILOT_HOST=0.0.0.0 \
    JOBPILOT_PORT=8765

EXPOSE 8765
VOLUME ["/app/data"]

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8765/api/health', timeout=3)" || exit 1

CMD ["python", "main.py"]
