# Build from the repository root, because the models live in database/:
#   docker build -f post_creator/Dockerfile .
FROM python:3.14-slim

WORKDIR /srv
COPY post_creator/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Only these are copied, so no .env file can end up in the image.
COPY database/models.py ./models.py
COPY post_creator/app ./app

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
RUN useradd --system --no-create-home app
USER app

# exec makes uvicorn receive SIGTERM, so in-flight requests finish on redeploy.
CMD ["sh", "-c", "exec uvicorn app.main:create_app --factory --host 0.0.0.0 --port ${PORT:-8000} --no-access-log --timeout-graceful-shutdown 20"]
