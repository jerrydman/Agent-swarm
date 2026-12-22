FROM python:3.12-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt gunicorn

COPY *.py .
COPY entrypoint.sh .
RUN chmod +x entrypoint.sh

ENV PORT=3000
EXPOSE 3000

# entrypoint.sh syncs docs from S3 (if DOCS_S3_BUCKET is set) into /data,
# then execs gunicorn (not the Flask dev server) -- 2 workers is enough
# since each slash command just acks and hands off to a background thread;
# gunicorn itself never blocks on the swarm run.
CMD ["./entrypoint.sh"]
