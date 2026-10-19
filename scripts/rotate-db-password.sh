#!/bin/sh
set -eu
umask 077
script_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
. "$script_dir/env-lib.sh"
cd "${1:-$script_dir/..}"
compose() { CORE_DB_PASSWORD=$db_password ${RELAY_COMPOSE:-docker compose} "$@"; }

if [ ! -f .env ]; then
    sh "$script_dir/setup-env.sh" "$PWD"
    printf '%s\n' 'Generated fresh configuration. No existing database password was changed.'
    exit 0
fi
db_values
if [ -z "$db_password" ]; then
    # Only used to render Compose/start a fresh volume; a populated volume ignores
    # this initialization variable. Do not write .env before ALTER ROLE succeeds.
    db_password=$(random_password)
fi
backup=.env.db-password.previous
if [ -f "$backup" ] && ! cmp -s .env "$backup"; then
    printf '%s\n' 'A previous password backup already exists. Keep it securely elsewhere before rotating again.' >&2
    exit 1
fi
temporary=$(mktemp .env.next.XXXXXX)
trap 'rm -f "$temporary"' EXIT HUP INT TERM
cp .env "$temporary"
next_password=$(random_password)
write_env "$temporary" CORE_DB_PASSWORD "$next_password"
cp .env "$backup"
chmod 600 "$backup"

# Start the existing database volume with its current credentials. PostgreSQL's
# initialization variables do not change a role password on a populated volume.
compose up -d --wait db
# Hexadecimal-only generated value; no arbitrary input enters this SQL literal.
# Use the container's local admin socket, never print a credential or pass it in argv.
printf "SELECT format('ALTER ROLE %%I PASSWORD %%L', current_user, '%s') \\gexec\n" "$next_password" |
    compose exec -T db sh -c 'psql -X --no-password -U "$POSTGRES_USER" -d "$POSTGRES_DB" -v ON_ERROR_STOP=1' > /dev/null
mv "$temporary" .env
chmod 600 .env

# Update only the native URL that this setup previously generated. Custom URLs stay.
if [ -f core/.env ]; then
    old_url="postgresql://${db_user}:${db_password}@127.0.0.1:${db_port}/${db_name}"
    legacy_url="postgresql://${db_user}:dev@127.0.0.1:${db_port}/${db_name}"
    native_url=$(read_env core/.env DATABASE_URL)
    if [ "$native_url" = "$old_url" ] || [ "$native_url" = "$legacy_url" ]; then
        write_env core/.env DATABASE_URL "postgresql://${db_user}:${next_password}@127.0.0.1:${db_port}/${db_name}"
    fi
fi
sh "$script_dir/setup-env.sh" "$PWD"
# Refresh the database container environment too, without recreating its volume.
db_password=$next_password
compose up -d --wait --no-deps db
printf '%s\n' 'Database password updated; data retained. Run make up to refresh Core.'
printf '%s\n' 'The previous local configuration is in .env.db-password.previous (ignored by git).'
