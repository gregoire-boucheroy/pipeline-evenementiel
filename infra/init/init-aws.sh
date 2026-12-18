#!/usr/bin/env bash
# Crée les ressources AWS du contrat dans Floci. IDEMPOTENT : peut être relancé sans erreur.
# Exécuté par le service `init` (image amazon/aws-cli) avec AWS_ENDPOINT_URL=http://floci:4566.
set -euo pipefail

BUCKET_NAME="${BUCKET_NAME:-uploads}"
QUEUE_NAME="${QUEUE_NAME:-jobs}"
DLQ_NAME="${QUEUE_NAME}-dlq"
TABLE_NAME="${TABLE_NAME:-results}"

# En mode Swarm, les identifiants arrivent par Docker secrets (comme pour l'API et le worker)
[ -f /run/secrets/aws_access_key_id ] && AWS_ACCESS_KEY_ID="$(cat /run/secrets/aws_access_key_id)"
[ -f /run/secrets/aws_secret_access_key ] && AWS_SECRET_ACCESS_KEY="$(cat /run/secrets/aws_secret_access_key)"
export AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY AWS_PAGER=""

MAX_RECEIVE_COUNT="${MAX_RECEIVE_COUNT:-3}"

echo "==> Attente de Floci sur ${AWS_ENDPOINT_URL}"
floci_ready=false
for _ in $(seq 1 30); do
  if aws s3api list-buckets >/dev/null 2>&1; then floci_ready=true; break; fi
  sleep 2
done
# Sans cet arrêt explicite, l'init continuerait et échouerait plus loin avec une erreur moins claire.
if [ "$floci_ready" != true ]; then
  echo "!!! Floci injoignable après 60 s sur ${AWS_ENDPOINT_URL}" >&2
  exit 1
fi

# --- S3 ---------------------------------------------------------------------
if aws s3api head-bucket --bucket "$BUCKET_NAME" >/dev/null 2>&1; then
  echo "==> Bucket ${BUCKET_NAME} : existe déjà"
else
  aws s3api create-bucket --bucket "$BUCKET_NAME" >/dev/null
  echo "==> Bucket ${BUCKET_NAME} : créé"
fi

# --- SQS : la DLQ d'abord, car la queue principale pointe vers son ARN -----------
# create-queue sans attributs est idempotent : il renvoie l'URL si la queue existe déjà.
dlq_url="$(aws sqs create-queue --queue-name "$DLQ_NAME" --query QueueUrl --output text)"
dlq_arn="$(aws sqs get-queue-attributes --queue-url "$dlq_url" \
  --attribute-names QueueArn --query Attributes.QueueArn --output text)"
echo "==> DLQ ${DLQ_NAME} : ${dlq_arn}"

queue_url="$(aws sqs create-queue --queue-name "$QUEUE_NAME" --query QueueUrl --output text)"
# Attributs posés avec set-queue-attributes : fonctionne aussi si la queue existait déjà
# avec d'autres réglages (create-queue --attributes échouerait dans ce cas).
# La RedrivePolicy est elle-même une chaîne JSON, d'où le double échappement. Résultat :
#   {"RedrivePolicy":"{\"deadLetterTargetArn\":\"arn:…:jobs-dlq\",\"maxReceiveCount\":\"3\"}"}
attributes="{\"RedrivePolicy\":\"{\\\"deadLetterTargetArn\\\":\\\"${dlq_arn}\\\",\\\"maxReceiveCount\\\":\\\"${MAX_RECEIVE_COUNT}\\\"}\"}"
aws sqs set-queue-attributes --queue-url "$queue_url" --attributes "$attributes"
echo "==> Queue ${QUEUE_NAME} : ${queue_url} (DLQ après ${MAX_RECEIVE_COUNT} réceptions)"

# --- DynamoDB ---------------------------------------------------------------
if aws dynamodb describe-table --table-name "$TABLE_NAME" >/dev/null 2>&1; then
  echo "==> Table ${TABLE_NAME} : existe déjà"
else
  aws dynamodb create-table \
    --table-name "$TABLE_NAME" \
    --attribute-definitions AttributeName=job_id,AttributeType=S \
    --key-schema AttributeName=job_id,KeyType=HASH \
    --billing-mode PAY_PER_REQUEST >/dev/null
  echo "==> Table ${TABLE_NAME} : créée"
fi
aws dynamodb wait table-exists --table-name "$TABLE_NAME"

echo "==> Init terminée"
