FROM python:3.12-slim-bookworm
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg tzdata ca-certificates openssl \
    && rm -rf /var/lib/apt/lists/* \
    && ffmpeg -hide_banner -encoders 2>/dev/null | grep -q libopus
RUN pip install --no-cache-dir --only-binary=:all: 'numpy==2.2.6'
WORKDIR /app
COPY nvr/ ./nvr/
COPY web/ ./web/
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 NVR_DATA=/config NVR_ROOTS=/recordings \
    NVR_LIVE=/live NVR_WEB=/app/web NVR_PORT=8099 NVR_SEGMENT_SECONDS=60 TZ=Etc/UTC
EXPOSE 8099/tcp
CMD ["python3", "-B", "-m", "nvr.supervisor", "web"]
