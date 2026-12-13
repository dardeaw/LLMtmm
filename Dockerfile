FROM python:3.12-slim

# libmediainfo: videoFormat / audioCodec for the renamer (small, ~10MB)
RUN apt-get update && apt-get install -y --no-install-recommends libmediainfo0v5 tzdata \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
COPY static ./static
COPY version.txt ./version.txt

ENV TMMWEB_DATA=/data \
    TMM_IMPORT_DIR=/tmm_data \
    TZ=Asia/Taipei \
    PYTHONUNBUFFERED=1

# same uid/gid as the TMM container (USER_ID=1000, GROUP_ID=100) so written files keep the same owner
USER 1000:100
EXPOSE 4100
HEALTHCHECK --interval=60s --timeout=5s CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:4100/api/health')"
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "4100", "--workers", "1"]
