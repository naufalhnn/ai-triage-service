FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

COPY requirements.txt .
RUN pip install -r requirements.txt

COPY app ./app

RUN useradd --uid 10001 --no-log-init --create-home appuser
USER appuser

EXPOSE 8000
# app.* logs (LOG_LEVEL) and uvicorn logs both go to the container output.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
