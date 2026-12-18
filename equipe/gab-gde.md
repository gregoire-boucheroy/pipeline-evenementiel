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
| #14 | docs(team): complete gab-gde fiche | Refs #1 |
| #19 | docs(docs): answer API and Worker questions Q1 to Q3 | Refs #18 |
| #22 | fix(api): mark job FAILED when SQS publish fails, reuse boto3 clients | #21 |
| #23 | feat(worker): mark job FAILED on last receive before DLQ | #17 |
| #32 | fix(worker): only mark existing jobs FAILED before DLQ, log refusals at INFO | #30 (suite des remarques de review sur #23) |
| #33 | docs(docs): update API/Worker answers and gab-gde card after #22 and #23 | Refs #18 |
| #37 | perf(api): shrink API and worker images, document accepted base image CVEs | Refs #36 (CVE de l'image de base non corrigées : risque accepté, #36 reste ouverte) |
| #45 | docs(docs): answer Worker Q4 and team questions E2 to E4 | #44 |
| #47 | fix(api): fail /healthz when the results table or jobs queue is missing | #46 (correctif de l'incident) |
| #52 | docs(docs): answer API Q4 with docker history before and after multi-stage | #18 |
| #54 | docs(team): update gab-gde fiche at the end of the workshop | #53 |

Contribution au contrat (#13) : correction de la ligne sur `submitted_at` et ajout de `NoSuchBucket` au cas « fichier absent », puis validation des rôles API et Worker (commentaire dans #12).

Incident #46 (table `results` supprimée, séquence 4) : responsable du suivi. Dans l'issue, j'ai confirmé le nom de la table, proposé la réparation par l'init idempotente et complété l'impact (jobs perdus, fichiers orphelins dans S3). Correctif : #47, où `/healthz` vérifie le bucket, la table et la queue, avec des tests qui échouaient sur `main`.

## Les reviews que j'ai faites

| PR relue | Ce que j'ai vérifié / proposé |
|---|---|
| #2 | Blocs API / Worker de `EQUIPE.md` et `CODEOWNERS` intacts, rôles Plateforme + CI & Ops bien cumulés, fiche présente, `hygiene` vert |
| #13 | Contrat comparé à #8 et #10 et aux tests (routes, codes HTTP, message SQS, métriques, stats de `sample.txt` recalculées). Problème trouvé : le contrat disait que le worker n'a pas besoin de `submitted_at`, alors que son `put_item` remplace l'item entier et effacerait la date de dépôt. Question ouverte sur les jobs partis en DLQ qui restent `PENDING` |
| #16 | `init-aws.sh` : `RedrivePolicy` évaluée dans bash puis parsée deux fois en JSON (double échappement correct), idempotence (`head-bucket` / `describe-table` avant création), noms et `maxReceiveCount=3` conformes au contrat. Proposé : poser `VisibilityTimeout=30` explicitement au lieu de dépendre de la valeur par défaut de Floci |
| #24 | `compose.yml` chargé en YAML après fusion de l'ancre `<<: *hardening` (user 10001, `read_only`, `tmpfs`, `cap_drop`, `no-new-privileges` sur api et worker seulement), réseaux front/back conformes à `ARCHITECTURE.md`, compatibilité avec mes images en lecture seule (`--worker-tmp-dir /dev/shm`). Proposé : limiter la taille du tmpfs (`size=64m`) |
| #26 | `stack.yml` : durcissement et secrets `external` après fusion des ancres, `start-first` + rollback pour l'API (possible grâce au `HEALTHCHECK` de mon image), limites 256 Mo. Répondu à sa question : `stop-first` suffit pour le worker grâce à l'arrêt propre sur `SIGTERM` (lot en cours + long polling ≤ 10 s < 15 s) |
| #28 | Prometheus : `yamllint` OK, `dns_sd_configs` sur `api` / `worker` en compose et `tasks.api` / `tasks.worker` en Swarm (une cible par réplica), ports 8000 / 9100 cohérents avec mes images. Signalé : compteurs justes seulement avec `--workers 1`, et `route="/metrics"` à exclure des panels |
| #31 | Dashboard Grafana : JSON valide, 9 panels, titres ASCII (`grafana-titles.py`), noms de métriques et de labels conformes à mon code. Trouvé dans le code de Prometheus : avec `dns_sd_configs`, un worker arrêté fait **disparaître** `up{job="worker"}` (NXDOMAIN = groupe de cibles vide) au lieu de le passer à 0. Proposé : `sum(up{job="worker"}) or vector(0)` |
| #35 | `ci.yml` : SHA des 8 actions épinglées comparés aux tags dans les dépôts officiels, permissions minimales par job, logs Trivy lus (0 CRITICAL, 11 HIGH dans les paquets Debian, d'où #36). Proposé : faire tourner l'e2e sur les images scannées (`docker load`) au lieu de les reconstruire, et limiter `cancel-in-progress` aux PR pour ne pas couper un `push` |
| #39 | Réponses Plateforme, CI & Ops et E1 vérifiées une à une contre `compose.yml`, `stack.yml`, `ci.yml`, `swarm-up.sh` et les tags GHCR. Signalé : l'écart de 201 jobs pour 200 uploads (CI & Ops Q4) et le nom d'image à variables (Plateforme Q3) |
| #41 | Badge : seule la ligne 3 change, les deux URL répondent en 200 (`ci - passing`), PR de doc donc `ci-ok` vert sans build |
| #43 | Sa fiche : les 10 PR et les 12 relectures retrouvées dans l'historique GitHub, release et tags GHCR confirmés. Signalé pour plus tard : « (en relecture) » et le résultat final de #37 (fait dans #51) |
| #49 | Post-mortem : chaque heure confrontée aux événements de #46 et #47, panne rejouée avec moto. Changements demandés : `GET /status` aussi en 503 (impact sous-estimé), action #47 déjà faite, correction du nom de la table mal attribuée, heures de Paris contre UTC dans E1. Proposé : une alerte sur `/upload` en `[2m]` + `for: 1m`, car la fenêtre `[5m]` ne voit jamais 100 % d'échecs sur une panne de 3 min. Tout corrigé, puis approuvée |
| #51 | Ses précisions : chiffres de sa fiche retrouvés dans ses reviews, image API reconstruite (173,5 Mo). J'ai corrigé ma propre remarque sur #39 : c'est `compose.yml` qui construit et pousse `TAG=1.1.0`, `stack.yml` qui déploie, et `swarm-up.sh` sans `TAG` redéploierait `1.0.0`. Repris tel quel dans la PR |

## Une difficulté rencontrée et comment je l'ai résolue

Écrire l'item `DONE` avec `put_item` : cet appel **remplace** tout l'item. Si le worker n'écrit que ses résultats, le `submitted_at` écrit par l'API disparaît, et le premier jet du contrat disait justement que le worker n'en avait pas besoin. Le worker recopie donc `submitted_at` depuis le message SQS (l'API l'y met déjà), un test vérifie que l'item final a exactement les attributs du contrat, et j'ai fait corriger le contrat dans le même sens (#13).

Autre point côté API : gunicorn sert les requêtes avec 4 threads, et une session boto3 n'est pas thread-safe. L'API crée donc une session par thread (`threading.local`) au lieu d'utiliser la session par défaut partagée, ce qui évite des erreurs aléatoires sous charge (`scripts/load.sh`). Depuis #22, chaque thread garde aussi ses clients boto3 au lieu d'en recréer un à chaque requête.

## Ce que j'ai appris d'un autre rôle

Côté **Plateforme** : le passage d'un message empoisonné en DLQ ne dépend pas du worker mais de la `RedrivePolicy` posée par `init-aws.sh` (`maxReceiveCount=3`). Le worker se contente de remettre le message visible (`VisibilityTimeout=0`) ; c'est SQS qui le déplace à la 4e réception. Je l'ai vérifié dans un test moto qui recrée la DLQ et sa policy.

Côté **CI & Ops** : le job `lint` lance hadolint sur les deux Dockerfiles à la suite et s'arrête au premier en erreur. Tant que le Dockerfile du worker était encore le squelette, celui de l'API (déjà corrigé) ne suffisait pas à rendre le job vert : un job CI peut rester rouge à cause de la brique d'un autre.

Toujours côté **CI & Ops** (en relisant #28) : Prometheus interroge chaque réplica séparément (`tasks.api` en Swarm), et `prometheus_client` garde ses compteurs dans la mémoire du **process**. Les métriques de l'API ne sont donc justes que parce que gunicorn tourne avec `--workers 1` (4 threads, un seul process) : avec plusieurs workers gunicorn, chaque scrape tomberait sur un process différent et il faudrait le mode multiprocess (`PROMETHEUS_MULTIPROC_DIR`).

Encore côté **CI & Ops** (incident #46) : pendant la panne, le panel « Erreurs 5xx de l'API » n'a pas dépassé 28 % alors que 100 % des uploads échouaient. Deux raisons : les `/healthz` du `HEALTHCHECK` (en 200) sont au dénominateur, et une fenêtre `rate(…[5m])` plus longue que la panne garde les requêtes réussies d'avant. Une alerte doit donc viser la route qui compte (`/upload`) et une fenêtre courte, mais pas plus courte que l'intervalle entre deux requêtes, sinon elle retombe entre deux lots.

## Score `./scripts/check.sh <mon rôle>` en fin d'atelier

Mesuré le 18/12 sur `main` (`00d1c54`), sous Linux, avec la stack compose complète (Floci réel) et les images construites depuis les Dockerfiles de `main` ; `tests/e2e.sh` réussi juste avant. Grégoire obtenait 7/10 et 9/10 sur sa machine, à cause de chemins Windows (sa review de #37).

```text
$ ./scripts/check.sh api
━━ Rôle API (api/)
  ✅ Image localhost:5000/pipeline-api:1.0.0 construite
  ✅ L'image tourne avec un utilisateur non-root (USER 10001)
  ✅ Dockerfile multi-stage (≥ 2 FROM)
  ✅ Image < 200 Mo (actuellement 173 Mo)
  ✅ HEALTHCHECK présent dans l'image
  ✅ GET /healthz → 200 {"status": "ok"}
  ✅ POST /upload → 202 + job_id
  ✅ GET /status/<id> → 200 (et 404 si inconnu)
  ✅ GET /metrics expose uploads_total, http_requests_total, upload_bytes
  ✅ Tests unitaires api/ (pytest)

━━ Score
  api     10 / 10

$ ./scripts/check.sh worker
━━ Rôle Worker (worker/)
  ✅ Image localhost:5000/pipeline-worker:1.0.0 construite
  ✅ L'image tourne avec un utilisateur non-root (USER 10001)
  ✅ Dockerfile multi-stage (≥ 2 FROM)
  ✅ Image < 200 Mo (actuellement 169 Mo)
  ✅ HEALTHCHECK présent dans l'image
  ✅ Un message valide produit un item DONE avec les bonnes valeurs
  ✅ Un message invalide finit en FAILED ou en DLQ (sans planter le worker)
  ✅ Le worker est toujours en vie après le message invalide
  ✅ :9100/metrics expose jobs_processed_total
  ✅ Tests unitaires worker/ (pytest)

━━ Score
  worker  10 / 10
```
