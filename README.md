# Transcribe — transcription vidéo locale

Application web complète pour transformer un enregistrement de réunion en **vidéo lisible,
transcription horodatée, TXT et SRT**, avec une bibliothèque persistante. Aucune API cloud de
transcription : Whisper tourne sur la machine. Un modèle d'IA de votre choix, par exemple votre
Ollama, peut en tirer un compte-rendu, des actions et des réponses.

![Statut](https://img.shields.io/badge/statut-v1.0-5955E8)
![Backend](https://img.shields.io/badge/backend-FastAPI-009688)
![Frontend](https://img.shields.io/badge/frontend-React%20%2B%20Vite-61DAFB)
![Local](https://img.shields.io/badge/transcription-100%25%20locale-1F9D76)
![Licence](https://img.shields.io/badge/licence-MIT-informational)

> **Pas d'authentification intégrée.** Quiconque atteint l'application peut lire, importer et
> supprimer toutes les transcriptions. Gardez-la sur votre machine ou votre réseau privé, ou
> placez-la derrière un reverse proxy qui demande une connexion.

*English version: [README.en.md](README.en.md).*

## Fonctionnalités

- **Import par upload** (glisser-déposer) ou **URL YouTube** validée côté serveur.
- Vérification réelle du média avec **FFprobe** : durée, résolution, pistes audio/vidéo.
- Préparation du lecteur web par **FFmpeg** : aucun réencodage si le fichier est déjà
  H.264/AAC, simple remux sinon, transcodage H.264/AAC seulement si nécessaire. Le
  transcodage passe par la carte graphique quand un essai au démarrage réussit
  (`h264_nvenc`, sinon `h264_videotoolbox` sur Mac), sinon par `libx264` ; une vidéo que
  l'encodeur matériel rate est refaite avec `libx264` (log « Échec de l'encodeur matériel »).
- Pipeline asynchrone persistant : réception → vérification → audio 16 kHz → Whisper →
  sauvegarde → terminé.
- Progression **WebSocket** avec repli automatique en polling ; la page peut être actualisée
  ou fermée, le backend continue et l’état est restauré.
- Détection automatique du meilleur moteur :
  1. `faster-whisper` + **CUDA** (prioritaire sur un serveur NVIDIA) ;
  2. `mlx-whisper` sur **Apple Silicon** ;
  3. `faster-whisper` **CPU** en dernier recours.
- Transcription horodatée, mots horodatés conservés, langue détectée automatiquement.
- Lecteur synchronisé : clic sur un horodatage = déplacement de la vidéo, segment actif
  surligné pendant la lecture.
- **Forme d’onde** sous le lecteur : curseur synchronisé, clic ou glisser pour se placer,
  lecture/pause, zoom (boutons, `+`/`-`, Ctrl/⌘ + molette) et défilement, segments de la
  transcription repérés au-dessus de l’onde (clic = début du segment), clavier (flèches ±5 s,
  espace). Pour un son seul, c’est le lecteur. Les pics sont calculés une fois par FFmpeg et
  gardés à côté des fichiers de la transcription (`GET /api/transcriptions/{id}/peaks`).
- Export **TXT** et **SRT**, copie intégrale en un clic, téléchargement MP4.
- Bibliothèque avec recherche plein texte, tri par date, miniature automatique, doublons
  détectés, suppression confirmée avec nettoyage des fichiers.
- Interface française, responsive, thème premium, branding configurable.
- **Mode clair et mode sombre**, préférence système respectée, choix persistant et bascule
  accessible sur desktop et mobile.
- **Séparation des voix**, sur cet appareil : qui parle devant chaque passage, noms à donner,
  voix à réunir, passages à corriger ([détails](#séparation-des-voix)).
- Onglets **Compte-rendu**, **Actions & Décisions** et **Chat IA**, avec des horodatages
  cliquables, après avoir indiqué un serveur de modèle dans **Réglages IA**
  ([détails](#fonctions-ia)).

## Aperçu

| Nouvelle transcription | Détail synchronisé |
|---|---|
| ![Accueil](docs/screenshots/01-home.png) | ![Détail](docs/screenshots/03-detail.png) |

| Bibliothèque | Mobile |
|---|---|
| ![Bibliothèque](docs/screenshots/05-library.png) | ![Mobile](docs/screenshots/07-mobile-detail.png) |

| Mode sombre — accueil | Mode sombre — détail |
|---|---|
| ![Accueil sombre](docs/screenshots/12-dark-home.png) | ![Détail sombre](docs/screenshots/13-dark-detail.png) |

| Compte-rendu | Actions & Décisions | Chat IA |
|---|---|---|
| ![Compte-rendu](docs/screenshots/21-ai-summary.png) | ![Actions et décisions](docs/screenshots/22-ai-actions.png) | ![Chat IA](docs/screenshots/23-ai-chat.png) |

Les captures proviennent de l’application réelle, alimentée par des vidéos de test et le
moteur MLX Whisper ; celles des fonctions IA montrent une réunion fictive. Le thème suit la préférence système au premier lancement, puis mémorise
le choix explicite de l’utilisateur.

## Démarrage rapide (Docker CPU)

```bash
cp .env.example .env
docker compose up -d --build
```

Ouvrez **http://localhost:8080**. Le premier traitement télécharge le modèle Whisper dans le
volume persistant, ce qui peut prendre plusieurs minutes.

## Démarrage rapide (Docker GPU NVIDIA — cible Unraid)

Prérequis : pilote NVIDIA, **NVIDIA Container Toolkit**, et Docker Compose v2.

```bash
# 1. Vérifier le passthrough GPU sur l'hôte
docker run --rm --gpus all nvidia/cuda:12.4.0-base-ubuntu22.04 nvidia-smi

# 2. Lancer l'application avec l'overlay GPU
docker compose -f docker-compose.yml -f docker-compose.gpu.yml up -d --build
```

L’overlay `docker-compose.gpu.yml` :

- construit le backend avec `backend/Dockerfile.gpu` (base `nvidia/cuda` + cuDNN) ;
- déclare `deploy.resources.reservations.devices` avec `driver: nvidia` ;
- expose `NVIDIA_VISIBLE_DEVICES=all` et `NVIDIA_DRIVER_CAPABILITIES=compute,utility,video`
  (`video` : encodeur NVENC de FFmpeg).

Si le GPU n’est pas disponible, utilisez simplement `docker compose up -d --build` : le
backend démarre en CPU avec `medium`.

### Déploiement Unraid

1. Créez un dossier persistant, par exemple
   `/mnt/user/appdata/transcribe`.
2. Copiez le projet sur le serveur (ou récupérez-le depuis Git), puis créez `.env` :

   ```dotenv
   APP_PORT=8080
   DATA_PATH=/mnt/user/appdata/transcribe
   WHISPER_ENGINE=auto
   MAX_FILE_SIZE_MB=2048
   MAX_DURATION_MINUTES=180
   TZ=Europe/Paris
   ```

3. Lancez :

   ```bash
   docker compose -f docker-compose.yml -f docker-compose.gpu.yml up -d --build
   ```

4. Vérifiez le moteur :

   ```bash
   curl http://localhost:8080/health/whisper
   docker compose logs -f backend
   ```

Les fichiers, la base SQLite et les modèles Hugging Face sont stockés dans
`$DATA_PATH` (`/data` dans le conteneur). Les données survivent aux mises à jour.

Variante : `deploy/unraid/compose.example.yml` construit les mêmes images avec les vidéos dans un
dossier à part (`MEDIA_PATH`) et quelques protections du conteneur :

```bash
DATA_PATH=/mnt/user/appdata/transcribe MEDIA_PATH=/mnt/user/transcribe/media \
  docker compose -f deploy/unraid/compose.example.yml up -d --build
```

## Déployer et mettre à jour (`scripts/deploy.sh`)

```bash
./scripts/deploy.sh          # ou : make deploy
```

Le script construit l'application depuis les sources locales, met à jour la version en
marche, attend qu'elle soit saine, puis affiche l'URL et le moteur Whisper détecté.
Relancez-le après chaque modification ; si rien n'a changé, il ne redémarre rien.

| Machine | Mode par défaut | Accélération |
|---|---|---|
| Mac Apple Silicon | natif, hors Docker | GPU Apple (`mlx-whisper`) |
| Linux / Unraid | Docker | GPU NVIDIA si un conteneur de test y accède vraiment, sinon CPU |
| Mac Intel | Docker | aucune (CPU) |

Docker ne donne pas accès au GPU Apple : sur Mac, seul le mode natif est accéléré.

| Commande | `make` | Effet |
|---|---|---|
| `./scripts/deploy.sh` | `deploy` | Construit et met à jour |
| `./scripts/deploy.sh --watch` | `deploy-watch` | Redéploie quand les sources changent |
| `./scripts/deploy.sh --cpu` | `deploy-cpu` | Force Docker sur CPU |
| `./scripts/deploy.sh --gpu` | `deploy-gpu` | Force Docker avec GPU NVIDIA, échoue s'il est indisponible |
| `./scripts/deploy.sh start` / `stop` | `deploy-start` / `deploy-stop` | Démarre / arrête sans reconstruire |
| `./scripts/deploy.sh status` / `logs` | `deploy-status` / `deploy-logs` | État / logs |
| `./scripts/deploy.sh enable` / `disable` | `deploy-enable` / `deploy-disable` | Mac natif : active / désactive le démarrage automatique |

Sur un Mac Apple Silicon, ajoutez `--cpu` à `start`, `stop`, `status` ou `logs` pour viser la
version Docker. `./scripts/deploy.sh --help` liste toutes les options.

**Port.** `APP_PORT`, dans `.env` ou devant la commande ; par défaut 8090 en natif et 8080 avec
Docker. Si le port est pris, le script s'arrête avant de construire et en propose un libre.
Avec Docker, `APP_PORT=127.0.0.1:8091` limite l'accès à cette machine ; le mode natif n'écoute
que sur `127.0.0.1`.

**Transcriptions en cours.** Une mise à jour les interromprait : le script attend donc leur fin,
une heure au plus (`JOBS_TIMEOUT`, en secondes), puis abandonne en laissant l'ancienne version
en marche. Avec `--now`, il n'attend pas ; les transcriptions interrompues reprennent du début.
Un envoi de fichier encore en cours n'est pas détecté et devra être refait.

**En cas d'échec.** Si la construction échoue, la version en marche continue. Si la nouvelle
version ne devient pas saine (`DEPLOY_TIMEOUT`, 240 s), le script affiche les logs et renvoie un
code d'erreur ; le mode natif relance alors la version précédente, le mode Docker non.

**Données.** Elles sont dans `DATA_PATH` (`./data` par défaut) et ne sont jamais supprimées par
le script. La base retient le chemin complet des vidéos : celles créées avec Docker ne sont pas
lisibles en natif, et inversement. Utilisez un `DATA_PATH` différent pour chaque mode, et ne
lancez pas `make dev` ou `make run` sur les mêmes données qu'une version déployée.

**Mode natif.** Prérequis : `brew install uv node ffmpeg`. Les versions construites, les
dépendances Python et les logs (`service.log`) sont dans `.deploy/`. L'application continue de
tourner quand le terminal se ferme, mais ne redémarre seule que si vous activez le démarrage
automatique. Les modèles Whisper sont dans `~/.cache/huggingface`, sauf si `HF_HOME` est défini.

**Ollama sur le Mac.** Comme Whisper, il s'installe en natif et non dans Docker, qui n'a pas accès
au GPU Apple :

```bash
brew install ollama
brew services start ollama          # écoute sur http://127.0.0.1:11434
ollama pull gemma4:12b              # chat, compte-rendu, actions
ollama pull nomic-embed-text        # embeddings, pour les bases de connaissances d'Open WebUI
```

L'application n'impose aucun modèle : il se choisit dans **Réglages IA**, dont la liste écarte les
modèles d'embedding. L'adresse à saisir y est `http://127.0.0.1:11434` pour l'Ollama du Mac, ou
celle de l'Ollama d'Unraid.

**Démarrage automatique (mode natif).** Après un premier déploiement :

```bash
./scripts/deploy.sh enable
```

L'application redémarre une fois pour passer sous le contrôle de launchd. Elle démarre ensuite à
l'ouverture de session (pas avant : le Mac doit être déverrouillé une première fois) et se relance
après un arrêt imprévu. Si elle est cassée, launchd ne la relance qu'une fois toutes les 30 s.

- `stop` l'arrête vraiment, y compris pour les sessions suivantes, jusqu'au prochain `start` ou
  déploiement. `disable` retire le démarrage automatique et laisse l'application tourner.
- Chaque relance laisse une ligne `[deploy] Relance par launchd` dans `.deploy/service.log`, avec le
  code de sortie ou le signal du dernier arrêt quand launchd le connaît.
- Le `PATH` et les réglages passés devant la commande (`APP_PORT=…`) sont figés au lancement, dans
  `.deploy/run.sh`. Mettez les réglages durables dans `.env`, et relancez le script après un
  changement.
- L'agent est `~/Library/LaunchAgents/local.transcribe.<numéro>.plist`, un par dossier du projet.
  Lancez `disable` avant de déplacer ou de supprimer ce dossier.


## Développement local (Mac Apple Silicon)

Prérequis : Python 3.11/3.12, Node.js 20+, FFmpeg/FFprobe, `yt-dlp`, Git. `uv` est
recommandé pour créer un environnement Python 3.12 reproductible.

```bash
# 1. Dépendances Python (mlx-whisper sera installé sur Apple Silicon)
uv venv --python 3.12 .venv
UV_CACHE_DIR="$PWD/.uv-cache" uv pip install --python .venv/bin/python -r backend/requirements-dev.txt

.venv/bin/python backend/app/services/voice_models.py data/voice-models   # modèles de voix

# 2. Dépendances frontend
cd frontend && npm ci --no-audit --no-fund && cd ..

# 3. Lancer backend + frontend en développement
make dev
```

- Frontend Vite : **http://localhost:5173** (proxy `/api`, `/health` et `/ws` vers 8000).
- Backend FastAPI : **http://localhost:8000** — documentation : `/api/docs`.

Alternative avec `venv` classique :

```bash
python3.12 -m venv .venv
.venv/bin/pip install -r backend/requirements-dev.txt
```

### Build local en un seul port

```bash
make run
# http://localhost:8000
```

FastAPI détecte automatiquement `frontend/dist` et sert l’application React construite. Le
mode Docker reste séparé : Nginx sert le frontend et proxifie l’API.

## Moteurs de transcription

| Détection | Moteur | Modèle par défaut | Cache |
|---|---|---|---|
| GPU NVIDIA CUDA | `faster-whisper` + CTranslate2 | `large-v3` | `HF_HOME` |
| Apple Silicon (Metal) | `mlx-whisper` | `mlx-community/whisper-large-v3-turbo` | `HF_HOME` |
| Aucun accélérateur | `faster-whisper` CPU | `medium` | `HF_HOME` |

Forçage possible :

```dotenv
WHISPER_ENGINE=faster-whisper   # ou mlx-whisper
WHISPER_MODEL=large-v3
WHISPER_COMPUTE_TYPE=float16
WHISPER_LANGUAGE=fr             # auto par défaut
```

Le statut est exposé par `GET /health/whisper` (moteur, device, modèle, cache) et affiché
dans la sidebar. Le modèle est téléchargé au premier usage puis réutilisé hors ligne.

### Notes MLX

`mlx-whisper` n’est installé que sur macOS Apple Silicon (marqueur de plateforme dans
`requirements.txt`). La transcription utilise `mlx_whisper.transcribe()` avec
`path_or_hf_repo`, conformément à la documentation MLX.

### Notes CUDA / Unraid

Le backend GPU utilise `nvidia/cuda:12.6.3-cudnn-runtime-ubuntu24.04`, compatible avec les
pilotes récents et CTranslate2. Si le conteneur ne voit pas le GPU, vérifiez d’abord
`nvidia-smi` sur l’hôte, puis `docker compose exec backend nvidia-smi`. Le mode CPU reste
disponible sans action.

## Configuration

Toutes les variables sont optionnelles et documentées dans `.env.example`.

| Variable | Défaut | Rôle |
|---|---|---|
| `APP_NAME` | `Transcribe` | Nom affiché |
| `APP_TAGLINE` | `Studio de transcription` | Sous-titre |
| `BRAND_PRIMARY` | `#5955E8` | Couleur principale |
| `BRAND_SECONDARY` | `#8CA8F7` | Couleur secondaire |
| `BRAND_SOFT` | `#EEEDFF` | Fond doux / accent |
| `BRAND_INK` | `#17172D` | Texte principal |
| `BRAND_LOGO_URL` | vide | URL ou data-URI d’un logo carré |
| `WHISPER_ENGINE` | `auto` | `auto`, `faster-whisper`, `mlx-whisper` |
| `WHISPER_MODEL` | `auto` | Modèle explicite ou auto |
| `WHISPER_LANGUAGE` | `auto` | Langue forcée (`fr`, `en`, …) |
| `MAX_FILE_SIZE_MB` | `2048` | Taille maximale d’un fichier |
| `MAX_DURATION_MINUTES` | `180` | Durée maximale |
| `MAX_YOUTUBE_HEIGHT` | `1080` | Résolution YouTube téléchargée |
| `MAX_CONCURRENT_JOBS` | `1` | Jobs simultanés (1 recommandé) |
| `DATABASE_URL` | SQLite `/data/transcribe.db` | URL SQLAlchemy |
| `MEDIA_DIR` | `/data/media` | Stockage médias |
| `HF_HOME` | `/data/huggingface` | Cache des modèles |
| `YOUTUBE_COOKIES_FILE` | vide | Cookies `yt-dlp` si YouTube le demande |
| `VOICE_MODELS_DIR` | `DATA_DIR/voice-models` | Modèles de voix ; réglé d'office dans les images Docker et par `scripts/deploy.sh` |
| `APP_PORT` | `8080` | Port web Docker |
| `DATA_PATH` | `./data` | Volume hôte persistant |
| `AI_MAX_CONCURRENT_JOBS` | `1` | Générations IA simultanées |
| `AI_SILENCE_TIMEOUT_SECONDS` | `300` | Attente maximale sans réponse du modèle (chargement compris) |
| `AI_REQUEST_TIMEOUT_SECONDS` | `900` | Durée maximale d'un appel au modèle |
| `LOG_LEVEL` / `LOG_JSON` | `INFO` / `true` | Logs structurés |
| `TEMP_RETENTION_HOURS` | `24` | Nettoyage des fichiers temporaires |

### PostgreSQL (optionnel)

Le backend accepte une URL PostgreSQL :

```dotenv
DATABASE_URL=postgresql+psycopg://transcribe:motdepasse@postgres:5432/transcribe
```

Le schéma est créé automatiquement au démarrage. Aucun service PostgreSQL n’est inclus par
défaut, car SQLite est le mode prévu pour un serveur mono-utilisateur.

## Architecture

```text
.
├── backend/
│   ├── app/
│   │   ├── api/                 # routes HTTP, WebSocket, health
│   │   ├── services/
│   │   │   ├── engines.py       # détection + adaptateurs Whisper
│   │   │   ├── media.py         # FFprobe, FFmpeg, SRT, miniatures
│   │   │   ├── pipeline.py      # pipeline persistant
│   │   │   ├── youtube.py       # validation + yt-dlp sans shell
│   │   │   ├── runner.py        # file de jobs + reprise au redémarrage
│   │   │   ├── events.py        # broker WebSocket
│   │   │   ├── voices.py        # qui dit quoi : noms, réunions, corrections
│   │   │   ├── voice_jobs.py    # séparation des voix en tâche de fond
│   │   │   ├── voice_worker.py  # processus séparé : sherpa-onnx
│   │   │   ├── voice_models.py  # modèles de voix : sources et empreintes
│   │   │   ├── ai/              # réglages, client du modèle, compte-rendu, actions, chat
│   │   │   └── cleanup.py       # temporaires et répertoires orphelins
│   │   ├── config.py            # settings Pydantic
│   │   ├── database.py          # SQLAlchemy (SQLite/PostgreSQL)
│   │   ├── models.py            # transcriptions, segments, données IA
│   │   └── main.py              # factory FastAPI
│   ├── Dockerfile               # CPU portable
│   ├── Dockerfile.gpu           # CUDA / Unraid
│   └── tests/
├── frontend/
│   ├── src/
│   │   ├── components/          # design system, sidebar, lecteur, pipeline
│   │   ├── pages/               # Nouvelle, Bibliothèque, Détail, Réglages IA
│   │   ├── hooks/
│   │   └── lib/
│   ├── Dockerfile
│   └── nginx.conf
├── docker-compose.yml
├── docker-compose.gpu.yml
└── .env.example
```

### Pipeline

1. **Réception** : upload streamé ou `yt-dlp` avec liste d’arguments (jamais de shell).
2. **Vérification** : FFprobe, validation durée/audio/taille, miniature FFmpeg.
3. **Préparation audio** : WAV 16 kHz mono.
4. **Transcription** : moteur choisi, segments et timestamps du modèle.
5. **Enregistrement** : texte brut, segments JSON en base, fichier SRT, nettoyage audio.
6. **Terminé** : la vidéo et les exports deviennent disponibles.

Les jobs interrompus par un redémarrage sont repris si le média source existe ; sinon ils
sont marqués en erreur et expliqués à l’utilisateur.

## API principale

| Méthode | Route | Description |
|---|---|---|
| `GET` | `/health` | Santé API + base + stockage |
| `GET` | `/health/whisper` | Moteur, device, modèle, cache |
| `GET` | `/api/config` | Branding, limites, moteur |
| `POST` | `/api/transcriptions/upload` | Upload multipart streamé |
| `POST` | `/api/transcriptions/youtube` | Import YouTube |
| `GET` | `/api/transcriptions` | Bibliothèque (`q`, `sort`) |
| `GET` | `/api/transcriptions/{id}` | Détail + segments |
| `GET` | `/api/transcriptions/{id}/status` | Statut léger |
| `DELETE` | `/api/transcriptions/{id}` | Suppression + fichiers |
| `GET` | `/api/transcriptions/{id}/media` | Vidéo avec support Range |
| `GET` | `/api/transcriptions/{id}/thumbnail` | Miniature |
| `GET` | `/api/transcriptions/{id}/download` | MP4 en téléchargement |
| `GET` | `/api/transcriptions/{id}/export/txt` | Texte brut |
| `GET` | `/api/transcriptions/{id}/export/srt` | Sous-titres SRT |
| `WS` | `/ws/transcriptions/{id}` | Progression temps réel |
| `GET` `POST` | `/api/transcriptions/{id}/voices` | Voix et passages ; lancer la séparation |
| `POST` | `/api/transcriptions/{id}/voices/cancel` | Arrêter la séparation |
| `PUT` | `/api/transcriptions/{id}/voices/people/{personne}/name` · `/same-as` | Nommer, réunir ou séparer |
| `PUT` `POST` | `/api/transcriptions/{id}/voices/passages` · `/reset` | Corriger un passage, revenir à l'automatique |
| `GET` | `/api/ai/settings` | Paramétrages IA, sans les clés |
| `POST` `PUT` `DELETE` | `/api/ai/profiles[/{id}]` | Créer, modifier, supprimer un paramétrage |
| `POST` | `/api/ai/profiles/{id}/activate` · `/duplicate` | Activer, dupliquer |
| `PUT` | `/api/ai/modes/{mode}` | Paramétrage, modèle et sources d'un mode |
| `POST` | `/api/ai/models` | Modèles d'un serveur et leur taille de contexte |
| `POST` | `/api/ai/test` | Test de la connexion au modèle |
| `GET` | `/api/transcriptions/{id}/ai` | Compte-rendu, actions, conversations, générations |
| `POST` | `/api/transcriptions/{id}/ai/summary` · `/actions` | Lancer une génération |
| `POST` | `/api/transcriptions/{id}/ai/jobs/{job}/cancel` | Annuler une génération |
| `POST` `PATCH` `DELETE` | `/api/transcriptions/{id}/ai/items[/{item}]` | Corriger les actions et décisions |
| `POST` `DELETE` | `/api/transcriptions/{id}/ai/corrections[/{correction}]` · `/preview` | Corriger un terme, annuler, compter sans rien changer |
| `POST` `GET` `PATCH` `DELETE` | `/api/transcriptions/{id}/ai/chats[/{chat}]` | Conversations |
| `POST` | `/api/transcriptions/{id}/ai/chats/{chat}/messages` · `/retry` · `/stop` | Question, nouvel essai, arrêt |
| `WS` | `/ws/transcriptions/{id}/ai` | Avancement et réponses au fil de l'eau |

Les routes IA et celles des voix qui modifient quelque chose n'acceptent que du JSON.

Documentation interactive : `/api/docs`, en développement seulement. Swagger UI se charge depuis un
CDN, ce que la politique de sécurité (CSP) des images Docker et Unraid bloque : la page y reste vide,
et l'application n'y mène plus. Le schéma brut reste servi sur `/api/openapi.json`.

## Vocabulaire personnalisé

Sur la page d'accueil, la carte **Vocabulaire** contient une liste par défaut, enregistrée en
base, et un champ pour compléter cette liste le temps d'un import. Indiquez-y les noms propres
et termes techniques que Whisper écrit mal (`Anthropic`, `Claude Code`, `CLAUDE.md`). La page
d'une transcription affiche le vocabulaire employé.

- C'est un indice, pas un dictionnaire : le modèle peut encore écrire un terme autrement. La
  présence d'une liste peut aussi modifier d'autres mots ou la ponctuation.
- Whisper lit au plus 223 jetons, soit une cinquantaine de termes courts. Au-delà, la fin de la
  liste n'est pas transmise et la page de la transcription l'indique. Les termes propres à
  l'import passent en premier.
- `faster-whisper` reçoit la liste par `hotwords`, répété à chaque fenêtre de 30 secondes.
- `mlx-whisper` n'a que `initial_prompt`, limité à la première fenêtre. L'application transmet
  donc la liste au décodage de chaque fenêtre, en enveloppant `model.decode`. Si une fenêtre ne
  produit que du vocabulaire (récitation sur un silence), elle est redécodée sans la liste.

API : `GET` et `PUT /api/vocabulary` (`{"terms": [...]}`), et le champ `vocabulary` des deux
routes d'import. Les bases existantes s'ouvrent sans migration : seules des tables sont ajoutées.

## Séparation des voix

Sur une transcription terminée, **Identifier les voix** écoute l'enregistrement sur cet appareil et
écrit qui parle devant chaque passage. Un passage partagé par deux personnes s'affiche en deux
lignes. Les segments enregistrés ne changent pas. **La copie et les exports TXT et SRT portent les
noms**, calculés à chaque demande ; sans voix séparée ni passage nommé, ils restent inchangés.

- **Le nombre de personnes est approximatif et facultatif.** Il n'est pas détecté : sans réponse,
  l'application suppose environ 4 personnes. Elle cherche deux voix de plus que le nombre indiqué,
  car réunir une personne coupée en deux est facile, défaire deux personnes mélangées ne l'est pas.
- **Voix** montre pour chacune le temps de parole, des extraits à écouter, son nom et « Même personne
  que… ». Donner à une voix le nom d'une autre les réunit, après l'avoir annoncé. **Séparer** annule.
  Les voix de moins d'une minute sont signalées.
- **Un clic sur le nom devant un passage** le change pour toute la voix ou pour ce passage seulement.
  Un passage corrigé porte un crayon, garde sa correction quand la voix change de nom, et peut
  revenir au choix automatique.
- **Des passages peuvent être nommés avant la séparation** : la voix qui les contient reçoit leur nom.
  Si les noms d'une même voix diffèrent, l'application ne choisit pas et le signale.
- **Relancer** demande confirmation. Les noms suivent les voix retrouvées et les passages corrigés
  avec un nom sont gardés ; les réunions et corrections entre voix sans nom sont perdues.

**Attendez-vous à des erreurs.** Dans nos essais, environ 9 mots sur 10 vont à la bonne personne une
fois les voix réunies. Une personne qui parle moins de 15 secondes est souvent mal reconnue.

**Durée et mémoire**, mesurées sur un Mac Apple Silicon : moins d'une minute et 0,5 Go pour
15 minutes ; environ 9 minutes et 3 Go pour 3 heures. Le calcul se fait sur le processeur, une
séparation à la fois, dans un processus séparé que **Annuler** arrête vraiment.

**Données.** Tout reste local. Les empreintes vocales n'existent qu'en mémoire pendant le calcul ;
seuls les tours de parole, les noms et vos corrections sont enregistrés, et supprimés avec la
transcription.

**Modèles.** Deux fichiers (33 Mo), de source et d'empreinte SHA-256 fixées dans
`backend/app/services/voice_models.py`, installés par la construction de l'image Docker, par
`scripts/deploy.sh` ou par `make install`, jamais à l'usage :

| Modèle | Rôle | Licence |
|---|---|---|
| [pyannote segmentation 3.0](https://huggingface.co/pyannote/segmentation-3.0) | Repérer les changements de voix | MIT, © CNRS |
| [WeSpeaker ResNet34-LM VoxCeleb](https://github.com/wenet-e2e/wespeaker) | Comparer les voix | [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/deed.fr), © auteurs de WeSpeaker ; converti en ONNX, non modifié ici |

Le modèle WeSpeaker est entraîné sur [VoxCeleb](https://www.robots.ox.ac.uk/~vgg/data/voxceleb/)
(CC BY 4.0). Les deux sont exécutés par [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx)
(Apache 2.0).

## Fonctions IA

### Réglages

La page **Réglages IA** (`/reglages-ia`) garde autant de paramétrages que voulu. Chacun a un nom,
un type de service, une adresse, une clé API facultative, un modèle, une taille de contexte et un
délai de libération de la mémoire graphique. On peut les créer, modifier, dupliquer (clé comprise),
tester et supprimer. Aucune adresse n'est fournie par défaut : rien n'est envoyé tant qu'aucun
paramétrage n'existe.

![Réglages IA](docs/screenshots/24-ai-settings.png)

**Paramétrage actif.** Un seul est actif, et il sert aux trois modes. « Activer » en change en un
clic. Une génération déjà lancée, même en attente, garde celui avec lequel elle a été demandée. Le
paramétrage actif ne se supprime qu'après en avoir activé un autre, sauf s'il est le dernier.

**Réglage par mode.** Les trois modes sont des tâches différentes : chacun suit le paramétrage
actif, ou garde toujours le même. Dans ce second cas, on peut aussi prendre un autre modèle du même
serveur, sans dupliquer le paramétrage : la liste et la taille de contexte viennent du serveur,
l'adresse et la clé restent celles du paramétrage. La page montre le modèle qui sert à chaque mode.
Un mode dont le paramétrage est supprimé suit de nouveau l'actif ; si le paramétrage change de
serveur, le mode en reprend le modèle, et la page le dit.

**Modèle avec ses propres sources.** Pour le chat seulement, et désactivé par défaut : « Ce modèle
peut utiliser ses propres sources » convient à un assistant ou à une passerelle compatible OpenAI
branchés sur une base documentaire (voir [Chat IA](#chat-ia)). Un tel service reçoit le texte de la
transcription et peut le transmettre ailleurs, même s'il est sur le réseau privé : l'application ne
peut pas le savoir, et la barre latérale le signale au lieu d'affirmer « Aucune API cloud ».
L'autorisation vaut pour un modèle précis : changer de modèle ou de serveur la retire.

**Modèle.** La liste vient du serveur dès que l'adresse, et la clé si besoin, sont saisies ;
« Actualiser la liste » la relit. Pour Ollama, les modèles qui n'annoncent pas la capacité
`completion` (`nomic-embed-text`, `bge-m3`) n'y sont pas. Le nom ne se saisit à la main que si un
service compatible OpenAI ne fournit pas de liste.

**Taille de contexte.** Elle se choisit dans une liste, de 8 192 à 131 072 jetons, sans dépasser le
maximum du modèle ; chaque choix dit son effet. La valeur conseillée est présélectionnée à chaque
choix de modèle : `num_ctx` réglé sur le serveur, sinon 16 384 jetons, ou le maximum du modèle s'il
est plus petit. Une valeur déjà enregistrée hors de la liste y reste. Si un service compatible OpenAI
n'annonce pas sa limite, rien n'est conseillé : le choix se fait d'après sa documentation. Le
compte-rendu et les actions lisent au plus 6 000 jetons par partie : au-delà de 16 384, seul le chat
lit plus de texte d'un coup.

« Tester la connexion » vérifie l'adresse, la clé et le modèle, sans envoyer de transcription.

**Mise à jour depuis la première version.** Les réglages déjà enregistrés deviennent le paramétrage
actif au démarrage, clé comprise. Un mode qui avait son propre modèle ou sa propre connexion
retrouve un paramétrage à son nom, qui lui est réservé. Revenir ensuite à l'ancienne version de
l'application demande de saisir de nouveau ses réglages IA.

| Type | API utilisée | Taille de contexte |
|---|---|---|
| Ollama | native, `/api/chat` | fixée par l'application (`num_ctx`) |
| Compatible OpenAI | `/v1/chat/completions` | à déclarer : le service décide |

L'API compatible OpenAI d'Ollama ne permet pas de fixer `num_ctx` ; l'application passe donc par
l'API native, avec `truncate: false` : un texte trop long provoque une erreur au lieu d'être
tronqué en silence. Si un serveur Ollama est déclaré « compatible OpenAI », le test le signale.

**Clé API.** Chaque paramétrage a la sienne, envoyée en `Authorization: Bearer` à Ollama comme à un
service compatible OpenAI ; la supprimer ou supprimer le paramétrage l'efface. Elle est écrite dans `DATA_DIR/ai-secrets.json`, lisible par le seul compte du
service (droits `0600`), à part de la base : une copie de la base ne la contient pas, mais une
sauvegarde complète de `DATA_DIR` si. Elle n'est pas chiffrée, car l'application démarre sans mot
de passe : la clé de déchiffrement serait posée à côté et n'apporterait rien. Elle n'est jamais
renvoyée au navigateur ni journalisée. Elle est liée au protocole, à l'hôte et au port saisis :
si l'un change, elle est effacée et doit être saisie de nouveau.

**Adresse appelée par le serveur (SSRF).** C'est le serveur qui appelle l'adresse saisie. Les
adresses privées restent permises, car Ollama y est. En contrepartie : `http` et `https`
seulement, redirections non suivies, adresses de lien local refusées (dont `169.254.169.254`,
métadonnées des clouds), connexion à l'adresse IP vérifiée, délais et tailles bornés, et réponses
d'erreur du serveur jamais recopiées à l'écran. Le risque restant : une personne qui a accès à
l'application, qui n'a pas d'authentification, peut savoir si un service répond sur votre réseau.

**Confidentialité.** Si l'hôte n'est ni sur la machine ni sur le réseau privé, l'enregistrement
et l'activation demandent une confirmation. La barre latérale suit les paramétrages réellement
utilisés, l'actif et ceux choisis pour un mode, et nomme tous leurs hôtes. Elle remplace
« 100 % local » par un avertissement si l'un d'eux est hors du réseau, ou si le modèle du chat peut
utiliser ses propres sources. Un nom privé qui se met à désigner une adresse publique est refusé au moment de l'appel.

### Compte-rendu

Contexte, points clés horodatés du plus important au moins important, réserves, synthèse par thème
et personnes mentionnées. Le nombre de points et de thèmes demandé au modèle suit la durée : un thème
sous une minute, 4 à 5 pour une vidéo d'un quart d'heure à une demi-heure. Une longue vidéo est lue
par parties, dont les notes sont ensuite triées et réunies.

Les réserves sont ce que la vidéo dit elle-même de moins favorable : lien affilié ou parrainage, coût
réel d'un outil dit gratuit, limites, résultats en baisse. Celles de chaque partie sont gardées telles
quelles, sans passer par le tri. Sans réserve relevée, la rubrique n'apparaît pas ; cela ne prouve pas
qu'il n'y en a aucune. Les comptes-rendus déjà enregistrés restent lisibles ; il faut les régénérer pour l'obtenir.

Un nom seulement cité n'est pas présenté comme un participant ; seuls les noms donnés aux voix le
sont. Un nom absent du texte est écarté, comme celui que le modèle classe parmi les agents IA, logiciels ou
marques. L'ordre d'importance et le regroupement restent un choix du modèle : un détail de la vidéo
peut manquer.

### Actions & Décisions

Tâches et choix arrêtés, horodatés. Le responsable et l'échéance ne sont gardés que si leurs mots
sont prononcés près du passage cité. Chaque élément peut être coché, corrigé, supprimé ou ajouté à
la main. Régénérer après une modification demande d'abord s'il faut garder ces modifications ou
tout remplacer.

Sans nom prononcé, un responsable peut être **proposé d'après la voix** : le passage cité est dit par
une seule personne, nommée, qui s'engage elle-même sur cette action (« je m'en occupe », « je vais
envoyer… »). Une question, une demande (« tu peux t'en charger ? »), une négation, une condition ou
une parole rapportée ne proposent personne. Vous confirmez, changez ou retirez la proposition. Tant
qu'elle n'est pas confirmée, elle suit les corrections de noms et de passages ; ensuite elle ne
bouge plus. C'est une règle du code (`services/ai/owners.py`), pas un choix du modèle : mêmes mots,
même proposition. Si le modèle désigne une personne dont le nom n'est prononcé qu'ailleurs, à côté de
la même action (un récapitulatif, par exemple), elle est aussi proposée, avec un lien vers ce
passage ; un nom seulement placé devant les lignes est écarté. La règle préfère se taire plutôt que se tromper, et manque donc des engagements.

**Responsables.** Chaque action et chaque décision a son bouton : une ou plusieurs personnes, parmi les
voix nommées ou en texte libre. Ils sont gardés dans le champ `owner`, séparés par des virgules. Rien
n'est jamais proposé pour une décision. Un responsable choisi est un texte : renommer la voix ensuite
ne le change pas.

### Corriger un terme

Depuis le compte-rendu ou les actions : ancien texte, nouveau texte, nombre de remplacements, puis
remplacement partout dans le compte-rendu, les actions et les décisions. La transcription et le chat
ne changent pas. Seuls les mots entiers sont remplacés, sans tenir compte des majuscules mais en
respectant les accents ; un mot composé (`compte-rendu`, `CLAUDE.md`) est un autre mot. Le pluriel n'est
pas remplacé d'office : s'il est présent, l'écran le signale.

Les corrections sont dans leur propre table et ne s'appliquent qu'à l'affichage : elles restent après
une régénération, s'annulent une par une, et une version plus ancienne de l'application les ignore. Le
responsable proposé est toujours cherché avec les mots d'origine. Le nom d'une voix se corrige dans les
voix, pas ici. Un terme que vous tapez vous-même dans une action reste tel quel après une annulation.
Ajouter le bon terme au vocabulaire est proposé, jamais automatique.

### Copier pour un message

Compte-rendu, actions et décisions, ou tout : du texte brut avec titres et puces, sans horodatage, une
ligne « action — responsable — échéance » par action. Un responsable seulement proposé porte
« (à confirmer) ». Le texte va dans le presse-papiers et nulle part ailleurs.

### Noms des voix

Dès qu'une voix ou un passage porte un nom, le texte transmis au modèle indique qui parle pour le
compte-rendu, les actions et le chat : `[12] Marie : …`, ou `?` pour une voix sans nom. Les noms sont
donc envoyés au même serveur que le texte. Ils sont transmis comme des données, sans les signes qui
délimitent le texte. Si les noms changent ensuite, le compte-rendu et les actions indiquent qu'ils
datent d'avant ; rien n'est régénéré automatiquement.

### Chat IA

Plusieurs conversations par transcription, gardées en base : on peut les reprendre, les renommer ou
les supprimer. La réponse s'affiche au fil de l'eau et peut être arrêtée ; elle continue si la page
est rechargée.

- Le modèle ne doit répondre qu'avec la transcription, et le dire quand elle ne contient pas la
  réponse. Le serveur ne garde que les citations de lignes réellement transmises au modèle : cela
  prouve que le passage existe, pas que la réponse l'interprète bien. Une réponse sans citation est
  signalée.
- Si la transcription ne tient pas dans le contexte, chaque question la fait relire par parties :
  la réponse est plus lente, et une question du type « liste tout » peut être incomplète.
- Dans une longue conversation, les messages les plus anciens ne sont plus transmis ; la réponse
  l'indique.

Si le modèle du chat peut utiliser ses propres sources, la transcription reste prioritaire et le
reste est marqué « Hors transcription », non vérifié par l'application :

![Chat avec un modèle qui a ses propres sources](docs/screenshots/26-ai-chat-own-sources.png)

- Seule une phrase qui cite une ligne réellement transmise compte comme venant de la transcription.
  Toute autre phrase est marquée, même si le modèle ne l'annonce pas. Une phrase qui mêle les deux
  avec une citation valable n'est pas détectée.
- Les références du service (`[1]`) deviennent « réf. externe 1 », jamais un passage de la vidéo.
  Ses adresses s'affichent en texte, sans lien.
- Si l'option est retirée, les passages externes des réponses précédentes restent affichés mais ne
  sont plus transmis au modèle.
- Le compte-rendu et les actions ne s'appuient jamais que sur la transcription.

### Dossiers et bases de connaissances Open WebUI

Une transcription peut être rangée dans un dossier (page **Dossiers**, au moment de l'import ou
sur la transcription), et la bibliothèque filtrée par dossier. Sans dossier, rien ne change.

Un dossier peut être relié à une base de connaissances d'[Open WebUI](https://openwebui.com) :

1. Dans **Réglages IA**, créez un paramétrage « compatible OpenAI » dont l'adresse est celle de
   l'API d'Open WebUI, par exemple `https://openwebui.exemple.fr/api`, avec une clé API d'Open
   WebUI. Comme toutes les clés, elle reste sur le serveur et n'apparaît dans aucun log.
2. Dans **Dossiers**, choisissez ce paramétrage, une base existante (ou créez-en une) et le modèle
   du chat de ce dossier.

![Dossiers](docs/screenshots/30-folders.png)

- Chaque transcription terminée du dossier est copiée dans sa base, en Markdown : titre, date,
  durée, intervenants nommés, compte-rendu, décisions, actions puis transcription horodatée. Une
  nouvelle génération du compte-rendu ou des actions, une modification d'action ou une correction
  de terme remplace la copie, jamais deux à la fois. Changer de dossier ou supprimer la
  transcription retire la copie de l'ancienne base ; délier le dossier retire toutes ses copies.
- Les envois passent par une file gardée en base : si Open WebUI ne répond pas, nouvel essai après
  30 s, puis 1 min, 2 min… (huit essais). Un refus (clé, base supprimée) n'est pas réessayé seul.
  L'état est visible sur la transcription, avec un bouton **Renvoyer** ; **Envoyer tout le
  dossier** copie aussi les transcriptions d'avant la liaison.
- Le chat d'une transcription d'un dossier relié passe par Open WebUI avec le modèle du dossier,
  garde la transcription ouverte dans le contexte et demande une recherche dans la seule base du
  dossier. Ce qui vient d'autres réunions est marqué « Hors transcription », et les réunions
  consultées s'affichent sous la réponse, avec un lien quand c'est une transcription d'ici.

![Chat avec les réunions du dossier](docs/screenshots/36-chat-sources.png)

Routes d'Open WebUI 0.14 utilisées (sous `/api/v1`) : `GET /knowledge/`, `POST /knowledge/create`,
`POST /files/`, `GET /files/{id}/process/status`, `POST /knowledge/{id}/file/add`,
`DELETE /files/{id}` ; le chat passe par `POST /api/chat/completions` avec
`files: [{"type": "collection", "id": …}]`. Réglages : `KNOWLEDGE_DELAY_SECONDS` (attente après
un changement, 5 s) et `KNOWLEDGE_RETRY_SECONDS` (premier délai avant un nouvel essai, 30 s).

### Comptes-rendus dans Skul

Skul est un coffre Obsidian servi par obsidian-mcp, un serveur MCP personnel (non publié)
qui qui n'écrit que par des verbes. Un dossier peut y verser le **compte-rendu seul**
de chaque réunion, jamais la transcription :

1. Dans **Dossiers**, carte **Skul** : l'adresse du serveur MCP, son jeton bearer, et l'adresse publique de
   Transcribe, à laquelle chaque note renvoie. Le jeton n'est plus jamais affiché, reste dans
   `ai-secrets.json` avec les clés API, n'est envoyé qu'à cette adresse et n'apparaît dans aucun
   log. Changer l'adresse du serveur oublie le jeton. **Tester** lit les règles du coffre sans
   rien écrire.
2. Sur le dossier, **Verser dans Skul** : le domaine (la note va dans `wiki/sources/<domaine>/`),
   les étiquettes du frontmatter (par exemple `alpha, reunion, transcribe`) et, si on veut, le
   chemin d'une page existante vers laquelle chaque note pointe (par exemple
   `wiki/projects/alpha/🏢 Alpha - Index.md`).

![Skul](docs/screenshots/37-folders-skul.png)

- La note contient le titre, la date, la durée, les participants nommés, le compte-rendu, les
  décisions, les actions avec responsable et échéance, et le lien vers la transcription. Elle
  part dès qu'un compte-rendu existe, avec `status: draft`.
- L'adresse de la transcription est la clé : `vault_ingest` crée la note la première fois et,
  ensuite, répond qu'elle existe ; Transcribe remplace alors ses quatre sections (`Réunion`,
  `Compte-rendu`, `Décisions`, `Actions`) par `vault_update`, avec la révision lue. Ce qui a été
  ajouté à la main dans d'autres sections reste. Rien n'est écrit si rien n'a changé.
- Skul n'a pas de verbe de suppression : supprimer la transcription, la sortir du dossier ou
  désactiver Skul passe la note en `status: archived`. Y revenir la repasse en `draft`. Changer
  l'adresse de Transcribe change cette clé : les notes suivantes seront de nouvelles notes.
- Le texte généré ne peut pas créer de lien `[[…]]`, et la page liée est vérifiée avant chaque
  envoi : `vault_ingest` créerait sinon une page vide pour un lien vers rien.
- Même file que pour Open WebUI (essais espacés quand Skul ne répond pas, pas de nouvel essai
  après un refus du coffre ou du jeton), état visible sur la transcription.

### Choisir un modèle

Essai de décembre 2026 sur un Ollama avec GPU partagé, un seul passage par modèle. Texte : une
réunion fictive d'une heure (57 000 caractères, lue en 4 parties) contenant 9 actions et 9 décisions
connues.

| Modèle | Actions retrouvées | Décisions retrouvées | Éléments relevés | Durée actions | Durée compte-rendu |
|---|---|---|---|---|---|
| **`gemma4-16k`** | 9/9 | 9/9 | 32 | 41 s | 118 s |
| `gpt-oss-32k` | 5/9 | 9/9 | 40 | 93 s | 77 s |
| `mistral-nemo` | 6/9 | 5/9 | 75, avec doublons | 330 s | 144 s |

Réglage conseillé : `gemma4-16k`, contexte de 16 384 jetons, libération après une minute. Les
éléments en plus des 18 attendus sont surtout des tâches secondaires du dialogue. Le texte de la
réunion avait été rédigé par gemma4 autour des faits imposés, ce qui peut l'avantager.

### Génération

- À la demande, en tâche de fond, une seule à la fois (`AI_MAX_CONCURRENT_JOBS`). On peut quitter
  la page ; l'annulation coupe la connexion au modèle. Après un redémarrage, une génération
  interrompue est signalée et se relance à la main.
- Une longue transcription est lue entière, par parties qui se chevauchent, puis réunie. Une
  partie refusée pour sa taille est redécoupée ; rien n'est tronqué en silence.
- Les réponses sont validées par le serveur : structure, numéros de ligne existants, noms présents
  dans le texte. Trois essais au plus, puis un message d'erreur ; l'ancien résultat est conservé.
- Le texte transcrit est traité comme une donnée : le modèle n'a aucun outil et ses réponses sont
  affichées sans HTML. Une vidéo peut malgré tout tenter d'influencer un résumé : vérifiez avec
  les horodatages.
- Le modèle est déchargé une minute après usage par défaut (réglable).
- Logs : durée, modèle, tailles et erreurs, jamais le texte, les questions ni les réponses.

## Découpage des passages et des sous-titres

Whisper coupe souvent au milieu d'une phrase. Grâce aux horodatages des mots, l'application
redécoupe le texte de préférence en fin de phrase, sinon après une virgule ou une pause, avec au
plus 84 caractères (deux lignes équilibrées dans le SRT) et 7 secondes. Sans horodatage de mots, les
segments de Whisper sont conservés. Les transcriptions déjà enregistrées ne sont pas
redécoupées.

## Logs

Les logs sortent toujours sur la sortie standard (`docker compose logs`). Pour en garder aussi
une copie dans un fichier avec rotation :

```dotenv
LOG_FILE=logs/transcribe.log          # relatif à DATA_DIR, ou chemin absolu ; vide = désactivé
LOG_FILE_MAX_MB=10
LOG_FILE_BACKUPS=5
TRANSCRIPTION_HEARTBEAT_SECONDS=30    # intervalle du signe d'activité
```

| Message | Contenu utile |
|---|---|
| `Import refusé` | `code`, `status`, `request_id` (aussi renvoyé dans l'en-tête `X-Request-ID`) |
| `Étape terminée` | `stage`, `duration_seconds` |
| `Transcription en cours` | `elapsed_seconds` ; `audio_percent` avec faster-whisper seulement |
| `Job terminé` / `Job en échec` | `total_seconds`, `stage_seconds` |

`mlx-whisper` ne communique pas sa position : seul le temps écoulé est alors journalisé, sans
pourcentage estimé. Le texte transcrit, les liens refusés et les cookies ne sont pas
journalisés. Un fichier que l'interface refuse avant l'envoi n'atteint pas le serveur et
n'apparaît donc pas dans les logs.

## Sécurité

- Aucun appel à une API de transcription cloud. Le texte n'est envoyé qu'au serveur de modèle
  indiqué dans **Réglages IA**, et seulement quand une fonction IA est lancée.
- URL YouTube validée par liste d’hôtes et identifiant ; `subprocess` reçoit une liste
  d’arguments, jamais une chaîne shell.
- Noms de fichiers assainis, chemins média confinés sous `MEDIA_DIR`.
- Taille contrôlée avant et pendant le streaming ; durée contrôlée par FFprobe.
- Erreurs du pipeline encapsulées : le serveur ne crashe pas sur un fichier corrompu, une
  vidéo privée ou un échec de modèle.
- Logs structurés JSON, sans `print`.

L’application est **mono-utilisateur** et n’a pas d’authentification en v1. Ne l’exposez pas
directement sur Internet sans un reverse proxy authentifié.

## Tests et vérifications

```bash
make test     # pytest backend + typecheck et tests frontend
make lint     # Ruff + typecheck
```

La suite backend couvre : santé/config, upload réel avec FFmpeg, pipeline complet (moteur
simulé), doublon, recherche, exports, Range HTTP, WebSocket, suppression, erreurs de format,
taille maximale, fichier corrompu et validation YouTube. Les fonctions IA sont testées avec un faux
serveur de modèle : coupure, délai dépassé, réponse invalide, annulation, changement d'hôte, clé
absente des réponses et des logs, texte transcrit malveillant. La séparation des voix est testée avec
un faux processus : attribution, noms, réunions, corrections, relance, annulation, échecs. Les
responsables proposés ont leurs phrases d'essai dans `backend/tests/test_ai_voices.py`.

Une vérification manuelle avec le **vrai modèle MLX** a également été exécutée pendant le
développement (vidéo française générée, 2 segments, langue `fr`) ainsi qu’un import YouTube
réel (`Me at the zoo`, langue `en`, 4 segments, AV1 → H.264).

## Limites assumées de la v1

- Pas d’authentification (application locale mono-utilisateur).
- Voix : séparées, pas reconnues d'une réunion à l'autre.
- Fonctions IA : un résultat à vérifier avec les horodatages.
- Pas d’import SharePoint/Teams direct. Le point d’extension prévu est l’upload du fichier
  téléchargé par un futur script compagnon ; le champ `source` et le pipeline sont déjà
  indépendants du mode d’entrée.
- YouTube peut exiger des cookies (`YOUTUBE_COOKIES_FILE`) ou une mise à jour de `yt-dlp`.
- Si YouTube refuse la vidéo (vérification anti-robot, HTTP 403, format indisponible), seul le
  son est téléchargé, une fois : la transcription aboutit, la page l'indique (« Vidéo
  indisponible depuis YouTube, transcription faite à partir du son ») et l'étape de réception de
  l'historique des tentatives garde la raison.
- La progression fine à l’intérieur d’une transcription longue est au niveau du pipeline,
  pas au niveau du pourcentage de mots traités (les bibliothèques Whisper ne l’exposent pas
  de façon fiable).

## YouTube : droits et responsabilité

L'import YouTube s'appuie sur `yt-dlp`. Les conditions d'utilisation de YouTube encadrent le
téléchargement des vidéos. N'importez que des contenus dont vous détenez les droits, ou pour
lesquels l'ayant droit vous a donné son autorisation, et respectez les lois de votre pays. Vous êtes
seul responsable de l'usage que vous faites de cette fonction. Si vous fournissez des cookies
(`YOUTUBE_COOKIES_FILE`), utilisez un compte dédié et ne les partagez jamais.

Les réunions sont des données personnelles : informez les participants et obtenez leur consentement
avant de les enregistrer et de les transcrire.

## Support

Projet personnel **fourni tel quel, sans support ni garantie** (voir [LICENSE](LICENSE)).
Les signalements et propositions sont bienvenus, sans engagement de réponse ni de délai.

## Licences et crédits

Transcribe est distribué sous **licence MIT** (© 2026 MSKEYS CONSULTING), voir [LICENSE](LICENSE).
Il s'appuie sur des projets tiers, non inclus dans ce dépôt, chacun sous sa propre licence :

| Composant | Rôle | Licence |
|---|---|---|
| [Whisper](https://github.com/openai/whisper) (OpenAI), via [faster-whisper](https://github.com/SYSTRAN/faster-whisper) et [mlx-whisper](https://github.com/ml-explore/mlx-examples) | Transcription ; modèles téléchargés au premier usage | MIT |
| [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx) | Séparation des voix | Apache-2.0 |
| [pyannote segmentation 3.0](https://huggingface.co/pyannote/segmentation-3.0) (export ONNX de sherpa-onnx) | Détection des tours de parole | MIT |
| [WeSpeaker](https://github.com/wenet-e2e/wespeaker) ResNet34 VoxCeleb | Empreintes de voix | Apache-2.0 (code), modèle entraîné sur VoxCeleb (CC BY 4.0) |
| [yt-dlp](https://github.com/yt-dlp/yt-dlp) | Import YouTube | Unlicense |
| [FFmpeg](https://ffmpeg.org) | Vérification, audio, lecteur | LGPL/GPL selon la build |
| Polices [Inter](https://rsms.me/inter/) et [Manrope](https://github.com/sharanda/manrope) | Interface | SIL Open Font License 1.1 |

Les autres dépendances (FastAPI, SQLAlchemy, React, Vite, Tailwind, lucide…) sont sous licences
permissives (MIT, BSD, ISC, Apache-2.0) ; `psycopg` est sous LGPL-3.0.

## Dépannage

**Le moteur est indisponible**
Vérifiez `curl http://localhost:8080/health/whisper` et les logs. Sur Mac, confirmez
`mlx-whisper` ; sur Linux, `faster-whisper`. Redémarrez après installation.

**Le GPU n’est pas utilisé**
`docker compose exec backend nvidia-smi` doit afficher la RTX. Sinon, vérifiez le plugin
NVIDIA et le démon Docker, puis relancez avec l’overlay GPU.

**YouTube échoue**
Une vidéo privée, soumise à un âge minimum ou à une vérification anti-robot ne peut pas être
téléchargée. Ajoutez un fichier cookies dans le volume et renseignez
`YOUTUBE_COOKIES_FILE=/data/cookies.txt`.

**« Les modèles qui distinguent les voix ne sont pas installés »**
Relancez `scripts/deploy.sh`, ou reconstruisez l'image. En développement :
`.venv/bin/python backend/app/services/voice_models.py data/voice-models`.

**Le premier traitement est lent**
Le modèle est téléchargé et chargé en mémoire. Les traitements suivants réutilisent le cache
`/data/huggingface`.

**Les vidéos ne se lisent pas dans le navigateur**
Le pipeline produit normalement un MP4 H.264/AAC. Vérifiez les logs FFmpeg : un codec
exotique peut nécessiter un transcodage plus long.
