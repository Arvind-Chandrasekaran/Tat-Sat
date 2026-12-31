# Build from the repository root, because the app needs database/models.py:
#   docker build -f post_creator/Dockerfile -t post-creator .
FROM python:3.14.4-slim

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1


# We create a new working directory within the container called srv/ (short for server)
WORKDIR /srv

# We manually copy all the files we need. So dockerignore is not needed but just as safety added here. 
COPY post_creator/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY database/models.py .
COPY post_creator/app app


# Server runs as a user privlidged codebase within the container and not as admin privilidged
# create user app 
RUN useradd --no-create-home --shell /usr/sbin/nologin app 
# activate user app 
USER app

# Railway sets PORT. exec lets uvicorn receive the stop signal and finish open requests.
CMD ["sh", "-c", "exec uvicorn app.main:create_app --factory --host 0.0.0.0 --port ${PORT:-8000}"]
