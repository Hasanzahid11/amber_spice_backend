# Production ASGI image: daphne serves HTTP + websockets
FROM python:3.14-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/opt/venv/bin:$PATH"

# System deps for PostgreSQL client
RUN apt-get update && apt-get install -y --no-install-recommends \
    libpq5 \
    curl \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Copy deps first for better layer caching (BOM-safe install)
COPY requirements_unix.txt /app/
RUN sed 's/^\xef\xbb\xbf//' requirements_unix.txt > requirements_clean.txt \
    && pip install --no-cache-dir -r requirements_clean.txt \
    && rm -f requirements_clean.txt

# Copy project files
COPY . /app/

EXPOSE 8000

# Default: migrate then run daphne (daphne 4.x has no manage.py command; use
# the standalone CLI). Override in compose for celery.
CMD ["sh", "-c", "python manage.py migrate --noinput && daphne -b 0.0.0.0 -p 8000 config.asgi:application"]
