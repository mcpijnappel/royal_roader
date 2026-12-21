FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DATA_DIR=/data \
    OUTPUT_DIR=/bookdrop \
    PORT=8080 \
    TZ=UTC

ARG CHROME_STORE_URL=""
ENV CHROME_STORE_URL=${CHROME_STORE_URL}

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
COPY extension ./extension

RUN mkdir -p /data /bookdrop && chmod 777 /data /bookdrop

EXPOSE 8080
VOLUME ["/data", "/bookdrop"]

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD python -c "import os, urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\", \"8080\")}/health', timeout=3)"

CMD ["python", "-m", "app.entrypoint"]
