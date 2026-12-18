"""Worker du pipeline : consomme la queue SQS, analyse le fichier S3, écrit le résultat dans DynamoDB.

Contrat : voir docs/CONTRAT.md (source de vérité partagée avec l'API).
"""

import hashlib
import json
import logging
import os
import signal
import time
from datetime import UTC, datetime

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError
from prometheus_client import Counter, Histogram, start_http_server

BUCKET_NAME = os.environ.get("BUCKET_NAME", "uploads")
QUEUE_NAME = os.environ.get("QUEUE_NAME", "jobs")
TABLE_NAME = os.environ.get("TABLE_NAME", "results")
METRICS_PORT = int(os.environ.get("METRICS_PORT", "9100"))
SECRETS_DIR = os.environ.get("SECRETS_DIR", "/run/secrets")
# Doit valoir le maxReceiveCount de la RedrivePolicy posée par infra/init/init-aws.sh
MAX_RECEIVE_COUNT = int(os.environ.get("MAX_RECEIVE_COUNT", "3"))

logging.basicConfig(level=logging.INFO, format="%(asctime)s worker %(levelname)s %(message)s")
log = logging.getLogger("worker")

JOBS_PROCESSED = Counter("jobs_processed_total", "Jobs traités avec succès (item DONE)")
JOBS_FAILED = Counter("jobs_failed_total", "Jobs en échec : FAILED définitif ou message remis en queue (-> DLQ)")
PROCESSING_SECONDS = Histogram(
    "job_processing_seconds",
    "Durée de traitement d'un message (téléchargement S3 + calcul + écriture DynamoDB)",
    buckets=(0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10),
)

# Codes S3 qui signifient « l'objet n'existera jamais » : inutile de réessayer
MISSING_OBJECT_CODES = {"NoSuchKey", "NoSuchBucket", "404", "NotFound"}


class PermanentError(Exception):
    """Erreur définitive (fichier absent...) : inutile de réessayer le message."""

    def __init__(self, reason, job=None):
        super().__init__(reason)
        self.job = job or {}


running = True


def stop(signum, _frame):
    """SIGTERM (docker stop, rolling update) : on finit le message en cours puis on sort."""
    global running
    log.info("signal %s reçu, arrêt après le message en cours", signum)
    running = False


def read_secret(name, env_var):
    """Lit un Docker secret (/run/secrets/<name>), sinon la variable d'environnement."""
    try:
        with open(os.path.join(SECRETS_DIR, name), encoding="utf-8") as f:
            return f.read().strip()
    except FileNotFoundError:
        return os.environ.get(env_var)


def aws(service, kind="client"):
    """Crée un client (ou une ressource) boto3 pointant vers Floci."""
    factory = boto3.client if kind == "client" else boto3.resource
    return factory(
        service,
        endpoint_url=os.environ.get("AWS_ENDPOINT_URL"),
        region_name=os.environ.get("AWS_DEFAULT_REGION", "us-east-1"),
        aws_access_key_id=read_secret("aws_access_key_id", "AWS_ACCESS_KEY_ID"),
        aws_secret_access_key=read_secret("aws_secret_access_key", "AWS_SECRET_ACCESS_KEY"),
        config=Config(connect_timeout=2, read_timeout=15, retries={"max_attempts": 2}),
    )


def now_iso():
    return datetime.now(UTC).isoformat()


def compute_stats(data):
    """Calcule les statistiques du contrat pour le contenu `data` (bytes)."""
    text = data.decode("utf-8", errors="replace")  # un binaire ne fait jamais planter le calcul
    return {
        "lines": len(text.splitlines()),
        "words": len(text.split()),
        "bytes": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
    }


def job_item(job, status, **fields):
    """Item DynamoDB complet d'un job, au format du contrat (les champs vides sont omis).

    put_item remplace l'item entier : submitted_at (écrit par l'API) est donc recopié depuis le message.
    """
    item = {
        "job_id": job["job_id"],
        "status": status,
        "filename": job.get("key", "").rsplit("/", 1)[-1],
        "submitted_at": job.get("submitted_at"),
        "processed_at": now_iso(),
        **fields,
    }
    return {k: v for k, v in item.items() if v not in (None, "")}


def process(body, s3, table):
    """Traite un message SQS. Lève PermanentError si le job ne pourra jamais réussir."""
    # JSON invalide ou champ manquant : l'exception remonte, le message sera retenté puis
    # déplacé en DLQ par la redrive policy (maxReceiveCount=3).
    job = json.loads(body)
    job_id, key = job["job_id"], job["key"]
    bucket = job.get("bucket", BUCKET_NAME)
    try:
        data = s3.get_object(Bucket=bucket, Key=key)["Body"].read()
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") in MISSING_OBJECT_CODES:
            raise PermanentError(f"fichier introuvable : s3://{bucket}/{key}", job) from exc
        raise  # erreur passagère (Floci indisponible...) : retry
    stats = compute_stats(data)
    table.put_item(Item=job_item(job, "DONE", **stats))
    log.info("job %s DONE : %d lignes, %d mots, %d octets", job_id, stats["lines"], stats["words"], stats["bytes"])


def receive_count(message):
    """Nombre de réceptions du message (attribut ApproximateReceiveCount), 0 si inconnu."""
    try:
        return int(message.get("Attributes", {}).get("ApproximateReceiveCount", 0))
    except (TypeError, ValueError):
        return 0


def mark_failed_before_dlq(body, exc, table):
    """Dernière réception avant la DLQ : si le job_id est lisible, l'item passe en FAILED.

    Sans ça, l'item resterait PENDING pour toujours alors que le message part en DLQ.
    update_item (et pas put_item) : on garde filename et submitted_at écrits par l'API,
    même si le message est incomplet. La condition ne marque que les jobs déposés par l'API
    (l'item existe) et jamais un job déjà DONE.
    """
    try:
        job = json.loads(body)
    except ValueError:
        return  # JSON illisible : pas de job_id, le message part en DLQ sans item à marquer
    if not isinstance(job, dict) or not isinstance(job.get("job_id"), str) or not job["job_id"]:
        return
    reason = f"message illisible après {MAX_RECEIVE_COUNT} tentatives, déplacé en DLQ ({type(exc).__name__})"
    try:
        table.update_item(
            Key={"job_id": job["job_id"]},
            UpdateExpression="SET #s = :failed, #e = :error, processed_at = :now",
            # sans attribute_exists, update_item créerait un item FAILED « fantôme » pour un job_id inconnu
            ConditionExpression="attribute_exists(job_id) AND #s <> :done",
            # status et error sont des mots réservés DynamoDB (voir docs/CONTRAT.md)
            ExpressionAttributeNames={"#s": "status", "#e": "error"},
            ExpressionAttributeValues={":failed": "FAILED", ":error": reason, ":now": now_iso(), ":done": "DONE"},
        )
        log.warning("job %s FAILED : %s", job["job_id"], reason)
    except ClientError as write_exc:
        if write_exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            # cas prévu par la condition, pas une panne : simple information
            log.info("job %s non marqué FAILED avant la DLQ : inconnu de l'API ou déjà DONE", job["job_id"])
        else:
            log.error("impossible de marquer le job %s FAILED avant la DLQ : %s", job["job_id"], write_exc)
    except Exception as write_exc:  # noqa: BLE001
        log.error("impossible de marquer le job %s FAILED avant la DLQ : %s", job["job_id"], write_exc)


def handle(message, sqs, queue_url, s3, table):
    """Traite un message et décide de son sort : supprimé, FAILED, ou retenté (→ DLQ)."""
    receipt = message["ReceiptHandle"]
    try:
        with PROCESSING_SECONDS.time():
            process(message["Body"], s3, table)
        sqs.delete_message(QueueUrl=queue_url, ReceiptHandle=receipt)
        JOBS_PROCESSED.inc()
    except PermanentError as exc:
        log.warning("job %s FAILED : %s", exc.job.get("job_id"), exc)
        JOBS_FAILED.inc()
        try:
            table.put_item(Item=job_item(exc.job, "FAILED", error=str(exc)))
            sqs.delete_message(QueueUrl=queue_url, ReceiptHandle=receipt)
        except Exception as write_exc:  # noqa: BLE001
            # FAILED non enregistré : on laisse le message revenir (visibility timeout) pour réessayer
            log.error("impossible d'enregistrer l'échec du job %s : %s", exc.job.get("job_id"), write_exc)
    except Exception as exc:  # noqa: BLE001 - le worker ne doit jamais planter à cause d'un message
        log.warning("message %s en échec (%s: %s), remis en queue", message.get("MessageId"), type(exc).__name__, exc)
        JOBS_FAILED.inc()
        if receive_count(message) >= MAX_RECEIVE_COUNT:
            mark_failed_before_dlq(message["Body"], exc, table)
        try:
            # Visibilité à 0 : re-livré immédiatement ; après 3 réceptions, SQS l'envoie en DLQ
            sqs.change_message_visibility(QueueUrl=queue_url, ReceiptHandle=receipt, VisibilityTimeout=0)
        except Exception as vis_exc:  # noqa: BLE001
            log.error("change_message_visibility impossible : %s", vis_exc)


def get_queue_url(sqs):
    """Attend que la queue existe (l'init infra peut être en retard au démarrage)."""
    while running:
        try:
            return sqs.get_queue_url(QueueName=QUEUE_NAME)["QueueUrl"]
        except Exception as exc:  # noqa: BLE001
            log.warning("queue %s indisponible (%s), nouvel essai dans 2 s", QUEUE_NAME, exc)
            time.sleep(2)
    return None


def main():
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    start_http_server(METRICS_PORT)
    sqs, s3 = aws("sqs"), aws("s3")
    table = aws("dynamodb", "resource").Table(TABLE_NAME)
    queue_url = get_queue_url(sqs)
    if queue_url is None:
        log.info("arrêt demandé avant que la queue soit disponible")
        return
    log.info("en écoute sur %s, métriques sur :%d", queue_url, METRICS_PORT)
    while running:
        try:
            # Long polling : la requête attend jusqu'à 10 s qu'un message arrive (pas de boucle active)
            resp = sqs.receive_message(
                QueueUrl=queue_url,
                WaitTimeSeconds=10,
                MaxNumberOfMessages=5,
                AttributeNames=["ApproximateReceiveCount"],  # pour marquer FAILED avant la DLQ
            )
        except Exception as exc:  # noqa: BLE001
            log.warning("receive_message en échec (%s), nouvel essai dans 2 s", exc)
            time.sleep(2)
            continue
        for message in resp.get("Messages", []):
            handle(message, sqs, queue_url, s3, table)
    log.info("arrêt propre")


if __name__ == "__main__":
    main()
