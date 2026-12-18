# Fiche individuelle — @gregoire-boucheroy

> Fiche complétée au fil de l'atelier.

## Rôle(s)

Plateforme, CI & Ops (équipe de deux : je cumule les deux rôles « infra »).

- **Plateforme** : `infra/`, `compose.yml`, `stack.yml` (init AWS idempotente, réseaux, volumes, durcissement, secrets, stack Swarm)
- **CI & Ops** : `.github/workflows/`, `observability/` (pipeline CI, Prometheus, dashboard Grafana)

## Ce que j'ai livré

| PR | Titre | Issue fermée |
|---|---|---|
| #2 | chore(team): add gregoire-boucheroy as Plateforme, CI & Ops | Refs #1 |
| #13 | docs(docs): write interface contract v1 | #12 |
| #16 | feat(infra): create AWS resources idempotently in init-aws.sh | #15 |
| #24 | feat(infra): add front/back networks, named volumes and hardening to compose | #20 |
| #26 | feat(infra): add secrets, hardening and rolling updates to stack.yml | #25 |
| #28 | feat(ops): scrape api and worker replicas with DNS discovery | #27 |
| #31 | feat(ops): add pipeline Grafana dashboard with health, throughput and worker panels | #29 |
| #35 | ci(ci): add build, Trivy scan, e2e and GHCR push jobs | #34 |
| #39 | docs(docs): answer Plateforme and CI & Ops questions and E1 | #38 |
| #41 | docs(docs): show the team CI badge in the README | #40 |
| #49 | docs(docs): write the post-mortem of incident #46 | #48 |
| #51 | docs(docs): apply review precisions to RENDU and fiche | #50 |

Release : tag `v1.0.0` poussé, CI du tag verte, images `api:1.0.0` et `worker:1.0.0` publiées sur GHCR, release `v1.0.0` rédigée (ce qui marche, limites connues, contributeurs).

## Les reviews que j'ai faites

| PR relue | Ce que j'ai vérifié / proposé |
|---|---|
| #3 | Merge simulé sur `main` (avec #2) : plus aucun `@LOGIN_` dans `EQUIPE.md` ni `CODEOWNERS`, mes entrées intactes, `check.sh team` vert sauf « ≥ 3 membres » (binôme) |
| #8 | `pytest` (11 tests), `tests/e2e.sh` sur la stack complète, messages d'erreur comparés au contrat. Trouvé : si SQS échoue, l'item reste `PENDING` pour toujours (reproduit avec moto) ; les 3 clients boto3 recréés à chaque upload coûtent 36 ms. Corrigé dans #22 |
| #9 | `hadolint` v2.15.1 sans avertissement, `uid=10001`, conteneur `healthy`, `--worker-tmp-dir /dev/shm` compatible avec mon `read_only`. Signalé : 195 Mo pour une limite de 200 Mo |
| #10 | `pytest` (11 tests), stats de `sample.txt` recalculées, `check.sh worker`, arrêt sur `SIGTERM` mesuré à 9,4 s. Signalé : `jobs_failed_total` compte 3 fois un message parti en DLQ, et un JSON illisible part en DLQ sans passer l'item en `FAILED` |
| #11 | `hadolint`, image 187 Mo, non-root, forme exec du `CMD` (c'est `python` qui reçoit `SIGTERM`), healthcheck `:9100/metrics` |
| #14 | Chaque PR, issue, test et script cité vérifié dans l'historique. Signalé : ses relectures de #16, #24 et #26 manquaient dans sa fiche |
| #19 | Réponses API et Worker comparées au code et au contrat. Signalé : deux phrases à mettre à jour après #22 et #23 (faites dans #33) |
| #22 | Panne SQS rejouée avec moto : `503` et item `FAILED` avec `submitted_at` conservé. Clients boto3 : 0,001 ms au lieu de 36 ms, un client par thread |
| #23 | Testé sur un vrai Floci : message sans `key` reçu 3 fois, item `FAILED` avec `filename` et `submitted_at` conservés, 1 message dans `jobs-dlq`. Trouvé : un `job_id` inconnu créait un item `FAILED` fantôme, et un job déjà `DONE` déclenchait un faux `ERROR`. Corrigé dans #32 |
| #32 | Les deux cas de ma relecture de #23 rejoués avec moto : plus d'item fantôme, refus journalisé en `INFO`, job `PENDING` toujours passé en `FAILED` |
| #33 | Chaque affirmation du rendu et de sa fiche vérifiée contre #22, #23 et #32 ; demandé de merger #32 d'abord |
| #37 | Première version : changements demandés (0 faille HIGH, mais images à 225 et 217 Mo, au-dessus des 200 Mo notés par `check.sh` ; couche `apt-get upgrade` mesurée à 30 Mo, 3 variantes essayées, aucune sous 200 Mo). Deuxième version (upgrade retiré, `--no-compile`, pip retiré, risque accepté documenté) : images à 173 et 169 Mo, plus de pip ni de `.pyc` dans le conteneur, e2e vert. Approuvée |
| #45 | Liens, commit `d0d9564` et réponses Swarm d'E4 vérifiés contre `swarm-up.sh` et `stack.yml`. Trouvé : l'écart de 201 jobs pour 200 uploads venait du `tests/e2e.sh` lancé avant `load.sh`, pas d'une extrapolation ; source du p95 demandée. Corrigé, puis approuvée |
| #47 | Correctif de l'incident #46 : tests qui échouent sur `main` et passent sur la PR, incident rejoué (table supprimée → `/healthz` 503 `table results`, API `unhealthy` en 32 s, `healthy` après réparation), premier déploiement Swarm sur Floci vide (aucune tâche remplacée) |

## Une difficulté rencontrée et comment je l'ai résolue

Le panel Grafana « Erreurs 5xx de l'API » restait **vide** au lieu d'afficher 0 %. Le compteur `http_requests_total` n'a pas de série `code=~"5.."` tant qu'aucune erreur n'a eu lieu : la requête ne renvoie rien, et un panel vide se lit comme « pas de données », pas comme « tout va bien ». J'ai ajouté `or vector(0)` au numérateur, puis vérifié avec une vraie panne : en arrêtant Floci pendant des uploads, le panel est passé de 0 % à 11 % (#31).

## Ce que j'ai appris d'un autre rôle

Côté **Worker** : quand SQS déplace un message en DLQ, il ne prévient personne, et l'item reste `PENDING` alors que plus aucun worker ne le traitera. Le worker ne peut le savoir que par `ApproximateReceiveCount` : à la 3e réception, il marque lui-même l'item `FAILED`. En relisant #23 sur Floci, j'ai vu que la condition DynamoDB compte autant que l'écriture : `attribute_not_exists(job_id)` laissait `update_item` **créer** un item pour un `job_id` inconnu. Avec `attribute_exists(job_id) AND #s <> :done` (#32), on ne touche qu'un job existant et jamais un job déjà `DONE`.

## Score `./scripts/check.sh <mon rôle>` en fin d'atelier

```text
$ ./scripts/check.sh infra
━━ Rôle Plateforme (infra/, compose.yml, stack.yml)
  ✅ Réseaux front et back déclarés
  ✅ api sur front+back, worker sur back seulement, Floci hors de front
  ✅ Named volumes floci-data, prometheus-data, grafana-data
  ✅ api durci (user 10001, cap_drop ALL, read_only, no-new-privileges)
  ✅ worker durci (user 10001, cap_drop ALL, read_only, no-new-privileges)
  ✅ stack.yml valide
  ✅ stack.yml : api et worker consomment les 2 Docker secrets
  ✅ stack.yml : api 2 replicas, update start-first + rollback
  ✅ init-aws.sh est idempotent (2 exécutions sans erreur)
  ✅ Bucket, queue, DLQ (redrive maxReceiveCount=3) et table existent
  ✅ En marche : api attachée à front, worker non

━━ Score
  infra   11 / 11

$ ./scripts/check.sh ops
━━ Rôle CI & Ops (.github/workflows/, observability/)
  ✅ Workflows ci.yml et pr-hygiene.yml présents
  ❌ Workflows valides (actionlint)
     ↳ actionlint .github/workflows/*.yml
  ✅ ci.yml contient les jobs lint, unit-tests, build, scan, e2e, push
  ✅ Scan Trivy bloquant (CRITICAL, exit-code 1)
  ✅ Job e2e : docker compose + tests/e2e.sh
  ✅ Push GHCR uniquement depuis main
  ✅ Grafana : titres du dashboard sans accents (ASCII)
  ✅ Prometheus : cibles api et worker UP
  ✅ Grafana : datasource Prometheus provisionnée (uid prometheus)
  ✅ Grafana : un dashboard provisionné avec ≥ 4 panels

━━ Score
  ops      9 / 10
```

Le seul ❌ (actionlint) vient de deux avertissements shellcheck dans `pr-hygiene.yml` (SC1087, SC2010), le workflow fourni avec le template, que je n'ai pas modifié. `ci.yml` passe actionlint sans erreur.
