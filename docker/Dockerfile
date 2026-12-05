FROM python:3.12-slim
WORKDIR /srv
RUN apt-get update && apt-get install -y --no-install-recommends curl && rm -rf /var/lib/apt/lists/*
COPY requirements/core.txt requirements.txt
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
COPY bambu-convert ./bambu-convert
COPY scripts/common.sh ./scripts/common.sh
COPY printer-buddy.env.example docker/entrypoint.sh ./
# stable or nightly parts (UI, notifications, timelapse)
ARG PB_CHANNEL=stable
# AI detection: off, lite, basic or heavy
ARG PB_AI=off
# notifications: basic or advanced
ARG PB_NOTIFY=basic
# parts taken from nightly while the rest follow PB_CHANNEL, e.g. ui,notify
ARG PB_NIGHTLY=
ENV PB_CHANNEL=$PB_CHANNEL PB_AI=$PB_AI PB_NOTIFY=$PB_NOTIFY PB_NIGHTLY=$PB_NIGHTLY PB_DOCKER=1
COPY requirements/ai.txt requirements/ai-lite.txt ./requirements/
RUN case "$PB_AI" in \
      off) ;; \
      lite) pip install --no-cache-dir -r requirements/ai-lite.txt ;; \
      basic|heavy) pip install --no-cache-dir -r requirements/ai.txt ;; \
      *) echo "PB_AI must be off, lite, basic or heavy" >&2; exit 1 ;; \
    esac
RUN rm -f app/core/notify.py app/media/timelapse.py \
 && printf 'PB_CHANNEL=%s\nPB_NOTIFY=%s\nPB_NIGHTLY=%s\n' "$PB_CHANNEL" "$PB_NOTIFY" "$PB_NIGHTLY" > printer-buddy.env \
 && python app/core/updater.py parts \
 && ln -sf /data/printer-buddy.env printer-buddy.env \
 && ln -s /data/ai data/ai
ENV DB_PATH=/data/monitor.db
VOLUME /data
ENV PORT=8080
EXPOSE 8080
# PORT can be changed at run time (e.g. PORT=8081 in docker-compose.yml)
CMD ["bash", "entrypoint.sh"]
