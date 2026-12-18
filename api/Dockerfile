# syntax=docker/dockerfile:1

# --- Stage 1 : builder -------------------------------------------------------
# Installe les dépendances dans un venv isolé : seul /opt/venv sera copié dans l'image finale
# (pas de cache pip, pas de fichiers de build).
FROM python:3.12.16-slim-trixie AS builder
WORKDIR /build
RUN python -m venv /opt/venv
COPY requirements.txt .
# --no-compile : pas de .pyc dans l'image (~14 Mo). Avec PYTHONDONTWRITEBYTECODE et le système de
# fichiers en lecture seule, Python compile les modules en mémoire au démarrage.
# pip est ensuite retiré du venv (~13 Mo) : il ne sert qu'à l'installation.
RUN /opt/venv/bin/pip install --no-cache-dir --disable-pip-version-check --no-compile -r requirements.txt \
    && /opt/venv/bin/pip uninstall --yes --disable-pip-version-check pip

# --- Stage 2 : image finale --------------------------------------------------
FROM python:3.12.16-slim-trixie
ARG APP_VERSION=1.0.0
ENV APP_VERSION=$APP_VERSION \
    PATH=/opt/venv/bin:$PATH \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

# Utilisateur non-root d'UID/GID fixes (10001) : identique en compose, en Swarm et dans le durcissement
RUN groupadd --system --gid 10001 app \
    && useradd --system --no-log-init --uid 10001 --gid 10001 --no-create-home --shell /usr/sbin/nologin app

WORKDIR /app
COPY --from=builder /opt/venv /opt/venv
COPY app.py .

USER 10001:10001
EXPOSE 8000

# Pas de curl dans l'image slim : le healthcheck utilise Python (déjà présent)
HEALTHCHECK --interval=10s --timeout=3s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import sys, urllib.request; sys.exit(urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=2).status != 200)"]

# --worker-tmp-dir /dev/shm : gunicorn reste fonctionnel avec un système de fichiers en lecture seule
CMD ["gunicorn", "--bind", "0.0.0.0:8000", "--workers", "1", "--threads", "4", "--worker-tmp-dir", "/dev/shm", "--access-logfile", "-", "app:app"]
