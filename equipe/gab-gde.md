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

Contribution au contrat (#13) : correction de la ligne sur `submitted_at` et ajout de `NoSuchBucket` au cas « fichier absent », puis validation des rôles API et Worker (commentaire dans #12).

## Les reviews que j'ai faites

| PR relue | Ce que j'ai vérifié / proposé |
|---|---|
| #2 | Blocs API / Worker de `EQUIPE.md` et `CODEOWNERS` intacts, rôles Plateforme + CI & Ops bien cumulés, fiche présente, `hygiene` vert |
| #13 | Contrat comparé à #8 et #10 et aux tests (routes, codes HTTP, message SQS, métriques, stats de `sample.txt` recalculées). Problème trouvé : le contrat disait que le worker n'a pas besoin de `submitted_at`, alors que son `put_item` remplace l'item entier et effacerait la date de dépôt. Question ouverte sur les jobs partis en DLQ qui restent `PENDING` |

## Une difficulté rencontrée et comment je l'ai résolue

Écrire l'item `DONE` avec `put_item` : cet appel **remplace** tout l'item. Si le worker n'écrit que ses résultats, le `submitted_at` écrit par l'API disparaît, et le premier jet du contrat disait justement que le worker n'en avait pas besoin. Le worker recopie donc `submitted_at` depuis le message SQS (l'API l'y met déjà), un test vérifie que l'item final a exactement les attributs du contrat, et j'ai fait corriger le contrat dans le même sens (#13).

Autre point côté API : gunicorn sert les requêtes avec 4 threads, et une session boto3 n'est pas thread-safe. L'API crée donc une session par thread (`threading.local`) au lieu d'utiliser la session par défaut partagée, ce qui évite des erreurs aléatoires sous charge (`scripts/load.sh`).

## Ce que j'ai appris d'un autre rôle

Côté **Plateforme** : le passage d'un message empoisonné en DLQ ne dépend pas du worker mais de la `RedrivePolicy` posée par `init-aws.sh` (`maxReceiveCount=3`). Le worker se contente de remettre le message visible (`VisibilityTimeout=0`) ; c'est SQS qui le déplace à la 4e réception. Je l'ai vérifié dans un test moto qui recrée la DLQ et sa policy.

Côté **CI & Ops** : le job `lint` lance hadolint sur les deux Dockerfiles à la suite et s'arrête au premier en erreur. Tant que le Dockerfile du worker était encore le squelette, celui de l'API (déjà corrigé) ne suffisait pas à rendre le job vert : un job CI peut rester rouge à cause de la brique d'un autre.

## Score `./scripts/check.sh <mon rôle>` en fin d'atelier

```text
(à coller en fin d'atelier : ./scripts/check.sh api puis ./scripts/check.sh worker)
```
