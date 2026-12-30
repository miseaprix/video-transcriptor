#!/usr/bin/env bash
# Construit et déploie Transcribe depuis les sources locales :
#   - en natif sur un Mac Apple Silicon (GPU Apple, via mlx-whisper) ;
#   - avec Docker Compose ailleurs (GPU NVIDIA si disponible, sinon CPU).
# Compatible bash 3.2 (macOS) et Linux / Unraid. Aide : ./scripts/deploy.sh --help
#
# Pas de « set -e » : chaque échec est traité explicitement, car --watch doit
# survivre à un déploiement raté.
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
cd "$ROOT" || exit 1
ROOT_ID="$(printf '%s' "$ROOT" | cksum | cut -d ' ' -f 1)"

# Sans cela, certaines versions de BuildKit changent l'identifiant de l'image à
# chaque construction, et les conteneurs seraient recréés sans raison.
export BUILDX_NO_DEFAULT_ATTESTATIONS=1
# Commit affiché en bas de la colonne (build natif comme Docker), même longueur que la CI.
VITE_COMMIT="$(git rev-parse --short=8 HEAD 2>/dev/null || echo dev)"
export VITE_COMMIT

TIMEOUT="${DEPLOY_TIMEOUT:-240}"
JOBS_TIMEOUT="${JOBS_TIMEOUT:-3600}"
NATIVE_DEFAULT_PORT=8090
WATCH_INTERVAL="${WATCH_INTERVAL:-2}"
WATCH_DEBOUNCE="${WATCH_DEBOUNCE:-3}"
# Petite image glibc : nvidia-smi y est injecté par le NVIDIA Container Toolkit.
GPU_PROBE_IMAGE="${GPU_PROBE_IMAGE:-ubuntu:24.04}"

MODE=auto
MODE_OPTION=""
WATCH=false
NOW=false
COMMAND=deploy
LOCK_DIR=""
COMPOSE_FILES=(-f docker-compose.yml)

usage() {
  cat <<'HELP'
Usage : ./scripts/deploy.sh [commande] [--gpu | --cpu] [--watch] [--now]

Commandes
  deploy       (défaut) construit, met à jour, attend l'état sain, puis affiche
               l'URL et le moteur Whisper. Peut être relancé sans risque.
  start        démarre la dernière version déployée, sans reconstruire
  stop         arrête l'application (les données sont conservées)
  status       affiche l'état
  logs         suit les logs (Ctrl+C pour quitter)
  enable       mode natif : démarre l'application à l'ouverture de session et la
               relance après un arrêt imprévu (LaunchAgent macOS)
  disable      retire ce LaunchAgent ; l'application continue de tourner

Mode
  (défaut)     Mac Apple Silicon : natif, hors Docker, avec le GPU Apple (MLX)
               ailleurs : Docker, avec le GPU NVIDIA s'il fonctionne, sinon CPU
  --gpu        Docker avec GPU NVIDIA ; échoue s'il est indisponible
  --cpu        Docker sur CPU

Options de deploy
  --watch      redéploie quand les sources changent (Ctrl+C : fin de la
               surveillance, l'application continue de tourner)
  --now        n'attend pas la fin des transcriptions en cours : elles sont
               interrompues, puis reprises du début

Variables (environnement ou .env) : APP_PORT, DATA_PATH, WHISPER_*...
Variables (environnement seulement) :
  DEPLOY_TIMEOUT   secondes accordées à l'application pour être saine (240)
  JOBS_TIMEOUT     attente maximale des transcriptions en cours (3600)
  WATCH_INTERVAL   secondes entre deux vérifications des sources (2)
  WATCH_DEBOUNCE   secondes de calme attendues avant de redéployer (3)
  GPU_PROBE_IMAGE  image utilisée pour tester le GPU NVIDIA (ubuntu:24.04)

Exemple : APP_PORT=8091 ./scripts/deploy.sh
HELP
}

info() { printf '==> %s\n' "$*"; }
warn() { printf 'ATTENTION : %s\n' "$*" >&2; }
fail() { printf 'ERREUR : %s\n' "$*" >&2; }

compose() { docker compose "${COMPOSE_FILES[@]}" "$@"; }

# --- Prérequis et verrou ----------------------------------------------------

check_docker() {
  if ! command -v docker >/dev/null 2>&1; then
    fail "Docker est introuvable. Installez Docker, puis relancez."
    return 1
  fi
  if ! docker info >/dev/null 2>&1; then
    fail "Docker ne répond pas. Démarrez-le, ou vérifiez vos droits (docker info)."
    return 1
  fi
  local version
  version="$(docker compose version --short 2>/dev/null)"
  version="${version#v}"
  case "${version%%.*}" in
    '' | *[!0-9]* | 0 | 1)
      fail "Docker Compose v2 ou plus récent est requis (commande « docker compose »)."
      return 1 ;;
  esac
}

release_lock() {
  if [[ -n "$LOCK_DIR" ]]; then rm -rf "$LOCK_DIR"; fi
}

# Le verrou est gardé pendant toute la vie du script, --watch compris.
acquire_lock() {
  local dir="${TMPDIR:-/tmp}" pid
  dir="${dir%/}/transcribe-deploy-$1.lock"
  if ! mkdir "$dir" 2>/dev/null; then
    pid="$(cat "$dir/pid" 2>/dev/null)"
    # shellcheck disable=SC2009  # on vérifie un PID précis, pgrep n'aide pas
    if [[ -z "$pid" ]] || ps -p "$pid" -o args= 2>/dev/null | grep -q 'deploy\.sh'; then
      fail "Un déploiement ou un --watch est déjà en cours (PID ${pid:-inconnu}, verrou $dir)."
      return 1
    fi
    warn "Verrou abandonné par un ancien déploiement (PID $pid) : il est repris."
    rm -rf "$dir"
    if ! mkdir "$dir"; then
      fail "Impossible de créer le verrou $dir."
      return 1
    fi
  fi
  LOCK_DIR="$dir"
  echo $$ >"$dir/pid"
}

# --- Choix GPU / CPU ---------------------------------------------------------

# Lance un vrai conteneur avec le GPU : seule preuve que Docker sait l'utiliser.
probe_gpu() {
  info "Test du GPU NVIDIA dans un conteneur ($GPU_PROBE_IMAGE)..."
  local out
  if out="$(docker run --rm --gpus all -e NVIDIA_DRIVER_CAPABILITIES=compute,utility \
    --entrypoint nvidia-smi "$GPU_PROBE_IMAGE" -L 2>&1)" &&
    printf '%s\n' "$out" | grep -q '^GPU [0-9]'; then
    printf '%s\n' "$out" | grep '^GPU [0-9]'
    return 0
  fi
  printf '%s\n' "$out" | tail -n 3 >&2
  return 1
}

# Indice peu coûteux, pour ne pas télécharger d'image sur une machine sans GPU.
nvidia_hint() {
  [[ -e /proc/driver/nvidia/version ]] || command -v nvidia-smi >/dev/null 2>&1 ||
    docker info 2>/dev/null | grep -i nvidia >/dev/null
}

# sysctl répond 1 même si le terminal tourne sous Rosetta.
is_apple_silicon() {
  [[ "$(uname -s)" == Darwin && "$(sysctl -n hw.optional.arm64 2>/dev/null)" == 1 ]]
}

choose_docker_mode() {
  if [[ "$(uname -s)" == Darwin ]]; then
    if [[ "$MODE" == gpu ]]; then
      fail "--gpu est impossible sur macOS : Docker n'y donne accès à aucun GPU NVIDIA, ni au GPU Apple (Metal/MLX)."
      echo "Pour l'accélération Apple Silicon, utilisez le mode natif : ./scripts/deploy.sh, sans option." >&2
      return 1
    fi
    MODE=cpu
    info "macOS : Docker ne donne pas accès au GPU Apple (Metal/MLX), le conteneur utilisera le CPU."
    echo "    Voie accélérée sur Apple Silicon : le mode natif, ./scripts/deploy.sh sans option."
  elif [[ "$MODE" == gpu ]]; then
    if ! probe_gpu; then
      fail "--gpu demandé, mais Docker ne peut pas utiliser de GPU NVIDIA. Rien n'a été modifié."
      echo "Vérifiez nvidia-smi sur l'hôte et le NVIDIA Container Toolkit, ou utilisez --cpu." >&2
      return 1
    fi
  elif [[ "$MODE" == auto ]]; then
    if ! nvidia_hint; then
      MODE=cpu
      info "Aucun GPU NVIDIA détecté."
    elif probe_gpu; then
      MODE=gpu
    else
      MODE=cpu
      warn "un GPU NVIDIA semble présent, mais Docker ne peut pas l'utiliser : repli sur le CPU."
    fi
  fi

  if [[ "$MODE" == gpu ]]; then COMPOSE_FILES+=(-f docker-compose.gpu.yml); fi
  info "Mode : $MODE"
}

# --- Contrôles avant déploiement ----------------------------------------------

# Compose résout lui-même .env et l'environnement ; on lit son résultat.
read_config() {
  if ! CONFIG="$(compose config)"; then
    fail "Configuration Compose invalide (voir ci-dessus, puis .env)."
    return 1
  fi
  PROJECT="$(printf '%s\n' "$CONFIG" | awk '$1 == "name:" { print $2; exit }')"
  PORT="$(printf '%s\n' "$CONFIG" | awk '$1 == "published:" { gsub(/"/, "", $2); print $2; exit }')"
  HOST_IP="$(printf '%s\n' "$CONFIG" | awk '$1 == "host_ip:" { gsub(/"/, "", $2); print $2; exit }')"
  case "$PORT" in
    '' | *[!0-9]*)
      fail "APP_PORT doit désigner un seul port (valeur lue : « $PORT »)."
      return 1 ;;
  esac
  case "$HOST_IP" in
    '' | 0.0.0.0 | ::) URL="http://localhost:$PORT" ;;
    *:*) URL="http://[$HOST_IP]:$PORT" ;;
    *) URL="http://$HOST_IP:$PORT" ;;
  esac
}

# container_name est fixe : ne jamais prendre la place d'une autre installation.
check_owner() {
  local name owner dir real
  for name in $(printf '%s\n' "$CONFIG" | awk '$1 == "container_name:" { print $2 }'); do
    owner="$(docker container inspect -f '{{index .Config.Labels "com.docker.compose.project"}}' "$name" 2>/dev/null)" || continue
    dir="$(docker container inspect -f '{{index .Config.Labels "com.docker.compose.project.working_dir"}}' "$name" 2>/dev/null)"
    real="$(cd "$dir" 2>/dev/null && pwd -P)"
    if [[ "$owner" != "$PROJECT" || "${real:-$dir}" != "$ROOT" ]]; then
      fail "Le conteneur $name existe déjà et vient d'une autre installation (projet « ${owner:-aucun} », dossier « ${dir:-inconnu} »)."
      echo "Déployez depuis ce dossier-là, ou retirez d'abord ses conteneurs vous-même (docker rm -f $name). Vérifiez que DATA_PATH vise les mêmes données." >&2
      return 1
    fi
  done
}

port_busy() {
  if command -v ss >/dev/null 2>&1 && [[ -n "$(ss -ltn "sport = :$1" 2>/dev/null | tail -n +2)" ]]; then
    return 0
  fi
  if command -v lsof >/dev/null 2>&1 && lsof -nP -iTCP:"$1" -sTCP:LISTEN >/dev/null 2>&1; then
    return 0
  fi
  (exec 3<>"/dev/tcp/127.0.0.1/$1") 2>/dev/null
}

# check_port PORT_ACTUEL : le port déjà tenu par cette application est accepté.
check_port() {
  local holder candidate
  if [[ "$1" == "$PORT" ]]; then return 0; fi
  port_busy "$PORT" || return 0

  holder="$(docker ps --filter "publish=$PORT" --format '{{.Names}}' 2>/dev/null | head -n 1)"
  if [[ -n "$holder" ]]; then holder="le conteneur $holder"; else holder="un autre programme"; fi
  fail "Le port $PORT est déjà utilisé par $holder. Rien n'a été modifié."
  candidate=8090
  while [[ $candidate -lt 8190 ]] && port_busy "$candidate"; do candidate=$((candidate + 1)); done
  echo "Choisissez un port libre, par exemple : APP_PORT=$candidate ./scripts/deploy.sh (ou APP_PORT=$candidate dans .env)." >&2
  return 1
}

docker_port() {
  local current
  current="$(compose port frontend 80 2>/dev/null)"
  printf '%s' "${current##*:}"
}

docker_api() { compose exec -T backend curl -fsS --max-time 20 "http://127.0.0.1:8000$1" 2>/dev/null; }

check_docker_ready() {
  check_owner && check_port "$(docker_port)" || return 1
  if native_active && [[ "$(real_dir "$(native_state data)")" == "$(real_dir "$(data_path)")" ]]; then
    fail "L'application tourne déjà en mode natif sur les mêmes données. Arrêtez-la d'abord : ./scripts/deploy.sh stop"
    return 1
  fi
  check_library "$(data_path)" "/data/"
}

# La base retient des chemins absolus (/data/... sous Docker, chemin du Mac en
# natif) : les vidéos créées dans un mode sont introuvables dans l'autre.
check_library() {
  local foreign
  [[ -f "$1/transcribe.db" ]] && command -v sqlite3 >/dev/null 2>&1 || return 0
  case "$2" in *\'*) return 0 ;; esac
  foreign="$(sqlite3 -readonly "$1/transcribe.db" \
    "SELECT count(*) FROM transcriptions WHERE substr(source_path, 1, length('$2')) <> '$2'" 2>/dev/null)"
  if [[ "${foreign:-0}" -gt 0 ]]; then
    warn "$foreign transcription(s) de $1 viennent d'un autre mode (Docker ou natif) ou d'un autre dossier : leur vidéo ne sera pas lisible ici. Rien n'est supprimé ; utilisez plutôt un DATA_PATH par mode."
  fi
  return 0
}

real_dir() { (cd "$1" 2>/dev/null && pwd -P) || printf '%s\n' "$1"; }

# wait_for_jobs FONCTION_API : une mise à jour interromprait les transcriptions.
wait_for_jobs() {
  local count deadline=$((SECONDS + JOBS_TIMEOUT)) announced=false
  while :; do
    count="$("$1" '/api/transcriptions?limit=500' | grep -oE '"status": *"(queued|processing)"' | wc -l | tr -d ' ')"
    [[ "${count:-0}" -gt 0 ]] || return 0
    if [[ "$NOW" == true ]]; then
      warn "$count transcription(s) interrompue(s) par --now ; elles reprendront du début."
      return 0
    fi
    if [[ $SECONDS -ge $deadline ]]; then
      fail "$count transcription(s) toujours en cours après $JOBS_TIMEOUT s. L'ancienne version continue de tourner."
      echo "Relancez plus tard, ou avec --now pour les interrompre (elles reprendront du début)." >&2
      return 1
    fi
    if [[ "$announced" == false ]]; then
      info "$count transcription(s) en cours : la mise à jour attend leur fin (--now pour ne pas attendre)."
      announced=true
    fi
    sleep 3
  done
}

# --- Déploiement Docker ---------------------------------------------------------

# Si une image est construite et l'autre non, remettre les étiquettes d'origine
# évite qu'un futur « docker compose up » mélange deux versions.
build_images() {
  local image id before=""
  for image in $(compose config --images); do
    id="$(docker image inspect -f '{{.Id}}' "$image" 2>/dev/null)" && before="$before$id $image"$'\n'
  done
  info "Construction des images..."
  compose build && return 0

  printf '%s' "$before" | while read -r id image; do docker tag "$id" "$image"; done
  fail "La construction a échoué. Les conteneurs en place n'ont pas été touchés."
  return 1
}

show_failure() {
  fail "$1"
  echo "--- État des conteneurs" >&2
  compose ps -a >&2
  echo "--- Derniers logs" >&2
  compose logs --no-color --tail=60 backend frontend >&2
  echo "--- Les données ($(data_path)) sont intactes. Corrigez, puis relancez le script." >&2
}

data_path() {
  printf '%s\n' "$CONFIG" | awk '$1 == "source:" { sub(/^ *source: */, ""); print; exit }'
}

# wait_healthy SERVICE ÉCHÉANCE (échéance exprimée avec $SECONDS)
wait_healthy() {
  local id state
  info "Attente de l'état sain : $1..."
  while :; do
    id="$(compose ps -aq "$1" 2>/dev/null)"
    state="$(docker inspect -f '{{.State.Status}} {{if .State.Health}}{{.State.Health.Status}}{{end}} {{.RestartCount}}' "$id" 2>/dev/null)"
    case "$state" in
      "running healthy "*) return 0 ;;
      *unhealthy* | exited* | dead*) show_failure "$1 n'est pas sain (état : $state)."; return 1 ;;
    esac
    # Redémarrages en boucle : inutile d'attendre l'échéance.
    if [[ -n "$state" && "${state##* }" -ge 3 ]]; then
      show_failure "$1 redémarre en boucle."
      return 1
    fi
    if [[ $SECONDS -ge $2 ]]; then
      show_failure "$1 n'est pas devenu sain en $TIMEOUT s (état : ${state:-inconnu})."
      return 1
    fi
    sleep 2
  done
}

http_get() {
  if command -v curl >/dev/null 2>&1; then
    curl -fsS --noproxy '*' --max-time 30 "$1" 2>/dev/null
  else
    wget -q -T 30 -O - "$1" 2>/dev/null
  fi
}

json_field() { sed -n "s/.*\"$1\": *\"\([^\"]*\)\".*/\1/p"; }

show_engine() {
  local json device
  json="$(http_get "$URL/health/whisper")"
  device="$(printf '%s' "$json" | json_field device)"
  DEVICE="$device"
  if ! printf '%s' "$json" | grep -q '"ok": *true'; then
    warn "l'application répond, mais le moteur Whisper est indisponible : $(printf '%s' "$json" | json_field reason)"
  else
    info "Moteur Whisper : $(printf '%s' "$json" | json_field engine_label) (device $device, modèle $(printf '%s' "$json" | json_field model))"
  fi
  if [[ "$MODE" == gpu && "$device" != cuda ]]; then
    if [[ "$MODE_OPTION" == gpu ]]; then
      show_failure "--gpu demandé, mais Whisper n'utilise pas CUDA (device : ${device:-inconnu})."
      return 1
    fi
    warn "image GPU déployée, mais Whisper n'utilise pas CUDA (device : ${device:-inconnu})."
  fi
}

deploy_docker() {
  local before after deadline
  read_config && check_docker_ready && build_images && wait_for_jobs docker_api || return 1

  before="$(compose ps -q backend 2>/dev/null)"
  if [[ "$MODE" == cpu && -n "$before" && "$(docker inspect -f '{{.Config.Image}}' "$before")" == *:gpu ]]; then
    warn "le conteneur en place utilisait l'image GPU ; il passe en CPU."
  fi

  # Un service à la fois, sans --wait : l'échéance reste ainsi sous notre contrôle.
  info "Mise à jour des conteneurs..."
  deadline=$((SECONDS + TIMEOUT))
  if ! compose up -d --no-build --no-deps backend; then
    show_failure "Le backend n'a pas pu démarrer."
    return 1
  fi
  wait_healthy backend "$deadline" || return 1
  if ! compose up -d --no-build --no-deps frontend; then
    show_failure "Le frontend n'a pas pu démarrer."
    return 1
  fi
  wait_healthy frontend "$deadline" || return 1

  # Nginx ne résout « backend » qu'au démarrage : le recharger si l'adresse a pu changer.
  after="$(compose ps -q backend)"
  if [[ "$before" != "$after" ]]; then
    compose exec -T frontend nginx -s reload >/dev/null 2>&1 || warn "rechargement de Nginx impossible."
  fi

  # Contrôle de bout en bout : port publié -> Nginx -> API -> base.
  until http_get "$URL/health" | grep '"status": *"ok"' >/dev/null; do
    if [[ $SECONDS -ge $deadline ]]; then
      show_failure "Les conteneurs sont sains, mais $URL/health ne répond pas « ok »."
      return 1
    fi
    sleep 1
  done
  show_engine || return 1
  info "Application disponible : $URL"
}

# --- Mode natif (Mac Apple Silicon) ----------------------------------------------
#
# .deploy/releases/<date>/  copie du backend + frontend construit + lien vers venv
# .deploy/venv-<empreinte>/ dépendances Python, une par version de requirements.txt
# .deploy/service           processus lancé (pid, début, version, port, données)
# .deploy/run.sh            lanceur de la version en marche, avec ses réglages
# .deploy/autostart         présent si le démarrage automatique est activé
# .deploy/service.log       logs
# La version en marche ne lit jamais les sources : les modifier ne la casse pas.

STATE="$ROOT/.deploy"
# Un nom par dossier : deux copies du projet ne se disputent pas le même agent.
AGENT="local.transcribe.$ROOT_ID"
AGENT_PLIST="${HOME:-}/Library/LaunchAgents/$AGENT.plist"
AGENT_TARGET="gui/$(id -u)/$AGENT"

native_state() { sed -n "s/^$1=//p" "$STATE/service" 2>/dev/null; }

process_start() { LC_ALL=C ps -p "$1" -o lstart= 2>/dev/null; }

# Vrai seulement si le PID est bien le processus lancé par ce script : même date
# de début et même dossier de version dans sa ligne de commande.
native_running() {
  local pid
  pid="$(native_state pid)"
  [[ -n "$pid" && "$(process_start "$pid")" == "$(native_state started)" ]] &&
    ps -ww -p "$pid" -o args= 2>/dev/null | grep -qF -- "--app-dir $(native_state release)"
}

# --- Démarrage automatique (launchd)
#
# Le plist n'existe que pendant que l'application doit tourner : stop le retire,
# donc launchd ne relance rien, même à la session suivante ; start le remet.

agent_loaded() { command -v launchctl >/dev/null 2>&1 && launchctl print "$AGENT_TARGET" >/dev/null 2>&1; }

# Vrai aussi entre un arrêt imprévu et la relance par launchd.
native_active() { native_running || agent_loaded; }

agent_load() {
  local run
  run="$(printf '%s' "$STATE/run.sh" | sed 's/&/\&amp;/g; s/</\&lt;/g')"
  # ThrottleInterval : au plus un lancement toutes les 30 s si l'application est cassée.
  # Interactive : sans cela, macOS bride le processeur et le disque du service.
  mkdir -p "${AGENT_PLIST%/*}" && cat >"$AGENT_PLIST" <<PLIST || return 1
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$AGENT</string>
  <key>ProgramArguments</key><array><string>/bin/bash</string><string>$run</string></array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>30</integer>
  <key>ExitTimeOut</key><integer>15</integer>
  <key>ProcessType</key><string>Interactive</string>
</dict>
</plist>
PLIST
  launchctl bootstrap "${AGENT_TARGET%/*}" "$AGENT_PLIST" && return 0
  fail "launchd a refusé $AGENT_PLIST. Lancez la commande depuis votre session graphique et vérifiez Réglages Système > Général > Ouverture."
  return 1
}

# Retire l'agent. launchd arrête alors le service et ses ffmpeg / yt-dlp, de force après 15 s.
agent_unload() {
  local waited=0
  rm -f "$AGENT_PLIST"
  agent_loaded || return 0
  launchctl bootout "$AGENT_TARGET" 2>/dev/null
  while agent_loaded && [[ $waited -lt 30 ]]; do sleep 1; waited=$((waited + 1)); done
  if agent_loaded; then
    fail "launchd n'a pas retiré $AGENT."
    return 1
  fi
}

show_autostart() {
  if [[ ! -f "$STATE/autostart" ]]; then
    info "Démarrage automatique : désactivé."
  elif agent_loaded; then
    info "Démarrage automatique : activé ($AGENT)."
  else
    info "Démarrage automatique : activé, mais suspendu jusqu'au prochain start ou deploy."
  fi
}

native_api() { http_get "http://127.0.0.1:$(native_state port)$1"; }

# Lit un réglage comme Compose : l'environnement d'abord, puis .env.
setting() {
  local value
  if [[ -n "${!1:-}" ]]; then printf '%s' "${!1}"; return; fi
  value="$(sed -n "s/^[[:space:]]*\(export \)\{0,1\}$1[[:space:]]*=[[:space:]]*//p" .env 2>/dev/null | tail -n 1 | tr -d '\r')"
  case "$value" in
    \"*) value="${value#\"}"; value="${value%%\"*}" ;;
    \'*) value="${value#\'}"; value="${value%%\'*}" ;;
    *) value="$(printf '%s' "$value" | sed 's/[[:space:]]#.*//; s/[[:space:]]*$//')" ;;
  esac
  printf '%s' "$value"
}

native_config() {
  local port
  port="$(setting APP_PORT)"
  port="${port:-$NATIVE_DEFAULT_PORT}"
  PORT="${port##*:}"
  case "$port" in
    "$PORT" | "127.0.0.1:$PORT") ;;
    *) fail "Le mode natif n'écoute que sur 127.0.0.1 (APP_PORT lu : « $port »)."; return 1 ;;
  esac
  case "$PORT" in
    '' | *[!0-9]*) fail "APP_PORT doit être un numéro de port (valeur lue : « $port »)."; return 1 ;;
  esac
  URL="http://127.0.0.1:$PORT"

  DATA="$(setting DATA_PATH)"
  DATA="${DATA:-./data}"
  # shellcheck disable=SC2088  # le tilde vient de .env, il n'est pas encore développé
  case "$DATA" in
    "~/"*) DATA="$HOME/${DATA#"~/"}" ;;
    /*) ;;
    *) DATA="$ROOT/${DATA#./}" ;;
  esac
  if [[ "$COMMAND" == deploy || "$COMMAND" == start ]]; then
    mkdir -p "$DATA" || { fail "Impossible de créer DATA_PATH ($DATA)."; return 1; }
  fi
  DATA="$(real_dir "$DATA")"
  # Tout ce qui, hors des sources, change le comportement du service.
  SETTINGS="$PORT|$DATA|$( (cat .env 2>/dev/null; env | grep -E '^(APP_|BRAND_|DATABASE_URL|MEDIA_DIR|HF_|WHISPER_|MAX_|YOUTUBE_|CORS_|LOG_|TEMP_RET|MODEL_WARMUP)' | sort) | cksum)"
  return 0
}

check_native() {
  local tool missing="" mount
  for tool in node npm ffmpeg ffprobe; do
    command -v "$tool" >/dev/null 2>&1 || missing="$missing $tool"
  done
  if [[ -n "$missing" ]]; then
    fail "Outils manquants pour le mode natif :$missing. Avec Homebrew : brew install node ffmpeg"
    return 1
  fi
  if ! command -v uv >/dev/null 2>&1 && ! command -v python3.12 >/dev/null 2>&1 && ! command -v python3.11 >/dev/null 2>&1; then
    fail "Python 3.12 est requis. Avec Homebrew : brew install uv (ou python@3.12)"
    return 1
  fi
  # Deux applications sur la même base traiteraient deux fois les mêmes vidéos.
  mount="$(docker ps -q --filter name='^transcribe-backend$' 2>/dev/null)"
  if [[ -n "$mount" ]]; then
    mount="$(docker inspect -f '{{range .Mounts}}{{if eq .Destination "/data"}}{{.Source}}{{end}}{{end}}' "$mount" 2>/dev/null)"
    if [[ "$(real_dir "$mount")" == "$DATA" ]]; then
      fail "Le conteneur transcribe-backend utilise déjà les mêmes données. Arrêtez-le d'abord : ./scripts/deploy.sh stop --cpu"
      return 1
    fi
  fi
  local current=""
  if native_active; then current="$(native_state port)"; fi
  check_port "$current"
}

# Dépendances Python dans un environnement à part, créé une fois par contenu de
# requirements.txt ; celui de la version en marche n'est jamais modifié.
native_venv() {
  VENV="$STATE/venv-$(cksum <backend/requirements.txt | tr ' ' '-')"
  if [[ -f "$VENV/.complete" ]]; then return 0; fi
  info "Installation des dépendances Python..."
  rm -rf "$VENV"
  if command -v uv >/dev/null 2>&1; then
    UV_CACHE_DIR="${UV_CACHE_DIR:-$ROOT/.uv-cache}" uv venv --quiet --python 3.12 "$VENV" &&
      UV_CACHE_DIR="${UV_CACHE_DIR:-$ROOT/.uv-cache}" uv pip install --quiet --python "$VENV/bin/python" -r backend/requirements.txt
  else
    "$(command -v python3.12 || command -v python3.11)" -m venv "$VENV" &&
      "$VENV/bin/pip" install --quiet -r backend/requirements.txt
  fi && touch "$VENV/.complete"
}

native_frontend() {
  local lock marker=frontend/node_modules/.transcribe-lock
  lock="$(cksum <frontend/package-lock.json)"
  if [[ "$(cat "$marker" 2>/dev/null)" != "$lock" ]]; then
    info "Installation des dépendances du frontend..."
    npm ci --prefix frontend --no-audit --no-fund && printf '%s\n' "$lock" >"$marker" || return 1
  fi
  info "Construction du frontend..."
  npm run build --prefix frontend -- --outDir "$1/dist" --emptyOutDir
}

# Vérifiés par empreinte à chaque déploiement, téléchargés seulement s'ils manquent.
native_voice_models() {
  info "Contrôle des modèles de voix..."
  SSL_CERT_FILE="${SSL_CERT_FILE:-$("$VENV/bin/python" -m certifi)}" \
    "$VENV/bin/python" backend/app/services/voice_models.py "$STATE/voice-models"
}

# Remplace le sous-shell courant par une commande, avec l'environnement du service
# (à appeler avec « & » ou entre parenthèses). Le .env écrit pour Docker
# contient des chemins /data/..., à traduire vers le vrai dossier de données.
native_env() {
  local release="$1" data="$2" name value
  shift 2
  for name in DATABASE_URL MEDIA_DIR HF_HOME YOUTUBE_COOKIES_FILE; do
    value="$(setting "$name")"
    case "$value" in
      sqlite:////data/*) export "$name=sqlite:///$data/${value#sqlite:////data/}" ;;
      /data/*) export "$name=$data/${value#/data/}" ;;
    esac
  done
  export DATA_DIR="$data" FRONTEND_DIST="$release/dist" PATH="$release/venv/bin:$PATH"
  export PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 VOICE_MODELS_DIR="$STATE/voice-models"
  exec "$@"
}

# Construit une version complète à part. Renvoie son dossier dans RELEASE.
native_build() {
  local check
  RELEASE="$STATE/releases/$(date +%Y%m%d-%H%M%S)-$$-$RANDOM"
  mkdir -p "$RELEASE" &&
    native_venv &&
    native_voice_models &&
    ln -s "$VENV" "$RELEASE/venv" &&
    cp -R backend/app "$RELEASE/app" &&
    native_frontend "$RELEASE" || return 1
  # Charger l'application à blanc révèle une erreur Python ou un réglage invalide
  # avant d'arrêter l'ancienne version. Données factices : rien n'est touché.
  info "Contrôle du backend..."
  check="$(mktemp -d)" || return 1
  (
    unset MEDIA_DIR
    export DATABASE_URL="sqlite:///$check/check.db"
    export PYTHONPATH="$RELEASE"
    native_env "$RELEASE" "$check" "$RELEASE/venv/bin/python" -c 'import app.main' >"$check/log" 2>&1
  ) || { tail -n 20 "$check/log" >&2; rm -rf "$check"; return 1; }
  rm -rf "$check"
  printf '%s\n' "$1" >"$RELEASE/source"
}

native_stop() {
  local pid waited=0
  agent_unload || return 1
  native_running || { rm -f "$STATE/service"; return 0; }
  pid="$(native_state pid)"
  kill -TERM "$pid" 2>/dev/null
  while native_running && [[ $waited -lt 15 ]]; do sleep 1; waited=$((waited + 1)); done
  # Une transcription MLX ne s'interrompt pas toute seule. Le service est chef de
  # son propre groupe : on n'atteint que lui et ses ffmpeg / yt-dlp.
  if native_running || [[ -n "$(ps -axo pgid= | awk -v p="$pid" '$1 == p' | head -n 1)" ]]; then
    kill -KILL -- "-$pid" 2>/dev/null
    sleep 1
  fi
  if native_running; then
    fail "Impossible d'arrêter le service (PID $pid)."
    return 1
  fi
  rm -f "$STATE/service"
}

# Écrit le lanceur commun au lancement direct et à launchd, qui n'a ni le PATH ni
# les variables du terminal : les réglages y sont figés. Il peut contenir des
# secrets (DATABASE_URL), d'où les droits restreints.
native_runner() {
  local release="$1" saved
  # shellcheck disable=SC2016  # développé par le bash lancé, avec l'environnement du service
  saved="$(native_env "$release" "$DATA" /bin/bash -c 'for name in $(compgen -e |
    grep -E "^(APP_|BRAND_|DATA_DIR|DATABASE_URL|DB_ECHO|MEDIA_DIR|FRONTEND_DIST|HF_|HUGGINGFACE_|WHISPER_|MAX_|UPLOAD_|YOUTUBE_|CORS_|LOG_|TEMP_RET|MODEL_WARMUP|TRANSCRIPTION_|PUBLIC_BASE_URL|VOICE_|PYTHONDONTWRITEBYTECODE|PYTHONUNBUFFERED|PATH$|LANG$|LC_|TZ$|SSL_CERT_|(http|https|all|no)_proxy$|(HTTP|HTTPS|ALL|NO)_PROXY$)"
    ); do declare -p "$name"; done')" || return 1
  rm -f "$STATE/run.sh"
  (
    umask 077
    {
      printf '#!/bin/bash\n# Généré par scripts/deploy.sh à chaque lancement : ne pas modifier.\n%s\n' "$saved"
      printf 'ROOT=%q STATE=%q RELEASE=%q PORT=%q DATA=%q SETTINGS=%q AGENT_TARGET=%q\n' \
        "$ROOT" "$STATE" "$release" "$PORT" "$DATA" "$SETTINGS" "$AGENT_TARGET"
      cat <<'RUN'
cd "$ROOT" || exit 1
log="$STATE/service.log"
if [[ -f "$log" && "$(wc -c <"$log")" -gt 20000000 ]]; then mv "$log" "$log.1"; fi
exec </dev/null >>"$log" 2>&1
# deploy.sh efface « service » avant de lancer : s'il est là, c'est launchd qui relance.
if [[ -f "$STATE/service" ]]; then
  printf '%s [deploy] Relance par launchd après un arrêt imprévu ou une ouverture de session : ancien PID %s, nouveau PID %s.\n' \
    "$(date '+%Y-%m-%dT%H:%M:%S%z')" "$(sed -n 's/^pid=//p' "$STATE/service")" "$$"
  launchctl print "$AGENT_TARGET" 2>/dev/null | grep -E '^[[:space:]]*(runs|last exit code|last terminating signal) ='
fi
# « exec » garde le PID et la date de début : deploy.sh reconnaît ainsi le service.
printf 'pid=%s\nstarted=%s\nrelease=%s\nport=%s\ndata=%s\nsettings=%s\n' \
  "$$" "$(LC_ALL=C ps -p $$ -o lstart=)" "$RELEASE" "$PORT" "$DATA" "$SETTINGS" >"$STATE/service.tmp" &&
  mv "$STATE/service.tmp" "$STATE/service" || exit 1
exec "$RELEASE/venv/bin/python" -m uvicorn app.main:app --app-dir "$RELEASE" --host 127.0.0.1 --port "$PORT" \
  --workers 1 --timeout-graceful-shutdown 5
RUN
    } >"$STATE/run.sh"
  )
}

# native_launch VERSION : lance cette version et attend qu'elle soit saine.
native_launch() {
  local release="$1" log="$STATE/service.log" pid="" deadline=$((SECONDS + TIMEOUT)) start_deadline=$((SECONDS + 15))
  rm -f "$STATE/service"
  native_runner "$release" || { fail "Impossible d'écrire $STATE/run.sh."; return 1; }
  if [[ -f "$STATE/autostart" ]]; then
    agent_load || { native_stop; return 1; }
  else
    # setsid : Ctrl+C dans ce terminal, ou sa fermeture, n'arrête pas le service.
    "$release/venv/bin/python" -c \
      'import os, sys; os.setsid(); os.execv("/bin/bash", ["/bin/bash", sys.argv[1]])' \
      "$STATE/run.sh" </dev/null >>"$log" 2>&1 &
  fi
  info "Attente de l'état sain..."
  while [[ -z "$pid" && $SECONDS -lt $start_deadline ]]; do
    sleep 0.2
    pid="$(native_state pid)"
  done
  until [[ -n "$pid" ]] && kill -0 "$pid" 2>/dev/null && native_api /health | grep '"status": *"ok"' >/dev/null; do
    if [[ -z "$pid" ]] || ! kill -0 "$pid" 2>/dev/null || [[ $SECONDS -ge $deadline ]]; then
      fail "Le service n'est pas devenu sain. Derniers logs ($log) :"
      tail -n 40 "$log" >&2
      native_stop
      return 1
    fi
    sleep 1
  done
  printf '%s\n' "$release" >"$STATE/current"
}

show_native() {
  show_engine || return 1
  if [[ "$DEVICE" != metal ]]; then
    warn "Whisper n'utilise pas le GPU Apple ; vérifiez WHISPER_ENGINE (auto ou mlx-whisper)."
  fi
  info "Application disponible : $URL"
  echo "    Données : $DATA"
}

# Garde la version en marche et la précédente, avec leurs environnements Python.
native_cleanup() {
  local dir keep
  for dir in "$STATE"/releases/*; do
    if [[ -d "$dir" && "$dir" != "$1" && "$dir" != "$2" ]]; then rm -rf "$dir"; fi
  done
  keep="$(for dir in "$STATE"/releases/*; do readlink "$dir/venv"; done)"
  for dir in "$STATE"/venv-*; do
    if [[ -d "$dir" ]] && ! printf '%s\n' "$keep" | grep -qxF "$dir"; then rm -rf "$dir"; fi
  done
}

deploy_native() {
  local source previous="" new
  native_config && check_native || return 1
  check_library "$DATA" "$DATA/"
  mkdir -p "$STATE"
  source="$(fingerprint backend/app backend/requirements.txt frontend)"
  if native_active; then previous="$(native_state release)"; fi

  new="$(cat "$STATE/current" 2>/dev/null)"
  if [[ -n "$new" && "$(cat "$new/source" 2>/dev/null)" == "$source" && -x "$new/venv/bin/python" ]]; then
    if [[ -n "$previous" && "$(native_state settings)" == "$SETTINGS" ]] && native_api /health | grep '"status": *"ok"' >/dev/null; then
      info "Déjà à jour, rien à redémarrer."
      show_native
      return
    fi
    info "Sources inchangées : pas de reconstruction."
  else
    if ! native_build "$source"; then
      rm -rf "$RELEASE"
      fail "La construction a échoué. La version en place n'a pas été touchée."
      return 1
    fi
    new="$RELEASE"
  fi

  if [[ -n "$previous" ]]; then wait_for_jobs native_api || return 1; fi
  info "Bascule vers la nouvelle version..."
  native_stop || return 1
  if ! native_launch "$new"; then
    if [[ -n "$previous" && "$previous" != "$new" ]]; then
      warn "retour à la version précédente."
      if native_launch "$previous"; then info "Version précédente relancée : $URL"; fi
    fi
    echo "Les données ($DATA) sont intactes." >&2
    return 1
  fi
  native_cleanup "$new" "${previous:-$new}"
  show_native
}

native_enable() {
  local release was_active=false
  release="$(cat "$STATE/current" 2>/dev/null)"
  if [[ ! -d "$release/app" ]]; then fail "Aucune version déployée. Lancez d'abord ./scripts/deploy.sh"; return 1; fi
  if [[ -f "$STATE/autostart" ]] && agent_loaded; then show_autostart; return 0; fi
  check_native || return 1
  if native_active; then was_active=true; wait_for_jobs native_api || return 1; fi
  info "Passage de l'application sous le contrôle de launchd..."
  native_stop && touch "$STATE/autostart" || return 1
  if ! native_launch "$release"; then
    rm -f "$STATE/autostart"
    fail "Le démarrage automatique n'a pas été activé."
    if [[ "$was_active" == true ]] && native_launch "$release"; then info "Application relancée sans démarrage automatique : $URL"; fi
    return 1
  fi
  show_autostart
  show_native
}

native_disable() {
  local release was_active=false
  if [[ ! -f "$STATE/autostart" ]] && ! agent_loaded; then show_autostart; return 0; fi
  release="$(cat "$STATE/current" 2>/dev/null)"
  if native_active; then was_active=true; wait_for_jobs native_api || return 1; fi
  native_stop && rm -f "$STATE/autostart" || return 1
  show_autostart
  if [[ "$was_active" == true ]]; then
    info "Relance de l'application hors de launchd..."
    check_native && native_launch "$release" && show_native
  fi
}

native_command() {
  native_config || return 1
  case "$COMMAND" in
    start)
      local release
      release="$(cat "$STATE/current" 2>/dev/null)"
      # Agent chargé sans processus : arrêt imprévu tout récent, ou application cassée.
      if native_running; then info "Déjà démarrée : http://127.0.0.1:$(native_state port)"; return 0; fi
      if [[ ! -d "$release/app" ]]; then fail "Aucune version déployée. Lancez d'abord ./scripts/deploy.sh"; return 1; fi
      check_native && native_stop && native_launch "$release" && show_native ;;
    stop)
      if ! native_active; then info "L'application n'est pas en marche."; return 0; fi
      wait_for_jobs native_api && native_stop && info "Application arrêtée. Les données sont conservées." ;;
    enable) native_enable ;;
    disable) native_disable ;;
    status)
      show_autostart
      if ! native_running; then
        if agent_loaded; then fail "Arrêtée, launchd va la relancer (au plus toutes les 30 s). En cas d'échecs répétés : ./scripts/deploy.sh logs"; return 1; fi
        info "Arrêtée (mode natif)."
        return 3
      fi
      PORT="$(native_state port)"; URL="http://127.0.0.1:$PORT"; DATA="$(native_state data)"
      info "En marche (mode natif), PID $(native_state pid), version $(basename "$(native_state release)")"
      if ! native_api /health | grep '"status": *"ok"' >/dev/null; then fail "$URL/health ne répond pas « ok »."; return 1; fi
      show_native ;;
    logs)
      if [[ ! -f "$STATE/service.log" ]]; then fail "Aucun log : l'application n'a jamais été lancée."; return 1; fi
      tail -n 100 -F "$STATE/service.log" ;;
  esac
}

docker_command() {
  read_config || return 1
  case "$COMMAND" in
    # Pas de « up » ici : il pourrait recréer les conteneurs avec d'autres réglages.
    start) check_docker_ready && compose start && info "Démarrée : $URL" ;;
    stop) check_owner && wait_for_jobs docker_api && compose stop && info "Application arrêtée. Les données sont conservées." ;;
    status) compose ps -a ;;
    logs) compose logs -f --tail=100 ;;
  esac
}

# --- Surveillance ----------------------------------------------------------------

# Empreinte du contenu des chemins donnés, sans les fichiers générés.
fingerprint() {
  find "$@" \
    \( -name node_modules -o -path frontend/dist -o -path backend/data -o -path backend/tests -o -name '.venv' \
    -o -name __pycache__ -o -name '.*cache' -o -name .vite \) -prune -o \
    -type f ! -name '*.pyc' ! -name .DS_Store ! -name '*.sw?' ! -name '*~' \
    -exec cksum {} + 2>/dev/null | sort | cksum
}

watched() { fingerprint backend frontend docker-compose*.yml .env; }

deploy_once() {
  if [[ "$MODE" == native ]]; then deploy_native; else deploy_docker; fi
}

watch_sources() {
  local deployed current next
  deployed="$(watched)"
  deploy_once || warn "premier déploiement en échec ; nouvel essai à la prochaine modification."
  info "Surveillance des sources (Ctrl+C pour arrêter)."
  while :; do
    sleep "$WATCH_INTERVAL"
    current="$(watched)"
    [[ "$current" != "$deployed" ]] || continue
    # Regrouper : attendre que les sources ne bougent plus.
    while sleep "$WATCH_DEBOUNCE"; next="$(watched)"; [[ "$next" != "$current" ]]; do
      current="$next"
    done
    [[ "$current" != "$deployed" ]] || continue
    info "Modification détectée ($(date '+%H:%M:%S')) : redéploiement."
    # Empreinte prise avant la construction : une modification faite pendant
    # celle-ci déclenchera un autre déploiement, après celui-ci.
    deployed="$current"
    deploy_once || warn "déploiement en échec ; nouvel essai à la prochaine modification."
    info "Surveillance des sources (Ctrl+C pour arrêter)."
  done
}

# --- Programme principal -----------------------------------------------------------

while [[ $# -gt 0 ]]; do
  case "$1" in
    --gpu | --cpu)
      if [[ -n "$MODE_OPTION" && "$MODE_OPTION" != "${1#--}" ]]; then
        fail "--gpu et --cpu sont incompatibles."
        exit 2
      fi
      MODE_OPTION="${1#--}"
      MODE="$MODE_OPTION" ;;
    --watch) WATCH=true ;;
    --now) NOW=true ;;
    deploy | start | stop | status | logs | enable | disable) COMMAND="$1" ;;
    -h | --help) usage; exit 0 ;;
    *) fail "Option inconnue : $1"; usage >&2; exit 2 ;;
  esac
  shift
done
for value in "$TIMEOUT" "$JOBS_TIMEOUT"; do
  case "$value" in
    '' | *[!0-9]*) fail "DEPLOY_TIMEOUT et JOBS_TIMEOUT sont des nombres de secondes."; exit 2 ;;
  esac
done
if [[ "$WATCH" == true && "$COMMAND" != deploy ]]; then
  fail "--watch ne s'utilise qu'avec deploy."
  exit 2
fi

trap release_lock EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

if [[ -z "$MODE_OPTION" ]] && is_apple_silicon; then
  MODE=native
elif [[ "$COMMAND" == enable || "$COMMAND" == disable ]]; then
  fail "$COMMAND ne concerne que le mode natif (Mac Apple Silicon, sans --cpu ni --gpu)."
  exit 2
else
  check_docker || exit 1
  # Avec -f, Compose ne charge plus seul le fichier override de l'utilisateur.
  if [[ -f docker-compose.override.yml ]]; then
    COMPOSE_FILES+=(-f docker-compose.override.yml)
  fi
fi

# Consultation seule : pas de verrou, utilisable pendant un --watch.
if [[ "$COMMAND" == status || "$COMMAND" == logs ]]; then
  if [[ "$MODE" == native ]]; then native_command; else docker_command; fi
  exit
fi

# Un seul verrou par dossier, commun aux deux modes.
acquire_lock "$ROOT_ID" || exit 1

if [[ "$COMMAND" != deploy ]]; then
  if [[ "$MODE" == native ]]; then native_command; else docker_command; fi
  exit
fi

if [[ "$MODE" == native ]]; then
  info "Mode : natif (Mac Apple Silicon, GPU Apple via MLX)"
else
  choose_docker_mode || exit 1
fi

if [[ "$WATCH" == true ]]; then
  # Port occupé ou conteneur étranger : s'arrêter tout de suite plutôt que surveiller.
  if [[ "$MODE" == native ]]; then
    native_config && check_native || exit 1
  else
    read_config && check_docker_ready || exit 1
  fi
  watch_sources
else
  deploy_once
fi
