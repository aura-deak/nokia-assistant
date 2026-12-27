FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1

WORKDIR /app

COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

COPY . /app
RUN useradd -m -u 1000 app \
    && chmod +x /app/docker-entrypoint.sh \
    && mkdir -p /app/data/novels /app/config.d \
    && chown -R app:app /home/app

EXPOSE 8000
VOLUME ["/app/data", "/app/config.d"]

ENTRYPOINT ["/app/docker-entrypoint.sh"]
CMD ["gunicorn", "app:app", "--workers", "1", "--worker-class", "gthread", \
     "--threads", "4", "--bind", "0.0.0.0:8000", "--timeout", "120", \
     "--access-logfile", "-", "--error-logfile", "-"]
