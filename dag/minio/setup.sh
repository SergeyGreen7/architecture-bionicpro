#!/bin/sh
set -eu

mc alias set storage http://minio:9000 "$MINIO_ROOT_USER" "$MINIO_ROOT_PASSWORD"
mc mb --ignore-existing storage/bionicpro
mc anonymous set none storage/bionicpro
mc ilm rule import storage/bionicpro < /init/lifecycle.json

for user in reports-api mart-publisher; do
    case "$user" in
        reports-api) secret="$REPORTS_S3_SECRET" ;;
        mart-publisher) secret="$AIRFLOW_S3_SECRET" ;;
    esac
    mc admin user add storage "$user" "$secret"
    mc admin policy create storage "$user" "/init/$user.json"
    mc admin policy attach storage "$user" --user "$user"
done
