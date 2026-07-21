FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# Requirements are copied first so dependency layers cache across code edits.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY adyield ./adyield

# Every service runs from this one image; docker-compose supplies the module
# path per container.
CMD ["uvicorn", "adyield.inventory.main:app", "--host", "0.0.0.0", "--port", "8000"]
