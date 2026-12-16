# Cadence in a container.
#
# A note on the trade-off: on a 1 GB VPS, running natively (deploy/install.sh)
# is the better choice — Docker's daemon costs 60-90 MB you could spend on a
# reel render. Use this if your host is container-only, or if you want the
# isolation enough to pay for it.
#
#   docker compose -f deploy/docker-compose.yml up -d

FROM node:22-bookworm-slim AS hf
ENV PUPPETEER_SKIP_DOWNLOAD=1 \
    NODE_ENV=production
RUN npm install -g "hyperframes@0.9.7" && npm cache clean --force

FROM python:3.12-slim AS base

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    DEBIAN_FRONTEND=noninteractive \
    PUPPETEER_SKIP_DOWNLOAD=1 \
    PUPPETEER_EXECUTABLE_PATH=/usr/bin/chromium \
    HYPERFRAMES_BROWSER_PATH=/usr/bin/chromium

COPY --from=hf /usr/local/bin/node /usr/local/bin/node
COPY --from=hf /usr/local/lib/node_modules/hyperframes /usr/local/lib/node_modules/hyperframes

# ffmpeg + Chromium + Node 22 binary for HyperFrames studio cinema Reels in single container.
RUN ln -sf /usr/local/lib/node_modules/hyperframes/bin/hyperframes.mjs /usr/local/bin/hyperframes \
 && chmod +x /usr/local/bin/hyperframes \
 && apt-get update \
 && apt-get install -y --no-install-recommends \
      ffmpeg chromium \
      fonts-liberation fonts-dejavu-core fonts-noto-color-emoji \
      curl ca-certificates unzip dumb-init \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Optional local Kokoro-82M (af_heart) TTS. Stored in /opt/kokoro so a mounted
# /app/data volume does not hide the model weights on redeploy.
ARG INSTALL_KOKORO=0
RUN if [ "$INSTALL_KOKORO" = "1" ]; then \
      pip install --no-cache-dir kokoro-onnx soundfile \
      && mkdir -p /opt/kokoro \
      && curl -fsSL -o /opt/kokoro/kokoro-v1.0.fp16.onnx \
           "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/kokoro-v1.0.fp16.onnx" \
      && curl -fsSL -o /opt/kokoro/voices-v1.0.bin \
           "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/voices-v1.0.bin" ; \
    fi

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

RUN useradd --system --create-home --uid 10001 cadence \
 && mkdir -p /app/data/media /app/data/music /app/data/backups /app/data/previews \
 && chown -R cadence:cadence /app/data /app/cadence/assets
USER cadence

# NOTE: there is deliberately no `VOLUME ["/app/data"]` here.
#
# A bare VOLUME makes Docker create an ANONYMOUS volume when the deployment
# does not mount anything itself. That looks like persistence and is not:
# a platform that recreates the container on each deploy — Dokploy does —
# attaches a brand-new anonymous volume, so the database comes back empty and
# every connected account disappears. The failure is silent, because an empty
# database is indistinguishable from a first run.
#
# Persistence must be declared by whatever runs the image, so that a missing
# mount is a visible omission rather than a volume that quietly resets:
#
#   compose:  volumes: [ cadence-data:/app/data ]
#   Dokploy:  Advanced → Volumes → mount a named volume or host path at
#             /app/data  (for a Compose service, a ../files/... bind mount)
#
# cadence/persistence.py checks at startup that the directory actually came
# back, and restores from the newest backup when it did not.
EXPOSE 8080

ENV CADENCE_HOST=0.0.0.0 \
    CADENCE_PORT=8080 \
    CADENCE_DB_PATH=/app/data/cadence.db \
    CADENCE_MEDIA_DIR=/app/data/media

HEALTHCHECK --interval=60s --timeout=8s --start-period=25s --retries=3 \
  CMD curl -fsS http://127.0.0.1:8080/health || exit 1

ENTRYPOINT ["dumb-init", "--"]
CMD ["python", "run.py", "serve"]
