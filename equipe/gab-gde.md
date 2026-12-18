# Fiche individuelle — @gab-gde

> Fiche complétée au fil de l'atelier.

## Rôle(s)

API, Worker (équipe de deux : je cumule les deux rôles « applicatifs »).

- **API** : `api/` (guichet de dépôt Flask/Gunicorn : `POST /upload`, `GET /status/<job_id>`, `/healthz`, `/metrics`, Dockerfile multi-stage non-root)
- **Worker** : `worker/` (contrôle des rapports : lignes, mots, octets, SHA-256, gestion `FAILED` / DLQ, arrêt propre, Dockerfile multi-stage non-root)

## Ce que j'ai livré

| PR | Titre | Issue fermée |
|---|---|---|
| #  | | # |

## Les reviews que j'ai faites

| PR relue | Ce que j'ai vérifié / proposé |
|---|---|
| #2 | Blocs API / Worker de `EQUIPE.md` et `CODEOWNERS` intacts, rôles Plateforme + CI & Ops bien cumulés, fiche présente, `hygiene` vert |

## Une difficulté rencontrée et comment je l'ai résolue

## Ce que j'ai appris d'un autre rôle

## Score `./scripts/check.sh <mon rôle>` en fin d'atelier

```text
(collez la sortie ici)
```
