FROM python:3.12-slim

WORKDIR /app

# Dependencies come from the checked-in, hash-pinned lock file (regenerate it with the
# command at the top of requirements.lock), so an unchanged commit builds the same image.
COPY requirements.lock ./
RUN pip install --no-cache-dir --require-hashes -r requirements.lock

COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir --no-deps .

# Run unprivileged. The only writable location is /data, used by the standalone SQLite
# default; mount a named volume there (docker run -v todo-kalender-data:/data ...).
# Docker Compose overrides the database URL to use PostgreSQL instead.
RUN useradd --system --uid 10001 --home-dir /nonexistent --shell /usr/sbin/nologin app \
    && mkdir -p /data \
    && chown app:app /data
ENV TODO_KALENDER_DATABASE_URL=sqlite+aiosqlite:////data/todo_kalender.db
VOLUME ["/data"]
USER app

EXPOSE 8000

CMD ["uvicorn", "todo_kalender.main:app", "--host", "0.0.0.0", "--port", "8000"]
