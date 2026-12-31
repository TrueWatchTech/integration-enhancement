#!/usr/bin/env bash
# Deploy the demo app to Azure App Service and apply ONE APM mode.
#
# Modes
#   ddtrace-sidecar  Linux. Datadog tracer -> DataKit sidecar (127.0.0.1:9529) -> TrueWatch
#   otel-sidecar     Linux. OpenTelemetry SDK -> DataKit sidecar (127.0.0.1:9529) -> TrueWatch
#   otel-openway     Linux or Windows. OpenTelemetry SDK -> public OpenWay gateway (no DataKit)
#   none             No APM (baseline)
#
# Usage
#   DK_DATAWAY='https://id1-openway.truewatch.com?token=<TOKEN>' \
#   DK_IMAGE='pubrepo.truewatch.com/truewatch/datakit:<VERSION>' \
#     ./deploy.sh linux ddtrace-sidecar        # or otel-sidecar
#
#   TW_TOKEN=<TOKEN> OPENWAY_URL=https://id1-openway.truewatch.com \
#     ./deploy.sh linux otel-openway           # or: windows otel-openway
#
# Prereqs: az CLI logged in, .NET 10 SDK, zip.
# Optional overrides: RG, LOCATION, PLAN, APP, SKU, RUNTIME_LINUX, RUNTIME_WINDOWS
set -euo pipefail

OS="${1:?linux|windows}"; MODE="${2:?ddtrace-sidecar|otel-sidecar|otel-openway|none}"
RG="${RG:-rg-aas-truewatch-demo}"
LOCATION="${LOCATION:-southeastasia}"
PLAN="${PLAN:-asp-aas-truewatch-demo-$OS}"
APP="${APP:-aas-truewatch-demo-$OS-$RANDOM}"   # must be globally unique
SKU="${SKU:-B1}"
# Built-in .NET runtimes change over time. List them with: az webapp list-runtimes --os-type <linux|windows>
RUNTIME_LINUX="${RUNTIME_LINUX:-DOTNETCORE:10.0}"
RUNTIME_WINDOWS="${RUNTIME_WINDOWS:-dotnet:10}"   # unverified name: check the list for Windows
HERE="$(cd "$(dirname "$0")" && pwd)"

case "$MODE" in
  ddtrace-sidecar|otel-sidecar)
    [[ "$OS" == "linux" ]] || { echo "Sidecars are Linux-only"; exit 1; }
    : "${DK_DATAWAY:?set DK_DATAWAY (OpenWay URL with ?token=...)}"
    : "${DK_IMAGE:?set DK_IMAGE (DataKit image with tag)}" ;;
  otel-openway)
    : "${TW_TOKEN:?set TW_TOKEN (workspace token)}"
    OPENWAY_URL="${OPENWAY_URL:-https://id1-openway.truewatch.com}" ;;
  none) ;;
  *) echo "unknown mode $MODE"; exit 1 ;;
esac

echo ">> Resource group / plan / web app ($OS, $SKU)"
az group create -n "$RG" -l "$LOCATION" -o none
if [[ "$OS" == "linux" ]]; then
  az appservice plan create -g "$RG" -n "$PLAN" --sku "$SKU" --is-linux -o none
  az webapp create -g "$RG" -p "$PLAN" -n "$APP" --runtime "$RUNTIME_LINUX" -o none
else
  az appservice plan create -g "$RG" -n "$PLAN" --sku "$SKU" -o none
  az webapp create -g "$RG" -p "$PLAN" -n "$APP" --runtime "$RUNTIME_WINDOWS" -o none
  az webapp config set -g "$RG" -n "$APP" --use-32bit-worker-process false -o none
fi

echo ">> Publish"
rm -rf "$HERE/../publish" "$HERE/../app.zip"
dotnet publish "$HERE/../src/AasTrueWatchDemo" -c Release -o "$HERE/../publish"
( cd "$HERE/../publish" && zip -qr ../app.zip . )

echo ">> App settings for mode=$MODE"
case "$MODE" in
  ddtrace-sidecar) az webapp config appsettings set -g "$RG" -n "$APP" --settings @"$HERE/appsettings.ddtrace-sidecar.json" -o none ;;
  otel-sidecar)    az webapp config appsettings set -g "$RG" -n "$APP" --settings @"$HERE/appsettings.otel-sidecar.json" -o none ;;
  otel-openway)
    TMP="$(mktemp)"
    sed -e "s|<OPENWAY_URL>|${OPENWAY_URL%/}|g" -e "s|<WORKSPACE_TOKEN>|$TW_TOKEN|g" "$HERE/appsettings.otel-openway.json" > "$TMP"
    az webapp config appsettings set -g "$RG" -n "$APP" --settings @"$TMP" -o none
    rm -f "$TMP" ;;
  none) az webapp config appsettings set -g "$RG" -n "$APP" --settings APM_MODE=none -o none ;;
esac

if [[ "$MODE" == *-sidecar ]]; then
  echo ">> DataKit sidecar"
  "$HERE/add-datakit-sidecar.sh" "$RG" "$APP" "${MODE%-sidecar}"
fi

echo ">> Deploy zip"
az webapp deploy -g "$RG" -n "$APP" --src-path "$HERE/../app.zip" --type zip -o none

URL="https://$(az webapp show -g "$RG" -n "$APP" --query defaultHostName -o tsv)"
echo
echo "App:     $URL"
echo "Info:    $URL/api/info"
echo "Traffic: $URL/api/load?n=40"
echo "Logs:    az webapp log tail -g $RG -n $APP"
echo "Cleanup: az group delete -n $RG --yes --no-wait"
