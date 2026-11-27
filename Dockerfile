FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app

# Dependencies first, so changing code does not reinstall them.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app

# Run as an ordinary user. Only /data is writable by it.
RUN useradd --uid 10001 --no-create-home broker \
 && mkdir /data && chown broker /data
USER 10001

# Defaults for the container. Mount a volume at /data to keep the data.
ENV API_HOST=0.0.0.0 \
    DATABASE_URL=sqlite:////data/broker.db \
    PROVIDER_DATABASE_URL=sqlite:////data/provider.db
VOLUME /data
EXPOSE 8000

HEALTHCHECK --interval=15s --timeout=3s --start-period=10s CMD \
  ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/readyz', timeout=2)"]

CMD ["python", "-m", "app.main"]
