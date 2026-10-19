#!/bin/sh
set -eu
umask 077
script_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
. "$script_dir/env-lib.sh"
cd "${1:-$script_dir/..}"

fresh=0
if [ ! -f .env ]; then cp .env.example .env; fresh=1; fi
db_values
if [ "$fresh" = 0 ] && [ -z "$db_password" ] &&
    ! awk '/^[[:space:]]*(export[[:space:]]+)?CORE_DB_PASSWORD=/{found=1} END{exit !found}' .env; then
    printf '%s\n' 'Legacy configuration has no database password field. Run make db-password to upgrade it without deleting data.' >&2
    exit 1
fi
case "$db_password" in
    dev)
        printf '%s\n' 'Legacy database password detected. Run make db-password to update it without deleting data.' >&2
        exit 1 ;;
    '')
        db_password=$(random_password)
        write_env .env CORE_DB_PASSWORD "$db_password" ;;
esac
# Generated passwords are hexadecimal. Custom values must also be URL-safe because
# Compose constructs DATABASE_URL from them; refuse malformed credentials early.
case "$db_password" in
    *[!A-Za-z0-9_-]*)
        printf '%s\n' 'CORE_DB_PASSWORD must be URL-safe (letters, digits, _ or -). Use make db-password to generate one.' >&2
        exit 1 ;;
esac
chmod 600 .env

if [ ! -f core/.env ]; then cp core/.env.example core/.env; fi
if [ -z "$(read_env core/.env DATABASE_URL)" ]; then
    write_env core/.env DATABASE_URL "postgresql://${db_user}:${db_password}@127.0.0.1:${db_port}/${db_name}"
fi
chmod 600 core/.env
if [ ! -f llm/.env ]; then cp llm/.env.example llm/.env; fi
chmod 600 llm/.env
