# 📝 Rendu de l'équipe

> Chaque section est rédigée par le(s) titulaire(s) du rôle, **dans une PR relue par un autre
> membre**. Réponses courtes et précises : 3 à 6 lignes, avec une commande ou un extrait de
> code quand c'est utile. Le post-mortem est rédigé ensemble.

**Équipe** : Nova Dépôts (@gregoire-boucheroy, @gab-gde : binôme accepté par l'enseignant) · **Dépôt** : https://github.com/gregoire-boucheroy/pipeline-evenementiel · **Release** : `v1.0.0`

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

**Risque accepté : CVE HIGH de l'image de base (images API et Worker, #36).** Trivy signale 11 vulnérabilités HIGH corrigeables par image (5 CVE dans les paquets Debian `openssl`, `libc6`, `passwd`, `libzstd1`) et aucune CRITICAL : le scan bloquant reste vert et le rapport SARIF les garde visibles dans l'onglet *Security*. Les correctifs Debian existent, mais `python:3.12.16-slim-trixie` (dernière 3.12, reconstruite le 28/11) ne les contient pas encore.
Un `apt-get upgrade` dans le Dockerfile les corrige (0 HIGH) mais ajoute une couche de 30 Mo : les anciennes versions restent dans les couches de l'image de base. Les images passeraient à 225 / 217 Mo, au-dessus de la limite de 200 Mo (mesures de @gregoire-boucheroy dans sa review de #37). On ne patche donc pas dans le Dockerfile : on reconstruit dès que l'image amont est mise à jour, et #36 reste ouverte jusque-là.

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

> …

## 3. Rôle Plateforme — @gregoire-boucheroy

**Q1.** Pourquoi le worker n'est-il **pas** sur le réseau `front` ? Quel risque concret cela évite-t-il ?

> Le worker n'expose aucun port et ne parle qu'à Floci : il est seulement sur `back` (`compose.yml`), comme Floci et `init`. `front` porte ce qui est joignable de l'extérieur (l'API, Prometheus, Grafana) ; seuls `api` et `prometheus` sont sur les deux réseaux.
> Risque évité : un conteneur de `front` compromis (Grafana, par exemple) ne peut joindre ni Floci ni le worker. Il ne peut donc pas lire les fichiers déposés dans S3, modifier les items DynamoDB, ni déposer de faux messages dans `jobs` que le worker traiterait.

**Q2.** Named volume ou bind mount : lequel avez-vous utilisé pour quoi, et pourquoi ?

> **Named volumes pour les données** : `floci-data` (S3, SQS et DynamoDB, avec `FLOCI_STORAGE_MODE=persistent`), `prometheus-data`, `grafana-data`. Docker les gère : ils ne dépendent ni du chemin du dépôt ni des droits de l'hôte, et survivent à `docker compose down` (seul `down -v` les efface).
> **Bind mounts en lecture seule (`:ro`) pour la configuration versionnée** : `./infra/init:/init:ro`, `prometheus.yml`, provisioning et dashboards Grafana. Une modification dans git est prise en compte sans rebuild, et le conteneur ne peut pas la modifier.

**Q3.** Pourquoi `docker stack deploy` a-t-il besoin d'une registry, alors que `docker compose` non ?

> `docker compose` construit les images sur la machine où tournent les conteneurs : elles sont déjà dans le cache local. `docker stack deploy` ignore `build:` et confie les tâches à l'orchestrateur, qui peut les placer sur n'importe quel nœud : chaque nœud doit pouvoir **tirer** l'image par son nom.
> D'où la registry `localhost:5000` lancée par `swarm-up.sh` et les images `localhost:5000/pipeline-api:1.0.0` dans `stack.yml`. C'est aussi ce qui permet le rolling update : `docker service update --image …:1.1.0` fait tirer la nouvelle version.

**Q4.** Les Docker secrets n'existent qu'en mode Swarm. Où se trouve le secret dans le conteneur, et en quoi est-ce mieux qu'une variable d'environnement ?

> Un fichier en lecture seule par secret, dans `/run/secrets/` (monté en mémoire, jamais écrit sur le disque du conteneur). `read_secret()` (API et worker) lit ce fichier, avec repli sur la variable d'environnement en compose :
> ```text
> $ docker exec $(docker ps -qf name=pipeline_api | head -1) ls -l /run/secrets
> -r--r--r-- 1 root root 4 Dec 18 12:49 aws_access_key_id
> -r--r--r-- 1 root root 4 Dec 18 12:49 aws_secret_access_key
> ```
> Mieux qu'une variable : la valeur n'apparaît ni dans `docker inspect`, ni dans l'environnement du process (`env`, `/proc/<pid>/environ`, processus enfants, dumps de crash). Swarm la stocke chiffrée et ne l'envoie qu'aux nœuds qui exécutent une tâche qui en a besoin.

## 4. Rôle CI & Ops — @gregoire-boucheroy

**Q1.** Pourquoi scanner l'image **avant** de la pousser sur GHCR, et pas après ?

> Une image poussée sur GHCR (paquet public) peut être tirée aussitôt, par quelqu'un ou par un `docker service update` : scanner après, c'est découvrir la faille quand l'image est déjà distribuée, sans pouvoir la reprendre.
> Dans `ci.yml`, `build` exporte l'image en tarball, `scan` analyse **ce tarball**, puis `push` (qui dépend de `e2e`, qui dépend de `scan`) recharge le même tarball avec `docker load` : l'image poussée est exactement celle qui a été scannée. Le second passage Trivy (`severity: CRITICAL`, `ignore-unfixed`, `exit-code: "1"`) arrête la chaîne : une image avec une faille critique corrigeable n'atteint jamais GHCR. Le rapport SARIF (CRITICAL et HIGH) va dans l'onglet *Security*.

**Q2.** Pourquoi la protection de `main` exige-t-elle le job `ci-ok` plutôt que directement `e2e` ? (Indice : que vaut un job *sauté* pour GitHub ?)

> Pour la protection de branche, un job **sauté** (`skipped`) compte comme réussi. Si on exigeait `e2e` directement et que `build` échouait, `e2e` serait sauté… et la PR deviendrait mergeable.
> `ci-ok` tourne toujours (`if: always()`), dépend de `changes, lint, unit-tests, build, scan, e2e`, et échoue dès qu'un résultat n'est pas `success` (`join(needs.*.result, ' ')`). C'est aussi une seule vérification à déclarer dans la protection de `main` (avec `hygiene`), qui ne change pas quand on ajoute un job ou une matrice. Seule exception voulue : une PR qui ne touche que la doc ou l'équipe (`changes` → `code=false`).

**Q3.** Pourquoi Prometheus utilise-t-il `tasks.api` en Swarm et pas `api` ?

> En Swarm, `api` résout vers l'**IP virtuelle** du service : une seule adresse, derrière laquelle Swarm répartit les requêtes entre les réplicas. Prometheus ne verrait qu'une cible, chaque scrape tomberait sur un réplica au hasard (compteurs mélangés, réplica en panne invisible).
> `tasks.api` renvoie l'IP de **chaque tâche** : avec `dns_sd_configs` (type A, `refresh_interval: 10s`) dans `prometheus.swarm.yml`, Prometheus crée une cible par réplica et suit les remplacements pendant un rolling update. En séquence 3 : `api 10.0.1.15:8000 up`, `api 10.0.1.16:8000 up`, `worker 10.0.1.11:9100 up`, `worker 10.0.1.12:9100 up`.

**Q4.** Collez une capture (ou la requête PromQL) du panel Grafana le plus utile pendant `./scripts/load.sh`, et expliquez ce qu'il montre.

> Panel « Jobs traites par replica du worker » : `sum by (instance) (rate(jobs_processed_total[1m]))`.
> Pendant `./scripts/load.sh 200 8` en Swarm (200 uploads, tous en `202`) : `10.0.1.11:9100` → 1,78 job/s et `10.0.1.12:9100` → 1,76 job/s, soit 99 et 102 jobs traités au total. Les deux réplicas consomment la même queue et se partagent la charge à parts presque égales (SQS ne donne un message qu'à un consommateur à la fois). Si une courbe tombe à 0 pendant que l'autre continue, un réplica est bloqué alors que le service paraît en bonne santé.

## 5. Questions d'équipe

**E1.** Décrivez le rolling update de l'API (version affichée par `/healthz` avant/après) et le rollback sur l'image cassée : commandes, durée, y a-t-il eu une coupure ?

> Swarm à 1 nœud, le 18/12, avec une boucle `curl -s localhost:8000/healthz` toutes les 0,5 s pendant les deux opérations. `update_config` : `parallelism: 1`, `delay: 10s`, `order: start-first`, `monitor: 30s`, `failure_action: rollback`.
> **Rolling update 1.0.0 → 1.1.0** : `{"status":"ok","version":"1.0.0"}` avant, `{"status":"ok","version":"1.1.0"}` après ; les deux versions répondent en alternance de 12:50:13 à 12:50:30 UTC. Durée : 66 s (12:50:04 → 12:51:10, `UpdateStatus`).
> ```text
> $ TAG=1.1.0 docker compose build api && TAG=1.1.0 docker compose push api
> $ docker service update --image localhost:5000/pipeline-api:1.1.0 pipeline_api
> verify: Service pipeline_api converged
> $ docker service ps pipeline_api
> NAME                 IMAGE                               DESIRED STATE   CURRENT STATE
> pipeline_api.1       localhost:5000/pipeline-api:1.1.0   Running         Running 31 seconds ago
>  \_ pipeline_api.1   localhost:5000/pipeline-api:1.0.0   Shutdown        Shutdown 26 seconds ago
> pipeline_api.2       localhost:5000/pipeline-api:1.1.0   Running         Running 49 seconds ago
>  \_ pipeline_api.2   localhost:5000/pipeline-api:1.0.0   Shutdown        Shutdown 43 seconds ago
> ```
> **Rollback** sur une image qui s'arrête aussitôt (`CMD ["false"]`) : la tâche échoue (`task: non-zero exit (1)`), Swarm revient seul à 1.1.0. Durée : 15 s (12:51:18 → 12:51:33). Avec `start-first`, l'ancienne tâche sert tant que la nouvelle n'a pas démarré, et l'autre réplica n'est pas touché.
> ```text
> $ printf 'FROM localhost:5000/pipeline-api:1.1.0\nCMD ["false"]\n' | docker build -t localhost:5000/pipeline-api:broken -
> $ docker push localhost:5000/pipeline-api:broken
> $ docker service update --image localhost:5000/pipeline-api:broken pipeline_api
> rollback: update rolled back due to failure or early termination of task em4oz7z137hqbtmrlizeqgvdk
> verify: Service pipeline_api converged
> $ docker service inspect pipeline_api --format '{{.UpdateStatus.State}} {{.Spec.TaskTemplate.ContainerSpec.Image}}'
> rollback_completed localhost:5000/pipeline-api:1.1.0   # (empreinte @sha256 retirée)
> ```
> **Coupure : aucune.** La boucle a reçu 192 réponses, toutes en `200` (40 en 1.0.0, 152 en 1.1.0), sans erreur ni timeout.

**E2.** Quelle modification du contrat (`docs/CONTRAT.md`) avez-vous dû négocier entre rôles ? Lien vers l'issue ou la PR.

> …

**E3.** Quelle review vous a fait trouver un vrai problème ? Lien vers le commentaire.

> …

**E4.** Si vous deviez passer de 1 à 3 nœuds Swarm, que faudrait-il changer (registry, volumes, Floci…) ?

> …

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
