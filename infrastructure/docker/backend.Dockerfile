FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

# Install radclient (freeradius-utils) for RADIUS CoA / Disconnect (UDP 3799) support.
RUN apt-get update \
    && apt-get install -y --no-install-recommends freeradius-utils \
    && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir --upgrade pip

COPY requirements/base.txt requirements/base.txt
RUN pip install --no-cache-dir -r requirements/base.txt

COPY app ./app
COPY migrations ./migrations
COPY alembic.ini ./alembic.ini
COPY pyproject.toml ./pyproject.toml

# Run runtime processes (API, Celery worker/beat, migrations) as least-privilege non-root user.
RUN adduser --disabled-password --gecos "" --uid 10001 wiflow \
    && chown -R wiflow:wiflow /app

USER wiflow

EXPOSE 8000

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
