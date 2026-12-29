FROM python:3.12-slim

WORKDIR /srv/app

COPY pyproject.toml ./
COPY app ./app
RUN pip install --no-cache-dir . \
    && useradd --system --uid 1000 --home-dir /srv/app --shell /usr/sbin/nologin appuser \
    && mkdir -p /srv/app/data \
    && chown -R appuser:appuser /srv/app

USER appuser

EXPOSE 8000

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
