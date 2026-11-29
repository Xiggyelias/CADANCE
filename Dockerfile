# Cadence in a container.
#
# A note on the trade-off: on a 1 GB VPS, running natively (deploy/install.sh)
# is the better choice — Docker's daemon costs 60-90 MB you could spend on a
# reel render. Use this if your host is container-only, or if you want the
# isolation enough to pay for it.
#
#   docker compose -f deploy/docker-compose.yml up -d

FROM python:3.12-slim AS base

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1

# ffmpeg is the only heavy dependency; fonts-dejavu is the typography fallback.
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      ffmpeg fonts-dejavu-core curl ca-certificates unzip \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Inter, for slides that look designed rather than defaulted.
RUN mkdir -p cadence/assets/fonts && \
    (curl -fsSL -o /tmp/inter.zip \
      "https://github.com/rsms/inter/releases/download/v4.0/Inter-4.0.zip" \
     && unzip -qo /tmp/inter.zip -d /tmp/inter \
     && find /tmp/inter -name 'Inter-Bold.ttf'     -exec cp {} cadence/assets/fonts/ \; -quit \
     && find /tmp/inter -name 'Inter-SemiBold.ttf' -exec cp {} cadence/assets/fonts/ \; -quit \
     && find /tmp/inter -name 'Inter-Medium.ttf'   -exec cp {} cadence/assets/fonts/ \; -quit \
     && find /tmp/inter -name 'Inter-Regular.ttf'  -exec cp {} cadence/assets/fonts/ \; -quit \
     || echo "Inter unavailable — falling back to DejaVu") \
 && rm -rf /tmp/inter /tmp/inter.zip

COPY . .

RUN useradd --system --uid 10001 cadence \
 && mkdir -p /app/data/media /app/data/music /app/data/backups /app/data/previews \
 && chown -R cadence:cadence /app/data
USER cadence

VOLUME ["/app/data"]
EXPOSE 8080

ENV CADENCE_HOST=0.0.0.0 \
    CADENCE_PORT=8080 \
    CADENCE_DB_PATH=/app/data/cadence.db \
    CADENCE_MEDIA_DIR=/app/data/media

HEALTHCHECK --interval=60s --timeout=8s --start-period=25s --retries=3 \
  CMD curl -fsS http://127.0.0.1:8080/health || exit 1

CMD ["python", "run.py", "serve"]
