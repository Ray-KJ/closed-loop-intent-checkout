# Shared by setup-env.sh and rotate-db-password.sh. Never source a .env as code.
read_env() {
    awk -v key="$2" '
        $0 ~ "^[[:space:]]*(export[[:space:]]+)?" key "=" {
            value = $0
            sub("^[[:space:]]*(export[[:space:]]+)?" key "=", "", value)
            sub(/\r$/, "", value)
            if (value ~ /^".*"$/ || value ~ /^\047.*\047$/) value = substr(value, 2, length(value) - 2)
        }
        END { printf "%s", value }
    ' "$1"
}

random_password() {
    od -An -N32 -tx1 /dev/urandom | tr -d ' \n'
}

write_env() (
    umask 077
    target=$1
    key=$2
    temporary=$(mktemp "${target}.tmp.XXXXXX")
    trap 'rm -f "$temporary"' EXIT HUP INT TERM
    RELAY_ENV_VALUE=$3 awk -v key="$key" '
        $0 ~ "^[[:space:]]*(export[[:space:]]+)?" key "=" {
            if (!written++) print key "=" ENVIRON["RELAY_ENV_VALUE"]
            next
        }
        { print }
        END { if (!written) print key "=" ENVIRON["RELAY_ENV_VALUE"] }
    ' "$target" > "$temporary"
    mv "$temporary" "$target"
)

db_values() {
    db_user=$(read_env .env CORE_DB_USER)
    db_name=$(read_env .env CORE_DB_NAME)
    db_port=$(read_env .env CORE_DB_PORT)
    db_password=$(read_env .env CORE_DB_PASSWORD)
    db_user=${db_user:-postgres}
    db_name=${db_name:-checkout}
    db_port=${db_port:-5434}
}
