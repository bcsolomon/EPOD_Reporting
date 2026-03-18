FROM python:3.12-slim

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY epod_engine.py .
COPY app.py .
COPY templates/ templates/

RUN mkdir -p /app/profiles
RUN useradd -m appuser && chown -R appuser /app
USER appuser

EXPOSE 5001

# 4 workers + 2 threads each = 8 concurrent requests
# Session data is in Redis so all workers share state correctly
CMD ["gunicorn", "--bind", "0.0.0.0:5001", "--workers", "4", "--threads", "2", "--timeout", "120", "app:app"]
