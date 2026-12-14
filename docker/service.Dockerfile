FROM python:3.14.7-slim
WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

ARG SERVICE
COPY libs/ libs/
COPY services/${SERVICE}/ services/${SERVICE}/
RUN pip install --no-cache-dir --no-deps \
      libs/desk-pricing libs/desk-runtime libs/desk-domain services/${SERVICE}

RUN useradd --system --uid 10001 --no-create-home --shell /usr/sbin/nologin app \
    && install -d -o app -g app /var/log/trading
USER app

ENV SERVICE_NAME=${SERVICE}
HEALTHCHECK --interval=10s --timeout=5s --retries=5 --start-period=20s CMD \
  python -c "import os, urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ[\"SERVICE_PORT\"]}/health/ready', timeout=3)"
CMD ["sh", "-c", "exec \"$SERVICE_NAME\""]
