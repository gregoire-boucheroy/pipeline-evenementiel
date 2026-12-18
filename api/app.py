"""API HTTP du pipeline : reçoit des fichiers, les dépose dans S3 et publie un job dans SQS.

Contrat : voir docs/CONTRAT.md (source de vérité partagée avec le worker).
"""

import json
import os
import threading
import uuid
from datetime import UTC, datetime
from decimal import Decimal

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from flask import Flask, Response, jsonify, request
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest
from werkzeug.utils import secure_filename

APP_VERSION = os.environ.get("APP_VERSION", "dev")
BUCKET_NAME = os.environ.get("BUCKET_NAME", "uploads")
QUEUE_NAME = os.environ.get("QUEUE_NAME", "jobs")
TABLE_NAME = os.environ.get("TABLE_NAME", "results")
SECRETS_DIR = os.environ.get("SECRETS_DIR", "/run/secrets")

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 10 * 1024 * 1024  # 10 Mo max par fichier

# --- Métriques Prometheus -----------------------------------------------------
UPLOADS = Counter("uploads_total", "Nombre de fichiers déposés avec succès (POST /upload -> 202)")
HTTP_REQUESTS = Counter("http_requests_total", "Requêtes HTTP reçues par l'API", ["route", "code"])
UPLOAD_BYTES = Histogram(
    "upload_bytes",
    "Taille des fichiers déposés, en octets",
    buckets=(100, 1_000, 10_000, 100_000, 500_000, 1_000_000, 5_000_000, 10_000_000),
)

# Erreurs « Floci injoignable ou ressource absente » : l'API répond 503 au lieu de planter en 500
AWS_ERRORS = (BotoCoreError, ClientError)


def read_secret(name, env_var):
    """Lit un Docker secret (/run/secrets/<name>), sinon la variable d'environnement."""
    try:
        with open(os.path.join(SECRETS_DIR, name), encoding="utf-8") as f:
            return f.read().strip()
    except FileNotFoundError:
        return os.environ.get(env_var)


# Une session boto3 n'est pas thread-safe et gunicorn sert les requêtes avec 4 threads :
# chaque thread garde donc sa propre session ET ses propres clients, créés au premier appel
# puis réutilisés (recréer 3 clients à chaque /upload coûtait ~36 ms par requête).
_local = threading.local()


def aws(service, kind="client"):
    """Client (ou ressource) boto3 pointant vers Floci, créé une fois par thread puis réutilisé."""
    if getattr(_local, "session", None) is None:
        _local.session = boto3.session.Session()
        _local.clients = {}
    if (service, kind) not in _local.clients:
        factory = _local.session.client if kind == "client" else _local.session.resource
        _local.clients[(service, kind)] = factory(
            service,
            endpoint_url=os.environ.get("AWS_ENDPOINT_URL"),
            region_name=os.environ.get("AWS_DEFAULT_REGION", "us-east-1"),
            aws_access_key_id=read_secret("aws_access_key_id", "AWS_ACCESS_KEY_ID"),
            aws_secret_access_key=read_secret("aws_secret_access_key", "AWS_SECRET_ACCESS_KEY"),
            config=Config(connect_timeout=2, read_timeout=5, retries={"max_attempts": 2}),
        )
    return _local.clients[(service, kind)]


def to_json(item):
    """DynamoDB renvoie les nombres en Decimal : on les convertit en int."""
    return {k: int(v) if isinstance(v, Decimal) else v for k, v in item.items()}


@app.after_request
def count_request(response):
    route = request.url_rule.rule if request.url_rule is not None else "unknown"
    HTTP_REQUESTS.labels(route=route, code=str(response.status_code)).inc()
    return response


def unavailable():
    """Réponse du contrat quand Floci (S3, DynamoDB ou SQS) ne répond pas."""
    return jsonify(error="stockage indisponible, réessayez plus tard"), 503


@app.errorhandler(413)
def too_large(_err):
    return jsonify(error="fichier trop volumineux (10 Mo maximum)"), 413


@app.get("/healthz")
def healthz():
    # Les trois ressources dont POST /upload a besoin. Ne vérifier que le bucket laissait l'API
    # « healthy » alors que 100 % des dépôts échouaient en 503 (incident #46 : table supprimée).
    checks = (
        (f"bucket {BUCKET_NAME}", lambda: aws("s3").head_bucket(Bucket=BUCKET_NAME)),
        (f"table {TABLE_NAME}", lambda: aws("dynamodb").describe_table(TableName=TABLE_NAME)),
        (f"queue {QUEUE_NAME}", lambda: aws("sqs").get_queue_url(QueueName=QUEUE_NAME)),
    )
    for resource, check in checks:
        try:
            check()
        except AWS_ERRORS as exc:
            app.logger.warning("healthz : %s injoignable ou absente (%s)", resource, exc)
            return jsonify(status="error", version=APP_VERSION, failed=resource), 503
    return jsonify(status="ok", version=APP_VERSION), 200


@app.post("/upload")
def upload():
    file = request.files.get("file")
    if file is None or not file.filename:
        return jsonify(error="champ multipart 'file' manquant"), 400
    data = file.read()
    job_id = str(uuid.uuid4())
    filename = secure_filename(file.filename) or "fichier"
    key = f"{job_id}/{filename}"
    now = datetime.now(UTC).isoformat()

    # Ordre imposé par le contrat : S3 -> DynamoDB (PENDING) -> SQS.
    # Le message n'est publié qu'une fois le fichier et le statut écrits : le worker ne peut
    # donc jamais recevoir un job dont le fichier ou l'item n'existe pas encore.
    item = {"job_id": job_id, "status": "PENDING", "filename": filename, "submitted_at": now}
    try:
        aws("s3").put_object(Bucket=BUCKET_NAME, Key=key, Body=data)
        table = aws("dynamodb", "resource").Table(TABLE_NAME)
        table.put_item(Item=item)
    except AWS_ERRORS as exc:
        app.logger.error("upload %s : échec de l'écriture dans Floci (%s)", job_id, exc)
        return unavailable()

    try:
        sqs = aws("sqs")
        queue_url = sqs.get_queue_url(QueueName=QUEUE_NAME)["QueueUrl"]
        message = {"job_id": job_id, "bucket": BUCKET_NAME, "key": key, "submitted_at": now}
        sqs.send_message(QueueUrl=queue_url, MessageBody=json.dumps(message))
    except AWS_ERRORS as exc:
        # L'item PENDING existe déjà mais aucun worker ne recevra ce job : on le passe en FAILED
        # pour que la base reste cohérente (le client reçoit 503 et doit redéposer).
        app.logger.error("upload %s : publication SQS impossible (%s), job marqué FAILED", job_id, exc)
        try:
            table.put_item(Item={**item, "status": "FAILED", "error": "publication SQS impossible, dépôt à refaire"})
        except AWS_ERRORS as write_exc:
            app.logger.error("upload %s : impossible d'écrire FAILED (%s)", job_id, write_exc)
        return unavailable()

    UPLOADS.inc()
    UPLOAD_BYTES.observe(len(data))
    app.logger.info("upload %s : %s (%d octets) en attente de traitement", job_id, filename, len(data))
    return jsonify(job_id=job_id), 202


@app.get("/status/<job_id>")
def status(job_id):
    try:
        item = aws("dynamodb", "resource").Table(TABLE_NAME).get_item(Key={"job_id": job_id}).get("Item")
    except AWS_ERRORS as exc:
        app.logger.error("status %s : lecture DynamoDB impossible (%s)", job_id, exc)
        return unavailable()
    if item is None:
        return jsonify(error=f"job {job_id} inconnu"), 404
    return jsonify(to_json(item)), 200


@app.get("/metrics")
def metrics():
    return Response(generate_latest(), mimetype=CONTENT_TYPE_LATEST)
