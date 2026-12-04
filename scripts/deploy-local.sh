#!/usr/bin/env bash
set -euo pipefail

: "${DEPLOY_ENV_FILE:?Configure a variável DEPLOY_ENV_FILE no GitHub}"
: "${DEPLOY_PROJECT_NAME:?Configure a variável DEPLOY_PROJECT_NAME no GitHub}"
: "${DEPLOY_IMAGE:?Informe a imagem aprovada pelo CI}"

if [[ "$DEPLOY_ENV_FILE" != /* || ! -r "$DEPLOY_ENV_FILE" ]]; then
    echo 'DEPLOY_ENV_FILE deve ser um caminho absoluto para um .env legível.' >&2
    exit 1
fi
if [[ ! "$DEPLOY_PROJECT_NAME" =~ ^[a-z0-9][a-z0-9_-]*$ ]]; then
    echo 'DEPLOY_PROJECT_NAME deve ser um nome válido de projeto Compose.' >&2
    exit 1
fi

cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
compose=(docker compose --project-name "$DEPLOY_PROJECT_NAME"
    --env-file "$DEPLOY_ENV_FILE" -f compose.yaml -f compose.deploy.yaml)

# Falhar antes de modificar containers se a configuração/imagem for inválida.
"${compose[@]}" config --quiet
# O pull reutiliza camadas existentes e termina antes de modificar o serviço.
docker pull "$DEPLOY_IMAGE"
docker image inspect "$DEPLOY_IMAGE" > /dev/null
# Não executar down -v: o volume de documentos deve permanecer intacto.
"${compose[@]}" up --detach --no-build --pull never --wait --wait-timeout 180 app
"${compose[@]}" ps
