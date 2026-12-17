FROM python:3.13-slim-trixie AS dependencies

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    libmariadb-dev \
    pkg-config \
    && rm -rf /var/lib/apt/lists/*

RUN python -m venv /opt/venv
COPY requirements.txt /tmp/requirements.txt
RUN /opt/venv/bin/python -m pip install --no-cache-dir --upgrade pip \
    && /opt/venv/bin/python -m pip install --no-cache-dir -r /tmp/requirements.txt \
    && /opt/venv/bin/python -m pip check \
    && touch /tmp/dependencies-ready

# En OpenVZ evitamos RUN simultáneos. Cada marcador debe copiarse antes
# del primer RUN de la siguiente etapa para que BuildKit espere a la anterior.
FROM node:24-alpine AS admin-assets
WORKDIR /assets
COPY package.json package-lock.json ./
COPY --from=dependencies /tmp/dependencies-ready /tmp/dependencies-ready
RUN npm ci
COPY admin.css build-admin-assets.mjs ./
COPY app/templates ./app/templates
RUN npm run build && touch /tmp/admin-assets-ready

FROM python:3.13-slim-trixie AS runtime

# Set environment variables
ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
ENV FLASK_ENV=production
ENV PROMETHEUS_MULTIPROC_DIR=/tmp/prometheus_multiproc_dir
ENV PATH="/opt/venv/bin:$PATH"

# Set work directory
WORKDIR /app

COPY --from=admin-assets /tmp/admin-assets-ready /tmp/admin-assets-ready
RUN rm /tmp/admin-assets-ready \
    && apt-get update && apt-get install -y --no-install-recommends \
    libmariadb3 \
    curl \
    && rm -rf /var/lib/apt/lists/*

COPY --from=dependencies /opt/venv /opt/venv

# Copy project
COPY . .
COPY --from=admin-assets /assets/app/static/admin ./app/static/admin

# Make entrypoint executable
RUN chmod +x /app/entrypoint.sh

# Expose port
EXPOSE 5000

# Admitir tráfico solo cuando la base tenga las columnas que usa la reserva.
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD curl -f "http://127.0.0.1:${PORT:-5000}/ready" || exit 1

# Run entrypoint
ENTRYPOINT ["/app/entrypoint.sh"]
