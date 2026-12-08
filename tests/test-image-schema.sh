#!/usr/bin/env bash
# Exercise the SQL and startup verifier packaged in one immutable image.
set -euo pipefail
image=${1:?usage: test-image-schema.sh IMAGE}
db=$(docker run -d --network none --tmpfs /var/lib/mysql \
    -e MARIADB_ALLOW_EMPTY_ROOT_PASSWORD=1 -e MARIADB_DATABASE=contract mariadb:11.4)
trap 'docker rm -fv "$db" >/dev/null' EXIT
for ((i=0; i<60; i++)); do
    if docker exec "$db" healthcheck.sh --connect --innodb_initialized >/dev/null 2>&1; then break; fi
    sleep 1
done
docker run --rm --network none --entrypoint sh "$image" -ec '
    cd /opt/seafile/seafile-server-*/sql/mysql
    cat cloudfile-v2.sql cloudfile-v2-audit.sql cloudfile-v2-edit.sql cloudfile-v2-protection.sql
' | docker exec -i "$db" mariadb contract
docker run --rm --network "container:$db" --entrypoint python3 -w /scripts \
    -e SEAFILE_MYSQL_DB_HOST=127.0.0.1 -e SEAFILE_MYSQL_DB_USER=root \
    -e SEAFILE_MYSQL_DB_PASSWORD= -e SEAFILE_MYSQL_DB_SEAFILE_DB_NAME=contract \
    "$image" -c 'import cloudfile_schema; cloudfile_schema.verify_development_schema()'
