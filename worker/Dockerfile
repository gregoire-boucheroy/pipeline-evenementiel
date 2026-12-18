# syntax=docker/dockerfile:1

# --- Stage 1 : builder -------------------------------------------------------
# Dépendances installées dans un venv isolé : seul /opt/venv passe dans l'image finale.
FROM python:3.12.16-slim-trixie AS builder
WORKDIR /build
RUN python -m venv /opt/venv
COPY requirements.txt .
# --no-compile et pip retiré du venv : même gain de taille que l'API (voir api/Dockerfile)
RUN /opt/venv/bin/pip install --no-cache-dir --disable-pip-version-check --no-compile -r requirements.txt \
    && /opt/venv/bin/pip uninstall --yes --disable-pip-version-check pip

# --- Stage 2 : image finale --------------------------------------------------
FROM python:3.12.16-slim-trixie
ENV PATH=/opt/venv/bin:$PATH \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

# Utilisateur non-root d'UID/GID fixes (10001), comme l'API
RUN groupadd --system --gid 10001 app \
    && useradd --system --no-log-init --uid 10001 --gid 10001 --no-create-home --shell /usr/sbin/nologin app

WORKDIR /app
COPY --from=builder /opt/venv /opt/venv
COPY worker.py .

USER 10001:10001
EXPOSE 9100

# Le worker n'a pas de route HTTP métier : il est sain tant que son serveur de métriques répond
HEALTHCHECK --interval=10s --timeout=3s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import sys, urllib.request; sys.exit(urllib.request.urlopen('http://127.0.0.1:9100/metrics', timeout=2).status != 200)"]

# Forme exec : python est PID 1 et reçoit directement SIGTERM (arrêt propre, voir stop())
CMD ["python", "worker.py"]
