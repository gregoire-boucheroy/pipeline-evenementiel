# Fiche individuelle — @gab-gde

> Fiche complétée au fil de l'atelier.

## Rôle(s)

API, Worker (équipe de deux : je cumule les deux rôles « applicatifs »).

- **API** : `api/` (guichet de dépôt Flask/Gunicorn : `POST /upload`, `GET /status/<job_id>`, `/healthz`, `/metrics`, Dockerfile multi-stage non-root)
- **Worker** : `worker/` (contrôle des rapports : lignes, mots, octets, SHA-256, gestion `FAILED` / DLQ, arrêt propre, Dockerfile multi-stage non-root)

## Ce que j'ai livré

| PR | Titre | Issue fermée |
|---|---|---|
| #3 | chore(team): add gab-gde as API, Worker | Refs #1 (issue d'équipe, fermée après l'inscription des deux membres) |
| #8 | feat(api): implement upload, status, healthz and metrics | #4 |
| #9 | feat(api): multi-stage non-root Dockerfile with healthcheck | #5 |
| #10 | feat(worker): process jobs with FAILED / DLQ handling and metrics | #6 |
| #11 | feat(worker): multi-stage non-root Dockerfile with healthcheck | #7 |
| #19 | docs(docs): answer API and Worker questions Q1 to Q3 | Refs #18 |
| #22 | fix(api): mark job FAILED when SQS publish fails, reuse boto3 clients | #21 |
| #23 | feat(worker): mark job FAILED on last receive before DLQ | #17 |
| #32 | fix(worker): only mark existing jobs FAILED before DLQ, log refusals at INFO | #30 (suite des remarques de review sur #23) |

Contribution au contrat (#13) : correction de la ligne sur `submitted_at` et ajout de `NoSuchBucket` au cas « fichier absent », puis validation des rôles API et Worker (commentaire dans #12).

## Les reviews que j'ai faites

| PR relue | Ce que j'ai vérifié / proposé |
|---|---|
| #2 | Blocs API / Worker de `EQUIPE.md` et `CODEOWNERS` intacts, rôles Plateforme + CI & Ops bien cumulés, fiche présente, `hygiene` vert |
| #13 | Contrat comparé à #8 et #10 et aux tests (routes, codes HTTP, message SQS, métriques, stats de `sample.txt` recalculées). Problème trouvé : le contrat disait que le worker n'a pas besoin de `submitted_at`, alors que son `put_item` remplace l'item entier et effacerait la date de dépôt. Question ouverte sur les jobs partis en DLQ qui restent `PENDING` |
| #16 | `init-aws.sh` : `RedrivePolicy` évaluée dans bash puis parsée deux fois en JSON (double échappement correct), idempotence (`head-bucket` / `describe-table` avant création), noms et `maxReceiveCount=3` conformes au contrat. Proposé : poser `VisibilityTimeout=30` explicitement au lieu de dépendre de la valeur par défaut de Floci |
| #24 | `compose.yml` chargé en YAML après fusion de l'ancre `<<: *hardening` (user 10001, `read_only`, `tmpfs`, `cap_drop`, `no-new-privileges` sur api et worker seulement), réseaux front/back conformes à `ARCHITECTURE.md`, compatibilité avec mes images en lecture seule (`--worker-tmp-dir /dev/shm`). Proposé : limiter la taille du tmpfs (`size=64m`) |
| #26 | `stack.yml` : durcissement et secrets `external` après fusion des ancres, `start-first` + rollback pour l'API (possible grâce au `HEALTHCHECK` de mon image), limites 256 Mo. Répondu à sa question : `stop-first` suffit pour le worker grâce à l'arrêt propre sur `SIGTERM` (lot en cours + long polling ≤ 10 s < 15 s) |
| #28 | Prometheus : `yamllint` OK, `dns_sd_configs` sur `api` / `worker` en compose et `tasks.api` / `tasks.worker` en Swarm (une cible par réplica), ports 8000 / 9100 cohérents avec mes images. Signalé : compteurs justes seulement avec `--workers 1`, et `route="/metrics"` à exclure des panels |

## Une difficulté rencontrée et comment je l'ai résolue

Écrire l'item `DONE` avec `put_item` : cet appel **remplace** tout l'item. Si le worker n'écrit que ses résultats, le `submitted_at` écrit par l'API disparaît, et le premier jet du contrat disait justement que le worker n'en avait pas besoin. Le worker recopie donc `submitted_at` depuis le message SQS (l'API l'y met déjà), un test vérifie que l'item final a exactement les attributs du contrat, et j'ai fait corriger le contrat dans le même sens (#13).

Autre point côté API : gunicorn sert les requêtes avec 4 threads, et une session boto3 n'est pas thread-safe. L'API crée donc une session par thread (`threading.local`) au lieu d'utiliser la session par défaut partagée, ce qui évite des erreurs aléatoires sous charge (`scripts/load.sh`). Depuis #22, chaque thread garde aussi ses clients boto3 au lieu d'en recréer un à chaque requête.

## Ce que j'ai appris d'un autre rôle

Côté **Plateforme** : le passage d'un message empoisonné en DLQ ne dépend pas du worker mais de la `RedrivePolicy` posée par `init-aws.sh` (`maxReceiveCount=3`). Le worker se contente de remettre le message visible (`VisibilityTimeout=0`) ; c'est SQS qui le déplace à la 4e réception. Je l'ai vérifié dans un test moto qui recrée la DLQ et sa policy.

Côté **CI & Ops** : le job `lint` lance hadolint sur les deux Dockerfiles à la suite et s'arrête au premier en erreur. Tant que le Dockerfile du worker était encore le squelette, celui de l'API (déjà corrigé) ne suffisait pas à rendre le job vert : un job CI peut rester rouge à cause de la brique d'un autre.

Toujours côté **CI & Ops** (en relisant #28) : Prometheus interroge chaque réplica séparément (`tasks.api` en Swarm), et `prometheus_client` garde ses compteurs dans la mémoire du **process**. Les métriques de l'API ne sont donc justes que parce que gunicorn tourne avec `--workers 1` (4 threads, un seul process) : avec plusieurs workers gunicorn, chaque scrape tomberait sur un process différent et il faudrait le mode multiprocess (`PROMETHEUS_MULTIPROC_DIR`).

## Score `./scripts/check.sh <mon rôle>` en fin d'atelier

```text
(à coller en fin d'atelier : ./scripts/check.sh api puis ./scripts/check.sh worker)
```
