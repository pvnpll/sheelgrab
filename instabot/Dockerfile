FROM python:3.12-slim-bookworm
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg ca-certificates libglib2.0-0 libgl1 && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY --chown=65534:65534 bot.py media.py cloud.py inbox.py reel_analysis.py download.html ./
COPY --chown=65534:65534 vendor ./vendor
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
USER 65534
CMD ["uvicorn","bot:app","--host","0.0.0.0","--port","8080","--no-access-log"]
