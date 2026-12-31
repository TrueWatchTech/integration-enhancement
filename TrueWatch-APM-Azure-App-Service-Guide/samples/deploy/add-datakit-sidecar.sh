#!/usr/bin/env bash
# Add DataKit as a sidecar container to an existing LINUX App Service web app.
# (App Service sidecars are Linux-only.) The app then reports to 127.0.0.1:9529 and
# DataKit forwards to TrueWatch OpenWay over outbound HTTPS. No inbound network path needed.
#
# Usage:
#   DK_DATAWAY='https://<openway-host>?token=<WORKSPACE_TOKEN>' \
#   DK_IMAGE='pubrepo.truewatch.com/truewatch/datakit:<VERSION>' \
#   ./add-datakit-sidecar.sh <resource-group> <app-name> <ddtrace|otel>
#
# deploy.sh calls this for you in the ddtrace-sidecar and otel-sidecar modes.
#
# NOT TESTED on a live App Service. Check the DataKit image path/tag and OpenWay URL for your workspace.
set -euo pipefail

RG="${1:?resource group}"; APP="${2:?app name}"; MODE="${3:?ddtrace|otel}"
: "${DK_DATAWAY:?set DK_DATAWAY to the OpenWay URL with your workspace token}"
: "${DK_IMAGE:?set DK_IMAGE, e.g. pubrepo.truewatch.com/truewatch/datakit:<VERSION>}"

case "$MODE" in
  ddtrace) INPUTS="dk,ddtrace" ;;
  otel)    INPUTS="dk,opentelemetry" ;;
  *) echo "mode must be ddtrace or otel"; exit 1 ;;
esac

SUB="$(az account show --query id -o tsv)"

echo ">> DataKit settings (App Settings are shared by ALL containers in the app)"
# Prefer a Key Vault reference for the token so it is not stored in clear text:
#   ENV_DATAWAY=@Microsoft.KeyVault(SecretUri=https://<vault>.vault.azure.net/secrets/<name>/)
az webapp config appsettings set -g "$RG" -n "$APP" -o none --settings \
  "ENV_DATAWAY=$DK_DATAWAY" \
  "ENV_DEFAULT_ENABLED_INPUTS=$INPUTS" \
  "ENV_HTTP_LISTEN=127.0.0.1:9529" \
  "ENV_GLOBAL_HOST_TAGS=cloud_provider=azure,platform=azure_app_service,app=$APP"

echo ">> Sidecar container 'datakit' (isMain=false, port 9529)"
az rest --method PUT -o none \
  --url "https://management.azure.com/subscriptions/$SUB/resourceGroups/$RG/providers/Microsoft.Web/sites/$APP/sitecontainers/datakit?api-version=2023-12-01" \
  --body "{\"name\":\"datakit\",\"properties\":{\"image\":\"$DK_IMAGE\",\"isMain\":false,\"targetPort\":\"9529\"}}"

echo ">> Restart"
az webapp restart -g "$RG" -n "$APP"
echo "Check: az webapp log tail -g $RG -n $APP   (look for the datakit container starting)"
