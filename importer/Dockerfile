FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /srv

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Includes the page templates in app/templates.
COPY app ./app
RUN mkdir -p /data

EXPOSE 8000
# One import makes several Grocy calls per row, each allowed 15 seconds, so the
# worker timeout must be far longer than gunicorn's 30-second default.
CMD ["gunicorn", "--bind", "0.0.0.0:8000", "--workers", "2", "--timeout", "3600", "app.web:from_env()"]
