# The decision service: one image for the poller and the decider (see docker-compose.yml).
#   docker compose build              build it
#   docker run --rm stonks-decision-service --help
FROM python:3.13-slim

# PYTHONUNBUFFERED: print each line at once, so "docker compose logs" isn't minutes behind.
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# The packages first, so changing the code doesn't reinstall them
COPY requirements.txt ./
RUN pip install -r requirements.txt

COPY decision_service ./decision_service

# A non-root user by default, as Kubernetes expects. docker-compose.yml runs the containers
# as root instead, because a Windows folder mounted in may not be writable by another user.
RUN useradd --create-home --uid 10001 app && mkdir -p /app/data && chown app /app/data
USER app

# exec form: Python is process 1 and receives Docker's SIGTERM itself, then stops cleanly
ENTRYPOINT ["python", "-m", "decision_service"]
CMD ["--help"]
