FROM python:3.12-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt gunicorn

COPY *.py .

ENV PORT=3000
EXPOSE 3000

# gunicorn, not the Flask dev server, for production use. 2 workers is enough --
# each slash command just acks and hands off to a background thread; gunicorn
# itself never blocks on the swarm run.
CMD ["gunicorn", "--bind", "0.0.0.0:3000", "--workers", "2", "--timeout", "120", "slack_bot:app"]
