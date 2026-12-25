FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# Create non-root user for production security
RUN groupadd --gid 1000 appuser && useradd --uid 1000 --gid appuser --shell /bin/bash --create-home appuser

COPY requirements.txt requirements-voice.txt ./
RUN pip install --upgrade pip && pip install -r requirements.txt

# Uncomment or pass INSTALL_VOICE=true at build time to install Pipecat + Sarvam voice stack
ARG INSTALL_VOICE=false
RUN if [ "$INSTALL_VOICE" = "true" ]; then pip install -r requirements-voice.txt; fi

COPY alembic.ini ./
COPY alembic ./alembic
COPY app ./app

RUN chown -R appuser:appuser /app
USER appuser

EXPOSE 8000

CMD ["sh", "-c", "alembic upgrade head && python -m app.scripts.seed && uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers --forwarded-allow-ips=*"]
