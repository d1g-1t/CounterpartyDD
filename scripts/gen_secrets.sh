#!/usr/bin/env bash
# Генерирует секреты в .env. Не печатает значения секретов.
set -euo pipefail

ENV_FILE="${1:-.env}"
if [[ ! -f "$ENV_FILE" ]]; then
  echo "ERROR: $ENV_FILE не найден" >&2
  exit 1
fi

rand_hex() {
  if command -v openssl >/dev/null 2>&1; then
    openssl rand -hex 32
  else
    python3 -c "import secrets; print(secrets.token_hex(32))"
  fi
}

# Плейсхолдеры: change-me*, replace-with-*, CHANGE_ME, пустые значения известных ключей
is_placeholder() {
  local val="$1"
  [[ -z "$val" ]] \
    || [[ "$val" == change-me* ]] \
    || [[ "$val" == replace-with-* ]] \
    || [[ "$val" == CHANGE_ME* ]] \
    || [[ "$val" == *change-me* ]]
}

get_var() {
  local key="$1"
  local line
  line=$(grep -E "^${key}=" "$ENV_FILE" | tail -n1 || true)
  if [[ -z "$line" ]]; then
    echo ""
    return
  fi
  echo "${line#*=}"
}

set_var() {
  local key="$1"
  local val="$2"
  if grep -qE "^${key}=" "$ENV_FILE"; then
    # escape for sed: &, \, /
    local esc
    esc=$(printf '%s' "$val" | sed -e 's/[\/&]/\\&/g')
    sed -i -E "s|^${key}=.*|${key}=${esc}|" "$ENV_FILE"
  else
    printf '%s=%s\n' "$key" "$val" >>"$ENV_FILE"
  fi
}

POSTGRES_USER=$(get_var POSTGRES_USER)
POSTGRES_USER=${POSTGRES_USER:-cdd}
POSTGRES_DB=$(get_var POSTGRES_DB)
POSTGRES_DB=${POSTGRES_DB:-counterparty_dd}

POSTGRES_PASSWORD=$(get_var POSTGRES_PASSWORD)
if is_placeholder "$POSTGRES_PASSWORD"; then
  POSTGRES_PASSWORD=$(rand_hex)
  set_var POSTGRES_PASSWORD "$POSTGRES_PASSWORD"
fi

TOKEN_SECRET=$(get_var CDD_TOKEN_SECRET)
if is_placeholder "$TOKEN_SECRET"; then
  TOKEN_SECRET=$(rand_hex)
  set_var CDD_TOKEN_SECRET "$TOKEN_SECRET"
fi

AUDIT_SECRET=$(get_var CDD_AUDIT_SECRET)
if is_placeholder "$AUDIT_SECRET"; then
  AUDIT_SECRET=$(rand_hex)
  set_var CDD_AUDIT_SECRET "$AUDIT_SECRET"
fi

# Согласованные URL (внутри сети compose)
set_var CDD_DATABASE_URL \
  "postgresql+asyncpg://${POSTGRES_USER}:${POSTGRES_PASSWORD}@postgres:5432/${POSTGRES_DB}"
set_var CDD_REDIS_URL \
  "redis://redis:6379/0"
set_var CDD_TEST_DATABASE_URL \
  "postgresql+asyncpg://${POSTGRES_USER}:${POSTGRES_PASSWORD}@postgres:5432/counterparty_dd_test"
set_var CDD_TEST_REDIS_URL \
  "redis://redis:6379/15"

echo "Секреты сгенерированы в $ENV_FILE (значения не выводятся)"
