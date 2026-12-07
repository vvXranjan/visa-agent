# Visa Agent: one container, data in /data (mount a persistent volume there).
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    VISA_AGENT_DATA_DIR=/data VISA_AGENT_RULES_DIR=/app/rules VISA_AGENT_STRICT_RULES=1

# tesseract reads passport photos on Linux servers
RUN apt-get update && apt-get install -y --no-install-recommends tesseract-ocr && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
COPY rules ./rules
RUN pip install --no-cache-dir ".[ocr-tesseract]"

RUN useradd --create-home app && mkdir -p /data && chown app /data
USER app
VOLUME ["/data"]
EXPOSE 8000
HEALTHCHECK CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health')"
CMD ["uvicorn", "visa_agent.api:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--workers", "2"]
