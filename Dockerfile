FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

# libgl1 and libglib2.0-0: DeepFace needs them for the OpenCV it brings along
RUN apt-get update \
    && apt-get install -y --no-install-recommends libpq5 libgl1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

RUN python manage.py collectstatic --noinput

# ArcFace's and RetinaFace's weights, so the first check-in does not wait for them
RUN python manage.py download_face_models

EXPOSE 8000

CMD ["daphne", "-b", "0.0.0.0", "-p", "8000", "menisoft_backend.asgi:application"]
