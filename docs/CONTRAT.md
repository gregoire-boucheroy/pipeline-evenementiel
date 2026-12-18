# 📜 Contrat d'interface — v1

> Source de vérité partagée par l'API, le worker, la plateforme et la CI.
> À remplir **ensemble** en séquence 0, puis à valider dans l'issue « Contrat d'interface v1 »
> (template `📜 Contrat d'interface`). Toute modification ultérieure passe par une PR relue
> par les rôles concernés.
>
> Validé par : API ☑ · Worker ☑ · Plateforme ☑ · CI & Ops ☑

Équipe de deux : @gab-gde valide **API** et **Worker**, @gregoire-boucheroy valide **Plateforme** et **CI & Ops**.

## Ressources AWS (Floci)

Créées par le service `init` (`infra/init/init-aws.sh`, idempotent), jamais par l'API ni par le worker.

| Élément | Valeur |
|---|---|
| Endpoint (dans le réseau Docker) | `http://floci:4566` |
| Région | `us-east-1` |
| Bucket S3 | `uploads` |
| Queue SQS | `jobs` (file standard, `VisibilityTimeout` = 30 s) |
| Dead-letter queue | `jobs-dlq`, `maxReceiveCount=3` (RedrivePolicy posée sur `jobs`) |
| Table DynamoDB | `results`, clé de partition `job_id` (type `S`), facturation `PAY_PER_REQUEST` |
| Clé S3 d'un fichier | `<job_id>/<filename>`, où `filename` = `secure_filename(nom d'origine)` ou `fichier` s'il est vide |

## Message SQS (JSON, publié par l'API)

Publié **après** l'écriture S3 et l'item `PENDING`, pour que le worker trouve toujours les deux.

```json
{
  "job_id": "3f6c2a1e-8b4d-4c1a-9e2f-7a5b6c8d9e0f",
  "bucket": "uploads",
  "key": "3f6c2a1e-8b4d-4c1a-9e2f-7a5b6c8d9e0f/rapport.txt",
  "submitted_at": "2026-12-18T22:58:12.104512+00:00"
}
```

| Champ | Type | Remarque |
|---|---|---|
| `job_id` | string | UUID v4 (36 caractères), généré par l'API |
| `bucket` | string | toujours `uploads` |
| `key` | string | clé S3 du fichier, voir ci-dessus |
| `submitted_at` | string | ISO 8601 UTC : `datetime.now(UTC).isoformat()` |

Le worker lit `job_id`, `bucket` et `key`, et **recopie `submitted_at`** dans l'item : `put_item` remplace l'item entier, sans cette copie la date de dépôt disparaîtrait au passage à `DONE` ou `FAILED`.

## Item DynamoDB (`results`)

Un seul item par job, **à plat** : `GET /status` le renvoie tel quel.

| Attribut | Type | Écrit par | Remarque |
|---|---|---|---|
| `job_id` | S | API | clé de partition |
| `status` | S | API puis worker | valeurs possibles : `PENDING`, `DONE`, `FAILED` |
| `filename` | S | API puis worker | nom du fichier (dernier segment de `key`) |
| `submitted_at` | S | API (recopié par le worker) | ISO 8601 UTC |
| `processed_at` | S | worker | ISO 8601 UTC, quand le statut passe à `DONE` ou `FAILED` |
| `lines` | N | worker | si `DONE` : `len(texte.splitlines())` |
| `words` | N | worker | si `DONE` : `len(texte.split())` |
| `bytes` | N | worker | si `DONE` : `len(data)`, taille brute en octets |
| `sha256` | S | worker | si `DONE` : `hashlib.sha256(data).hexdigest()`, 64 caractères hexadécimaux minuscules |
| `error` | S | worker (ou API) | si `FAILED` : message court, contient « introuvable » quand le fichier S3 manque, « SQS » quand l'API n'a pas pu publier le job |

- `texte` = `data.decode("utf-8", errors="replace")` : un fichier binaire ne fait jamais planter le worker.
- Le SHA-256 est calculé sur les **octets bruts** (`data`), pas sur le texte décodé.
- Le worker écrit l'item **complet** avec `put_item`, sauf dans un cas : le passage en `FAILED` juste avant la DLQ (voir « Gestion des erreurs du worker ») se fait avec `update_item`, pour garder `filename` et `submitted_at` écrits par l'API. `status`, `error`, `lines` et `bytes` sont des **mots réservés** DynamoDB, à aliaser (`#s`, `#e`, `#l`, `#b` via `ExpressionAttributeNames`).

Cycle de vie :

```
POST /upload ──► PENDING ──► DONE      (traitement réussi)
                    └──────► FAILED    (fichier S3 absent)
message illisible ──► 3 réceptions ──► jobs-dlq (si le job_id est lisible, l'item passe en FAILED à la 3e réception)
```

## API HTTP (port 8000)

Toutes les réponses sont en JSON (sauf `/metrics`). Le **code HTTP** et la **présence de la clé** (`job_id`, `error`, `status`) font partie du contrat ; le texte exact des messages d'erreur est indicatif.

| Route | Requête | Réponses |
|---|---|---|
| `POST /upload` | `multipart/form-data`, champ **`file`**, 10 Mo max | `202 {"job_id": "<uuid>"}` · `400 {"error": "champ multipart 'file' manquant"}` · `413 {"error": "fichier trop volumineux (10 Mo maximum)"}` · `503 {"error": "stockage indisponible, réessayez plus tard"}` si S3, DynamoDB ou SQS échoue |
| `GET /status/<job_id>` | — | `200` l'item DynamoDB à plat (nombres en entiers, via `to_json`) · `404 {"error": "job <job_id> inconnu"}` · `503 {"error": "stockage indisponible, réessayez plus tard"}` |
| `GET /healthz` | — | `200 {"status": "ok", "version": "<APP_VERSION>"}` si les trois ressources de `POST /upload` répondent (`head_bucket` sur `uploads`, `describe_table` sur `results`, `get_queue_url` sur `jobs`) · `503 {"status": "error", "failed": "<ressource>"}` sinon, avec la première ressource en échec (ex. `"table results"`, incident #46) |
| `GET /metrics` | — | `200`, format texte Prometheus |

Ordre imposé dans `POST /upload` : **1.** `put_object` S3 → **2.** `put_item` `PENDING` → **3.** `send_message` SQS → **4.** métriques → **5.** `202`.

Si l'étape 3 échoue alors que l'item `PENDING` est déjà écrit, aucun worker ne recevra le job : l'API réécrit l'item en `FAILED` (`error` : « publication SQS impossible, dépôt à refaire ») puis répond `503`. C'est le seul cas où l'API écrit `FAILED`.

Exemple de `GET /status/<job_id>` après traitement :

```json
{
  "job_id": "3f6c2a1e-8b4d-4c1a-9e2f-7a5b6c8d9e0f",
  "status": "DONE",
  "filename": "rapport.txt",
  "submitted_at": "2026-12-18T22:58:12.104512+00:00",
  "processed_at": "2026-12-18T22:58:13.871203+00:00",
  "lines": 5,
  "words": 57,
  "bytes": 328,
  "sha256": "881c4e76c01f57ad5ed3993cb1c952909feee7f40f40e860605b99e775f29810"
}
```

(Valeurs de `tests/fixtures/sample.txt`, vérifiées par `tests/e2e.sh`.)

## Gestion des erreurs du worker

Long polling : `receive_message(WaitTimeSeconds=10, MaxNumberOfMessages=5, AttributeNames=["ApproximateReceiveCount"])`. Le worker ne doit **jamais** planter à cause d'un message.

| Cas | Décision |
|---|---|
| Succès | item `DONE` complet, puis `delete_message`, `jobs_processed_total` +1 |
| Fichier S3 absent (`NoSuchKey`, ou bucket absent : `NoSuchBucket`) | erreur définitive (`PermanentError`) : item `FAILED` avec `error` contenant « introuvable », puis `delete_message`, `jobs_failed_total` +1 |
| Message illisible (JSON invalide, champ manquant, autre exception) | erreur passagère : pas de suppression, `change_message_visibility(VisibilityTimeout=0)` pour une nouvelle tentative immédiate, `jobs_failed_total` +1. Après **3** réceptions, SQS le déplace dans `jobs-dlq`. À la 3e réception (`ApproximateReceiveCount` ≥ `MAX_RECEIVE_COUNT`), si le message contient un `job_id` lisible **et que l'item existe** (job déposé par l'API), l'item passe en `FAILED` (`update_item` conditionnel `attribute_exists(job_id) AND #s <> :done`, `error` contenant « DLQ », jamais par-dessus un `DONE`) avant de partir en DLQ. Job inconnu ou déjà `DONE` : rien n'est écrit, simple log `INFO` |
| `SIGTERM` (`docker stop`, rolling update) | finit le message en cours puis s'arrête, en moins de 15 s (`stop_grace_period`) |

## Métriques Prometheus

| Service | Port | Métriques |
|---|---|---|
| API | `8000`, chemin `/metrics` | `uploads_total` (Counter) · `http_requests_total{route, code}` (Counter, compté dans `after_request`) · `upload_bytes` (Histogram, buckets de 100 o à 10 Mo) |
| Worker | `9100`, chemin `/metrics` | `jobs_processed_total` (Counter) · `jobs_failed_total` (Counter) · `job_processing_seconds` (Histogram) |

Prometheus scrape `api:8000` et `worker:9100` (en Swarm : `tasks.api` / `tasks.worker`, un target par replica).

## Configuration commune

| Variable | Défaut |
|---|---|
| `AWS_ENDPOINT_URL` | `http://floci:4566` |
| `AWS_DEFAULT_REGION` | `us-east-1` |
| `AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY` | `test` / `test` (compose seulement ; en Swarm : Docker secrets) |
| `BUCKET_NAME` | `uploads` |
| `QUEUE_NAME` | `jobs` (la DLQ s'appelle `${QUEUE_NAME}-dlq`) |
| `TABLE_NAME` | `results` |
| `SECRETS_DIR` | `/run/secrets` |
| `APP_VERSION` (API) | `dev` (build arg `APP_VERSION`, renvoyé par `/healthz`) |
| `METRICS_PORT` (worker) | `9100` |
| `MAX_RECEIVE_COUNT` (worker, init) | `3`, doit être identique au `maxReceiveCount` de la RedrivePolicy |

**Ports internes** : API `8000`, métriques worker `9100`, Floci `4566`, Prometheus `9090`, Grafana `3000`, Portainer `9000` (Swarm).

**Secrets** : `aws_access_key_id` et `aws_secret_access_key`, lus dans `/run/secrets/<nom>` par l'API, le worker et `init` (fonction `read_secret`). S'ils sont absents, repli sur les variables `AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY` (mode compose). Si les deux manquent, les appels AWS échouent : `/healthz` répond `503`, le worker journalise l'erreur et réessaie, sans planter. Les secrets sont créés par `scripts/swarm-up.sh` (`docker secret create`) et ne sont **jamais** commités.

**Durcissement** (API et worker) : utilisateur `10001`, `cap_drop: [ALL]`, `read_only: true` avec `tmpfs: [/tmp]`, `no-new-privileges:true`.

**Réseaux** : `api` et `prometheus` sur `front` + `back` ; `worker`, `floci` et `init` sur `back` uniquement ; `grafana` (et `portainer`) sur `front`.
