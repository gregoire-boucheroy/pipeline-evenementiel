# 📝 Rendu de l'équipe

> Chaque section est rédigée par le(s) titulaire(s) du rôle, **dans une PR relue par un autre
> membre**. Réponses courtes et précises : 3 à 6 lignes, avec une commande ou un extrait de
> code quand c'est utile. Le post-mortem est rédigé ensemble.

**Équipe** : … · **Dépôt** : … · **Release** : `v1.0.0`

---

## 1. Rôle API — @gab-gde

**Q1.** Pourquoi `POST /upload` renvoie-t-il `202 Accepted` et pas `200 OK` ? Que doit faire le client ensuite ?

> `202 Accepted` veut dire « demande acceptée, traitement pas encore fait ». L'API ne fait que ranger le fichier (S3), noter le job `PENDING` (DynamoDB) et publier un message (SQS) : le comptage et le SHA-256 sont faits plus tard par le worker. Elle répond donc en quelques millisecondes, même le soir de la date limite avec des centaines de dépôts en attente. Un `200 OK` laisserait croire que le résultat est déjà prêt.
> Le client garde le `job_id` et interroge `GET /status/<job_id>` jusqu'à `DONE` ou `FAILED` :
> `curl -s localhost:8000/status/$JOB_ID` → `{"status": "PENDING", …}`, puis `{"status": "DONE", "sha256": "…", …}`.

**Q2.** Dans quel ordre l'API écrit-elle dans S3, DynamoDB et SQS ? Que se passerait-il si on envoyait le message SQS **avant** d'écrire `PENDING` ?

> **1.** `put_object` S3 → **2.** `put_item` `PENDING` → **3.** `send_message` SQS → **4.** `202`. Le message part en dernier : quand le worker le reçoit, le fichier et l'item existent forcément.
> Si on publiait **avant** `PENDING`, un worker rapide pourrait écrire `DONE`, puis l'API écraserait l'item avec `PENDING` : le job resterait `PENDING` pour toujours alors qu'il est traité. Et sans le fichier dans S3, le worker aurait un `NoSuchKey` → `FAILED` à tort.
> Avec cet ordre, si une étape échoue, l'API répond `503` sans publier de message. Si c'est l'envoi SQS qui échoue (item déjà `PENDING`), l'API repasse l'item en `FAILED` (`error: "publication SQS impossible, dépôt à refaire"`) avant le `503` : `GET /status` ne montre jamais un `PENDING` que personne ne traitera (#22, `test_upload_503_when_queue_missing_marks_job_failed`).

**Q3.** Comment l'API obtient-elle ses identifiants AWS en compose, puis en Swarm ? Pourquoi garder un « repli » sur les variables d'environnement ?

> Tout passe par `read_secret(name, env_var)` : l'API lit d'abord le fichier `/run/secrets/aws_access_key_id` (idem pour `aws_secret_access_key`), sinon la variable d'environnement.
> - **compose** : pas de secrets, `compose.yml` injecte `AWS_ACCESS_KEY_ID=test` / `AWS_SECRET_ACCESS_KEY=test` (ancre `x-aws-env`) → repli sur l'environnement ;
> - **Swarm** : `swarm-up.sh` crée les Docker secrets, montés en lecture seule dans `/run/secrets/` → c'est le fichier qui est lu.
>
> Le repli permet de garder **la même image et le même code** partout (compose, tests unitaires moto, e2e en CI), alors que les Docker secrets n'existent qu'en Swarm. Vérifié par `test_read_secret_prefers_file`.

**Q4.** Comparez `docker history` de votre image avant / après le multi-stage. Qu'est-ce qui a disparu de l'image finale, et pourquoi la taille ne baisse-t-elle pas autant qu'espéré ?

> …

## 2. Rôle Worker — @gab-gde

**Q1.** Que se passe-t-il si le worker plante **entre** `receive_message` et `delete_message` ? Le fichier est-il perdu ? Peut-il être traité deux fois ?

> Le message n'est pas supprimé : il est seulement invisible pendant le `VisibilityTimeout` (30 s). Ensuite SQS le rend de nouveau visible et un autre worker (ou le même, redémarré) le reprend. Le fichier n'est **pas perdu** : il est toujours dans S3, et le message toujours dans la queue.
> Oui, un job peut être traité **deux fois** (SQS standard livre « au moins une fois », et un crash entre `put_item` et `delete_message` rejoue tout). Ce n'est pas grave car le traitement est **idempotent** : même fichier → mêmes lignes, mots, octets et SHA-256, et `put_item` réécrit le même item (seul `processed_at` change).
> Chaque réception incrémente `ApproximateReceiveCount` : un message qui fait planter le worker à chaque fois finit en DLQ après 3 essais.

**Q2.** Quelle différence faites-vous entre une erreur « définitive » (→ `FAILED`) et une erreur « passagère » (→ retry puis DLQ) ? Donnez un exemple de chaque.

> **Définitive** : réessayer ne changera rien. Exemple : le fichier n'existe pas dans S3 (`NoSuchKey`, `NoSuchBucket`) → `PermanentError` → item `FAILED` avec `error: "fichier introuvable : s3://uploads/…"`, puis `delete_message`.
> **Passagère** (ou inconnue) : l'erreur peut disparaître toute seule. Exemple : Floci injoignable (timeout, `EndpointConnectionError`) → `change_message_visibility(VisibilityTimeout=0)` pour réessayer tout de suite ; après 3 réceptions, SQS déplace le message dans `jobs-dlq`.
> Un message illisible (JSON invalide, champ manquant) suit ce second chemin et finit dans la DLQ pour examen, sans bloquer les autres dépôts. À sa 3e réception (`ApproximateReceiveCount` ≥ 3), si son `job_id` est lisible et que l'item existe, le worker le passe en `FAILED` avec un `update_item` conditionnel (garde `filename` et `submitted_at`, jamais par-dessus un `DONE`) : le client ne reste pas sur un `PENDING` éternel (#23, #32). Sans `job_id` (JSON invalide), il n'y a rien à marquer. Dans tous les cas le worker ne plante pas (`except` dans `handle()`).

**Q3.** Pourquoi un long polling (`WaitTimeSeconds=10`) plutôt qu'une boucle `receive_message` + `sleep(1)` ?

> Avec `WaitTimeSeconds=10`, la requête reste ouverte jusqu'à l'arrivée d'un message (ou 10 s) : le message est traité **dès qu'il arrive**, au lieu d'attendre jusqu'à 1 s de plus avec `sleep(1)`.
> Quand la queue est vide, on passe d'environ 1 requête par seconde et par worker à 1 toutes les 10 s : beaucoup moins d'appels (facturés sur un vrai AWS) et de CPU pour rien.
> Le short polling n'interroge qu'une partie des serveurs SQS et peut répondre vide alors que des messages existent ; le long polling les interroge tous.
> Enfin, 10 s reste sous le `stop_grace_period` de 15 s : sur `SIGTERM`, la boucle sort au plus tard à la fin du polling en cours.

**Q4.** Avec 2 replicas du worker en Swarm, comment SQS évite-t-il qu'un même message soit traité par les deux en même temps ? Montrez-le avec une requête PromQL.

> Quand un réplica reçoit un message (`receive_message`), SQS le rend **invisible** aux autres consommateurs pendant le `VisibilityTimeout` (30 s) : l'autre réplica, qui interroge la même queue, ne peut pas le recevoir. Le worker le supprime après l'écriture `DONE` ; s'il plante, le message redevient visible et l'autre le reprend. Aucun verrou à coder entre réplicas, et un traitement dure quelques dizaines de millisecondes, très loin des 30 s : p95 de 48 ms sur le panel « Temps de traitement d'un job (p50 / p95) », mesuré en compose avec `--scale worker=2` pendant `./scripts/load.sh 120 4` (#31).
> PromQL : `sum by (instance) (increase(jobs_processed_total[5m]))`, à comparer à `sum(increase(uploads_total[5m]))`. Mesure de la section 4 (Q4), en Swarm : les compteurs bruts depuis le démarrage de la stack (`sum by (instance) (jobs_processed_total)`) valent 99 pour `10.0.1.11:9100` et 102 pour `10.0.1.12:9100` après `./scripts/load.sh 200 8`. Chaque réplica traite environ la moitié des messages, et la somme correspond au nombre de dépôts, pas au double : aucun message n'a été traité par les deux. Le job en plus est celui de `tests/e2e.sh`, lancé juste avant `load.sh` (200 + 1 = 201).

## 3. Rôle Plateforme — @…

**Q1.** Pourquoi le worker n'est-il **pas** sur le réseau `front` ? Quel risque concret cela évite-t-il ?

> …

**Q2.** Named volume ou bind mount : lequel avez-vous utilisé pour quoi, et pourquoi ?

> …

**Q3.** Pourquoi `docker stack deploy` a-t-il besoin d'une registry, alors que `docker compose` non ?

> …

**Q4.** Les Docker secrets n'existent qu'en mode Swarm. Où se trouve le secret dans le conteneur, et en quoi est-ce mieux qu'une variable d'environnement ?

> …

## 4. Rôle CI & Ops — @…

**Q1.** Pourquoi scanner l'image **avant** de la pousser sur GHCR, et pas après ?

> …

**Q2.** Pourquoi la protection de `main` exige-t-elle le job `ci-ok` plutôt que directement `e2e` ? (Indice : que vaut un job *sauté* pour GitHub ?)

> …

**Q3.** Pourquoi Prometheus utilise-t-il `tasks.api` en Swarm et pas `api` ?

> …

**Q4.** Collez une capture (ou la requête PromQL) du panel Grafana le plus utile pendant `./scripts/load.sh`, et expliquez ce qu'il montre.

> …

## 5. Questions d'équipe

**E1.** Décrivez le rolling update de l'API (version affichée par `/healthz` avant/après) et le rollback sur l'image cassée : commandes, durée, y a-t-il eu une coupure ?

> …

**E2.** Quelle modification du contrat (`docs/CONTRAT.md`) avez-vous dû négocier entre rôles ? Lien vers l'issue ou la PR.

> **`submitted_at`, entre l'API et le Worker** ([#13](https://github.com/gregoire-boucheroy/pipeline-evenementiel/pull/13), [review](https://github.com/gregoire-boucheroy/pipeline-evenementiel/pull/13#pullrequestreview-6408470038)). Le premier jet du contrat disait que le worker n'avait pas besoin de `submitted_at`. Or le worker écrit `DONE` avec `put_item`, qui **remplace** l'item entier : la date de dépôt écrite par l'API aurait disparu à chaque traitement. On a convenu que l'API met `submitted_at` dans le message SQS et que le worker le recopie (commit `d0d9564` dans #13), avec un test sur les attributs exacts de l'item.
> **`FAILED` avant la DLQ, entre le Worker et la Plateforme** ([#17](https://github.com/gregoire-boucheroy/pipeline-evenementiel/issues/17) → [#23](https://github.com/gregoire-boucheroy/pipeline-evenementiel/pull/23), affiné dans [#32](https://github.com/gregoire-boucheroy/pipeline-evenementiel/pull/32)). En v1, un message parti en DLQ laissait son job `PENDING` pour toujours. Le worker le marque maintenant `FAILED` à sa dernière réception : `MAX_RECEIVE_COUNT` est lu à la fois par le worker et par `init-aws.sh` (`maxReceiveCount` de la `RedrivePolicy`), et le contrat autorise ici un `update_item` conditionnel au lieu de `put_item`.

**E3.** Quelle review vous a fait trouver un vrai problème ? Lien vers le commentaire.

> La review de @gregoire-boucheroy sur [#37](https://github.com/gregoire-boucheroy/pipeline-evenementiel/pull/37#pullrequestreview-6410553804). La PR corrigeait les 5 CVE HIGH de l'image de base par un `apt-get upgrade` : CI verte, Trivy à 0. Il a relancé `./scripts/check.sh` et mesuré 225 / 217 Mo au lieu de 195 / 187 Mo, au-dessus de la limite de 200 Mo : les paquets mis à jour s'ajoutent par-dessus les anciens, qui restent dans les couches de l'image de base. La CI ne mesure pas la taille, donc on l'aurait découvert à la notation. On a retiré l'upgrade, documenté le risque accepté (section 1) et gagné ~20 Mo par image autrement (`--no-compile`, pip retiré du venv).
> Autre exemple : sa [review de #23](https://github.com/gregoire-boucheroy/pipeline-evenementiel/pull/23#pullrequestreview-6409757788), testée sur Floci, a montré qu'un `job_id` inconnu créait un item `FAILED` « fantôme » sans `filename` ni `submitted_at` (corrigé dans #32).

**E4.** Si vous deviez passer de 1 à 3 nœuds Swarm, que faudrait-il changer (registry, volumes, Floci…) ?

> - **Registry** : celle de `swarm-up.sh` est un simple conteneur publié sur `127.0.0.1:5000` du nœud 1 : les deux autres nœuds ne pourraient pas tirer `localhost:5000/pipeline-api`. Il faudrait la lancer comme service Swarm publié sur le port 5000 (le routing mesh rend `localhost:5000` valable sur chaque nœud), ou tirer les images que la CI publie déjà sur GHCR, en adaptant leurs noms dans `stack.yml` (`ghcr.io/<owner>/<repo>/api:<tag>`).
> - **Volumes** : `floci-data`, `prometheus-data` et `grafana-data` sont des volumes **locaux** au nœud. Si Floci redémarrait sur un autre nœud, il repartirait d'un volume vide (bucket, queues et table perdus, et le job `init` ne repasse pas). Il faut épingler les services avec état sur un nœud (`placement.constraints: [node.labels.data == true]`) ou passer à un stockage partagé (NFS).
> - **Floci** reste une instance unique, non réplicable : c'est le point de défaillance unique du système, comme Prometheus et Grafana.
> - **Cluster** : `swarm init --advertise-addr` avec l'IP réelle du nœud (et non `127.0.0.1`), `docker swarm join` sur les deux autres, ports 2377/tcp, 7946/tcp+udp et 4789/udp ouverts entre nœuds, et idéalement 3 managers pour le quorum Raft (la perte d'un nœud est alors tolérée).
> Rien à changer pour les réseaux overlay, les secrets, les configs et `tasks.api` / `tasks.worker` : Swarm les distribue sur tous les nœuds.

## 6. Post-mortem d'incident (séquence 4)

| | |
|---|---|
| Issue | #… |
| PR de correction | #… |
| Détecté à / résolu à | … / … |

**Résumé** (2 lignes, compréhensible par un non-technicien) :

> …

**Chronologie** :

| Heure | Événement |
|---|---|
| | |

**Cause racine** (les « 5 pourquoi ») :

> …

**Ce qui a bien marché / ce qui a mal marché** :

> …

**Actions pour que ça ne se reproduise pas** (avec un responsable chacune) :

- [ ] …
