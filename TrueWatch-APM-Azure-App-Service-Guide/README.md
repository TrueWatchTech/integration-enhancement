# Azure App Service .NET APM to TrueWatch: three integration options

Dec 31, 2026 

## About the sample application and the three options

This guide sends APM traces from a .NET app on Azure App Service to TrueWatch in three ways. All three use the same sample app (`src/AasTrueWatchDemo`, ASP.NET Core minimal API, .NET 10). The `APM_MODE` setting (`ddtrace`, `otel`, `none`) selects the instrumentation. Run only one at a time, otherwise every request is traced twice.

| Endpoint | Purpose |
| --- | --- |
| `/api/info` | APM mode, runtime, profiler status, non-secret `DD_*` and `OTEL_*` values |
| `/api/orders/{id}` | Custom spans `order.lookup` and `order.db.query` |
| `/api/checkout` | Multi-span trace with two HTTP client calls to the orders endpoint |
| `/api/slow?ms=1500` | Latency scenario |
| `/api/error` | 500 with exception and error span |
| `/api/load?n=20` | Self-generated traffic |

Packages are `Datadog.Trace.Bundle` 3.61.1 (ships the tracer binaries into `publish/datadog/`, inert without the `CORECLR_*` settings) and `OpenTelemetry.*` 1.16.0. Custom spans use a plain `ActivitySource`, so the same code works in both modes (`DD_TRACE_OTEL_ENABLED=true` bridges it for ddtrace). The project targets net10.0 because the Linux built-in runtime list offers .NET 10 LTS and 11.

Run it locally with the .NET 10 SDK (on Apple Silicon: `brew install --cask dotnet-sdk`):

```bash
cd src/AasTrueWatchDemo
APM_MODE=none ASPNETCORE_URLS=http://localhost:5050 dotnet run
```

Datadog’s App Service APM uses a site extension on Windows, and on Linux a `serverless-init` sidecar plus the tracer library. .NET auto-instrumentation uses the CLR Profiling API, which allows one profiler per process, so run one APM solution per app. TrueWatch’s equivalent is a DataKit sidecar (options 1 and 2), or no agent at all with OpenTelemetry sending straight to the public gateway (option 3).

|  | 1. ddtrace + DataKit sidecar | 2. OTel + DataKit sidecar | 3. OTel to public DataWay |
| --- | --- | --- | --- |
| App Service OS | Linux | Linux | Linux or Windows |
| Instrumentation | Datadog tracer | OpenTelemetry SDK | OpenTelemetry SDK |
| App sends to | `127.0.0.1:9529` | `127.0.0.1:9529/otel` | Public OpenWay over HTTPS |
| Spans emitted on App Service | Custom spans only | Automatic and custom | Automatic and custom |
| DataKit processing | Yes | Yes | No |
| Verified on a real App Service | Yes | No | No |
| Choose it when | The customer already uses the Datadog tracer and accepts custom spans only | The customer standardises on OpenTelemetry and wants DataKit processing | You want the simplest setup, or the app is on Windows |

## 1. DDTrace with DataKit Sidecar

### Overview

The Datadog tracer (ddtrace) in a .NET app on Azure App Service (Linux) sends traces to a DataKit sidecar container in the same app, and DataKit forwards them to TrueWatch over outbound HTTPS. This setup is confirmed on a real Linux App Service (.NET 10, DataKit 2.22.0, Indonesia workspace).

```text
App Service (Linux), one instance
+---------------------------+  127.0.0.1:9529  +-----------------------+   HTTPS
| main: .NET app + ddtrace  | ---------------> | sidecar: DataKit      | ---------> TrueWatch OpenWay
| profiler via CORECLR_*    |  /v0.4/traces    | input: ddtrace        |
+---------------------------+                  +-----------------------+
```

The app and the sidecar share localhost, and every App Setting reaches both containers as an environment variable. No inbound network path is needed.

**Limitation.** On App Service the Datadog tracer disables itself when it detects `WEBSITE_SITE_NAME`, unless Datadog's own App Service extension is present. `DD_AAS_ENABLE_CUSTOM_TRACING=true` lets spans through, but only custom spans (`ActivitySource` and manual spans) are emitted. Automatic request spans (ASP.NET Core, HttpClient) were not seen. If the customer needs full automatic tracing, use option 2 instead.

### Prerequisites and variables

- Azure CLI signed in (`az login`) with rights to create a resource group, App Service plan and web app.
- .NET 10 SDK and `zip` on the machine that runs the commands.
- The sample app source (`src/AasTrueWatchDemo`), run from the package root.
- A TrueWatch workspace token and the OpenWay address from the workspace's Gateway Access or DataKit install page.
- A DataKit image tag. `pubrepo.truewatch.com/truewatch/datakit:2.22.0` was used.
- Plan quota for the SKU. A new subscription can have a limit of 0 for B1. If creation fails on quota, pick another region or SKU (S1, P0v3, P1v3).

The built-in runtime names change over time. Check them with `az webapp list-runtimes --os-type linux`.

```bash
export RG=rg-aas-truewatch-demo
export LOCATION=southeastasia
export PLAN=asp-aas-truewatch-demo-linux
export APP=aas-truewatch-demo-linux-$RANDOM   # must be globally unique
export SKU=B1
export RUNTIME='DOTNETCORE:10.0'
export TW_TOKEN='<WORKSPACE_TOKEN>'
export DK_DATAWAY="https://id1-openway.truewatch.com?token=$TW_TOKEN"
export DK_IMAGE='pubrepo.truewatch.com/truewatch/datakit:2.22.0'
```

### Steps

Run these in one shell session so the variables above stay set.

#### 1.1 Create the resource group, plan and web app

```bash
az group create -n $RG -l $LOCATION -o none
az appservice plan create -g $RG -n $PLAN --sku $SKU --is-linux -o none
az webapp create -g $RG -p $PLAN -n $APP --runtime "$RUNTIME" -o none
```

#### 1.2 Publish and zip the app

The publish output includes the Datadog tracer binaries in `publish/datadog/`. They stay inactive until the `CORECLR_*` settings in step 1.3 are set.

```bash
rm -rf publish app.zip
dotnet publish src/AasTrueWatchDemo -c Release -o publish
(cd publish && zip -qr ../app.zip .)
```

#### 1.3 Set the tracer app settings

`DD_AAS_ENABLE_CUSTOM_TRACING=true` is required on App Service. Without it the tracer stays disabled and APM stays empty.

```bash
cat > appsettings.ddtrace.json <<'EOF'
[
  { "name": "APM_MODE", "value": "ddtrace" },
  { "name": "CORECLR_ENABLE_PROFILING", "value": "1" },
  { "name": "CORECLR_PROFILER", "value": "{846F5F1C-F9AE-4B07-969E-05C26BC060D8}" },
  { "name": "CORECLR_PROFILER_PATH", "value": "/home/site/wwwroot/datadog/linux-x64/Datadog.Trace.ClrProfiler.Native.so" },
  { "name": "DD_DOTNET_TRACER_HOME", "value": "/home/site/wwwroot/datadog" },
  { "name": "DD_TRACE_AGENT_URL", "value": "http://127.0.0.1:9529" },
  { "name": "DD_SERVICE", "value": "aas-truewatch-demo" },
  { "name": "DD_ENV", "value": "poc" },
  { "name": "DD_VERSION", "value": "1.0.0" },
  { "name": "DD_AAS_ENABLE_CUSTOM_TRACING", "value": "true" },
  { "name": "DD_TRACE_OTEL_ENABLED", "value": "true" },
  { "name": "DD_LOGS_INJECTION", "value": "true" },
  { "name": "DD_TRACE_LOG_DIRECTORY", "value": "/home/LogFiles/datadog" },
  { "name": "DD_INSTRUMENTATION_TELEMETRY_ENABLED", "value": "false" }
]
EOF

az webapp config appsettings set -g $RG -n $APP --settings @appsettings.ddtrace.json -o none
```

#### 1.4 Set the DataKit app settings

App Settings are shared by every container in the app, so the main app can also read `ENV_DATAWAY`. Beyond a POC, store the token in Key Vault and set `ENV_DATAWAY` to `@Microsoft.KeyVault(SecretUri=https://<vault>.vault.azure.net/secrets/<name>/)`.

```bash
az webapp config appsettings set -g $RG -n $APP -o none --settings \
  "ENV_DATAWAY=$DK_DATAWAY" \
  "ENV_DEFAULT_ENABLED_INPUTS=dk,ddtrace" \
  "ENV_HTTP_LISTEN=127.0.0.1:9529" \
  "ENV_GLOBAL_HOST_TAGS=cloud_provider=azure,platform=azure_app_service,app=$APP"
```

#### 1.5 Add the DataKit sidecar container

```bash
SUB=$(az account show --query id -o tsv)

az rest --method PUT -o none \
  --url "https://management.azure.com/subscriptions/$SUB/resourceGroups/$RG/providers/Microsoft.Web/sites/$APP/sitecontainers/datakit?api-version=2023-12-01" \
  --body '{"name":"datakit","properties":{"image":"'"$DK_IMAGE"'","isMain":false,"targetPort":"9529"}}'
```

#### 1.6 Deploy the app and restart

```bash
az webapp deploy -g $RG -n $APP --src-path app.zip --type zip -o none
az webapp restart -g $RG -n $APP
```

### Verify, troubleshoot and clean up

```bash
export URL="https://$(az webapp show -g $RG -n $APP --query defaultHostName -o tsv)"

# apmMode should be ddtrace and profilerAttached should be true
curl -s $URL/api/info

# Generate traffic
curl -s "$URL/api/orders/5"
curl -s "$URL/api/checkout"
curl -s "$URL/api/load?n=40"

# The sidecar should be listed with isMain false
az rest --method GET -o table \
  --url "https://management.azure.com/subscriptions/$SUB/resourceGroups/$RG/providers/Microsoft.Web/sites/$APP/sitecontainers?api-version=2023-12-01" \
  --query "value[].{name:name,image:properties.image,isMain:properties.isMain,port:properties.targetPort}"

# Container logs, look for the datakit container starting
az webapp log tail -g $RG -n $APP
```

To check DataKit from inside the app, open an SSH session and ping it. It should answer with the DataKit version.

```bash
az webapp ssh -g $RG -n $APP
curl -s http://127.0.0.1:9529/v1/ping
```

In TrueWatch, open APM, Traces, and filter `service = aas-truewatch-demo`. Allow one to two minutes. Expect the custom spans `order.lookup`, `order.db.query` and `checkout.process`.

| Symptom | Check |
| --- | --- |
| APM empty, tracer log shows `"enabled":false`, agent reachable | `DD_AAS_ENABLE_CUSTOM_TRACING=true` is set, then restart the app |
| Only custom spans, no HTTP request spans | Known limitation on App Service. Use option 2 |
| `profilerAttached` is `false` in `/api/info` | The `CORECLR_*` names and the path under `/home/site/wwwroot/datadog/linux-x64/` |
| Sidecar missing or not running | The `sitecontainers` list above, the log stream, and that the plan can pull the DataKit image |
| `az webapp deploy` fails with `CERTIFICATE_VERIFY_FAILED` | A proxy with a self-signed certificate. Export its CA to a PEM file and run `export REQUESTS_CA_BUNDLE=/path/to/ca.pem`, then rerun only the deploy |
| Plan creation fails on quota | Another region or SKU (S1, P0v3, P1v3), or a quota request |
| Tracer logs | `/home/LogFiles/datadog`. Set `DD_TRACE_DEBUG=true` temporarily |

Roll back and clean up:

```bash
# Turn the tracer off but keep the app
az webapp config appsettings set -g $RG -n $APP --settings CORECLR_ENABLE_PROFILING=0 -o none

# Remove the sidecar
az rest --method DELETE \
  --url "https://management.azure.com/subscriptions/$SUB/resourceGroups/$RG/providers/Microsoft.Web/sites/$APP/sitecontainers/datakit?api-version=2023-12-01"

# Delete everything
az group delete -n $RG --yes --no-wait
```

## 2. OpenTelemetry with DataKit Sidecar

### Overview

The OpenTelemetry SDK in a .NET app on Azure App Service (Linux) sends OTLP traces and metrics to a DataKit sidecar container in the same app, and DataKit forwards them to TrueWatch over outbound HTTPS. The SDK does not depend on Datadog's App Service detection, so automatic ASP.NET Core and HttpClient spans work in addition to custom spans.

```text
App Service (Linux), one instance
+---------------------------+  127.0.0.1:9529       +-----------------------+   HTTPS
| main: .NET app + OTel SDK | --------------------> | sidecar: DataKit      | ---------> TrueWatch OpenWay
| OTLP http/protobuf        |  /otel/v1/traces      | input: opentelemetry  |
+---------------------------+  /otel/v1/metrics     +-----------------------+
```

The app and the sidecar share localhost, and every App Setting reaches both containers as an environment variable. No inbound network path is needed.

**Test status.** The sample app's OTel mode was run locally against a stand-in receiver and posted traces and metrics to `/otel/v1/traces` and `/otel/v1/metrics`. The DataKit sidecar itself was confirmed on a real App Service in option 1. This exact OTel plus sidecar combination has not yet been run on a real App Service, so validate it in a staging slot first.

### Prerequisites and variables

The prerequisites and variables are the same as option 1: Azure CLI signed in, .NET 10 SDK and `zip`, the sample app source, a TrueWatch workspace token with the OpenWay address, a DataKit image tag, and plan quota for the SKU. If the shell session from option 1 is gone, set the variables again:

```bash
export RG=rg-aas-truewatch-demo
export LOCATION=southeastasia
export PLAN=asp-aas-truewatch-demo-linux
export APP=aas-truewatch-demo-linux-$RANDOM   # must be globally unique
export SKU=B1
export RUNTIME='DOTNETCORE:10.0'
export TW_TOKEN='<WORKSPACE_TOKEN>'
export DK_DATAWAY="https://id1-openway.truewatch.com?token=$TW_TOKEN"
export DK_IMAGE='pubrepo.truewatch.com/truewatch/datakit:2.22.0'
```

### Steps

Run these in one shell session so the variables above stay set.

#### 2.1 Create the resource group, plan and web app

```bash
az group create -n $RG -l $LOCATION -o none
az appservice plan create -g $RG -n $PLAN --sku $SKU --is-linux -o none
az webapp create -g $RG -p $PLAN -n $APP --runtime "$RUNTIME" -o none
```

#### 2.2 Publish and zip the app

The publish output also contains the Datadog tracer binaries. They stay inactive because `CORECLR_ENABLE_PROFILING` is `0` in step 2.3.

```bash
rm -rf publish app.zip
dotnet publish src/AasTrueWatchDemo -c Release -o publish
(cd publish && zip -qr ../app.zip .)
```

#### 2.3 Set the OpenTelemetry app settings

The SDK appends `/v1/traces` to a base endpoint, but DataKit serves `/otel/v1/traces`. The base endpoint `http://127.0.0.1:9529/otel` handles this, and so does the sample's code. A 404 from DataKit usually means the `/otel` part is missing.

```bash
cat > appsettings.otel.json <<'EOF'
[
  { "name": "APM_MODE", "value": "otel" },
  { "name": "OTEL_SERVICE_NAME", "value": "aas-truewatch-demo" },
  { "name": "DEPLOYMENT_ENV", "value": "poc" },
  { "name": "SERVICE_VERSION", "value": "1.0.0" },
  { "name": "OTEL_EXPORTER_OTLP_PROTOCOL", "value": "http/protobuf" },
  { "name": "OTEL_EXPORTER_OTLP_ENDPOINT", "value": "http://127.0.0.1:9529/otel" },
  { "name": "CORECLR_ENABLE_PROFILING", "value": "0" }
]
EOF

az webapp config appsettings set -g $RG -n $APP --settings @appsettings.otel.json -o none
```

#### 2.4 Set the DataKit app settings

App Settings are shared by every container in the app, so the main app can also read `ENV_DATAWAY`. Beyond a POC, store the token in Key Vault and set `ENV_DATAWAY` to `@Microsoft.KeyVault(SecretUri=https://<vault>.vault.azure.net/secrets/<name>/)`.

```bash
az webapp config appsettings set -g $RG -n $APP -o none --settings \
  "ENV_DATAWAY=$DK_DATAWAY" \
  "ENV_DEFAULT_ENABLED_INPUTS=dk,opentelemetry" \
  "ENV_HTTP_LISTEN=127.0.0.1:9529" \
  "ENV_GLOBAL_HOST_TAGS=cloud_provider=azure,platform=azure_app_service,app=$APP"
```

#### 2.5 Add the DataKit sidecar container

```bash
SUB=$(az account show --query id -o tsv)

az rest --method PUT -o none \
  --url "https://management.azure.com/subscriptions/$SUB/resourceGroups/$RG/providers/Microsoft.Web/sites/$APP/sitecontainers/datakit?api-version=2023-12-01" \
  --body '{"name":"datakit","properties":{"image":"'"$DK_IMAGE"'","isMain":false,"targetPort":"9529"}}'
```

#### 2.6 Deploy the app and restart

```bash
az webapp deploy -g $RG -n $APP --src-path app.zip --type zip -o none
az webapp restart -g $RG -n $APP
```

### Verify, troubleshoot and clean up

```bash
export URL="https://$(az webapp show -g $RG -n $APP --query defaultHostName -o tsv)"

# apmMode should be otel
curl -s $URL/api/info

# Generate traffic
curl -s "$URL/api/orders/5"
curl -s "$URL/api/checkout"
curl -s "$URL/api/load?n=40"

# The sidecar should be listed with isMain false
az rest --method GET -o table \
  --url "https://management.azure.com/subscriptions/$SUB/resourceGroups/$RG/providers/Microsoft.Web/sites/$APP/sitecontainers?api-version=2023-12-01" \
  --query "value[].{name:name,image:properties.image,isMain:properties.isMain,port:properties.targetPort}"

# Container logs, look for the datakit container starting
az webapp log tail -g $RG -n $APP
```

To check DataKit from inside the app, open an SSH session and ping it. It should answer with the DataKit version.

```bash
az webapp ssh -g $RG -n $APP
curl -s http://127.0.0.1:9529/v1/ping
```

In TrueWatch, open APM, Traces, and filter `service = aas-truewatch-demo`. Allow one to two minutes.

| Request | Expected in the trace |
| --- | --- |
| `/api/orders/5` | Server span, `order.lookup`, `order.db.query` |
| `/api/checkout` | `checkout.process`, two HTTP client spans, two nested server spans |
| `/api/error` | Error status, exception details |
| `/api/slow?ms=1500` | Long-duration span |

| Symptom | Check |
| --- | --- |
| No traces | The sidecar is listed and running, the image was pulled, `ENV_DATAWAY` is correct, `ENV_DEFAULT_ENABLED_INPUTS` contains `opentelemetry`, and the app points at `127.0.0.1:9529` |
| DataKit answers 404 | The endpoint must be `http://127.0.0.1:9529/otel` so the path becomes `/otel/v1/traces`, not `/v1/traces` |
| Duplicate traces | Only one APM mode may be active. Keep `CORECLR_ENABLE_PROFILING=0` |
| `az webapp deploy` fails with `CERTIFICATE_VERIFY_FAILED` | A proxy with a self-signed certificate. Export its CA to a PEM file and run `export REQUESTS_CA_BUNDLE=/path/to/ca.pem`, then rerun only the deploy |
| Plan creation fails on quota | Another region or SKU (S1, P0v3, P1v3), or a quota request |

Roll back and clean up:

```bash
# Stop sending telemetry but keep the app
az webapp config appsettings set -g $RG -n $APP --settings APM_MODE=none -o none

# Remove the sidecar
az rest --method DELETE \
  --url "https://management.azure.com/subscriptions/$SUB/resourceGroups/$RG/providers/Microsoft.Web/sites/$APP/sitecontainers/datakit?api-version=2023-12-01"

# Delete everything
az group delete -n $RG --yes --no-wait
```

## 3. OpenTelemetry to Public DataWay Endpoint

### Overview

The OpenTelemetry SDK in a .NET app on Azure App Service sends OTLP traces and metrics straight to the TrueWatch public OpenWay gateway over HTTPS. There is no DataKit and no sidecar, so this works on both Linux and Windows App Service, and the app only needs outbound HTTPS.

```text
App Service (Linux or Windows)
+---------------------------+   HTTPS, headers X-Token + To-Headless
| .NET app + OTel SDK       | ----------------------------------------> TrueWatch OpenWay
| OTLP http/protobuf        |   /otel/v1/traces, /otel/v1/metrics        (public gateway)
+---------------------------+
```

The settings come from the console’s **Gateway Access** page (“Ingest OpenTelemetry Through a Public DataWay Gateway”). The address below is for an Indonesia (`id1`) workspace. Copy your own address and token from that page.

**Limitation.** DataKit-side processing, such as local pipelines, does not apply on this path.

**Test status.** The sample app’s OTel mode was run locally against a stand-in receiver and sent traces and metrics with the `X-Token` and `To-Headless` headers. It has not yet been run against the real gateway from an App Service, and the Windows runtime name is unverified, so validate in a staging slot first.

### Prerequisites and variables

- Azure CLI signed in (`az login`) with rights to create a resource group, App Service plan and web app.
- .NET 10 SDK and `zip` on the machine that runs the commands.
- The sample app source (`src/AasTrueWatchDemo`), run from the package root.
- A TrueWatch workspace token and the public OpenWay address from the Gateway Access page.
- Outbound HTTPS from the App Service to the OpenWay host. Plans without VNet integration or a firewall already allow it.
- Plan quota for the SKU. A new subscription can have a limit of 0 for B1. If creation fails on quota, pick another region or SKU (S1, P0v3, P1v3).

The built-in runtime names change over time. Check them with `az webapp list-runtimes --os-type linux` or `--os-type windows`. The Windows name used below (`dotnet:10`) is unverified.

```bash
export RG=rg-aas-truewatch-demo
export LOCATION=southeastasia
export SKU=B1
export TW_TOKEN='<WORKSPACE_TOKEN>'
export OPENWAY_URL='https://id1-openway.truewatch.com'

# Linux
export PLAN=asp-aas-truewatch-demo-linux
export APP=aas-truewatch-demo-linux-$RANDOM   # must be globally unique
export RUNTIME='DOTNETCORE:10.0'

# Windows (use these three instead of the Linux ones)
# export PLAN=asp-aas-truewatch-demo-windows
# export APP=aas-truewatch-demo-windows-$RANDOM
# export RUNTIME='dotnet:10'
```

### Steps

Run these in one shell session so the variables above stay set. Only step 3.1 differs between Linux and Windows.

#### 3.1 Create the resource group, plan and web app

Linux:

```bash
az group create -n $RG -l $LOCATION -o none
az appservice plan create -g $RG -n $PLAN --sku $SKU --is-linux -o none
az webapp create -g $RG -p $PLAN -n $APP --runtime "$RUNTIME" -o none
```

Windows:

```bash
az group create -n $RG -l $LOCATION -o none
az appservice plan create -g $RG -n $PLAN --sku $SKU -o none
az webapp create -g $RG -p $PLAN -n $APP --runtime "$RUNTIME" -o none
az webapp config set -g $RG -n $APP --use-32bit-worker-process false -o none
```

#### 3.2 Publish and zip the app

```bash
rm -rf publish app.zip
dotnet publish src/AasTrueWatchDemo -c Release -o publish
(cd publish && zip -qr ../app.zip .)
```

#### 3.3 Set the OpenTelemetry app settings

The values are the ones from the Gateway Access page. `OTEL_EXPORTER_OTLP_HEADERS` carries the workspace token, so beyond a POC store the whole header string as a Key Vault secret and reference it with `@Microsoft.KeyVault(SecretUri=...)`. The sample exports traces and metrics, so the logs endpoint is not set.

```bash
cat > appsettings.otel-openway.json <<EOF
[
  { "name": "APM_MODE", "value": "otel" },
  { "name": "OTEL_SERVICE_NAME", "value": "aas-truewatch-demo" },
  { "name": "DEPLOYMENT_ENV", "value": "poc" },
  { "name": "SERVICE_VERSION", "value": "1.0.0" },
  { "name": "OTEL_EXPORTER_OTLP_PROTOCOL", "value": "http/protobuf" },
  { "name": "OTEL_EXPORTER_OTLP_HEADERS", "value": "X-Token=$TW_TOKEN,To-Headless=true" },
  { "name": "OTEL_EXPORTER_OTLP_TRACES_ENDPOINT", "value": "$OPENWAY_URL/otel/v1/traces" },
  { "name": "OTEL_EXPORTER_OTLP_METRICS_ENDPOINT", "value": "$OPENWAY_URL/otel/v1/metrics" },
  { "name": "CORECLR_ENABLE_PROFILING", "value": "0" }
]
EOF

az webapp config appsettings set -g $RG -n $APP --settings @appsettings.otel-openway.json -o none
```

The heredoc is unquoted on purpose, so the shell fills in `$TW_TOKEN` and `$OPENWAY_URL`. Delete `appsettings.otel-openway.json` afterwards, because it contains the token.

```bash
rm -f appsettings.otel-openway.json
```

#### 3.4 Deploy the app and restart

```bash
az webapp deploy -g $RG -n $APP --src-path app.zip --type zip -o none
az webapp restart -g $RG -n $APP
```

### Verify, troubleshoot and clean up

```bash
export URL="https://$(az webapp show -g $RG -n $APP --query defaultHostName -o tsv)"

# apmMode should be otel and the OTLP endpoints should show the OpenWay address
curl -s $URL/api/info

# Generate traffic
curl -s "$URL/api/orders/5"
curl -s "$URL/api/checkout"
curl -s "$URL/api/load?n=40"

# Application logs
az webapp log tail -g $RG -n $APP
```

In TrueWatch, open APM, Traces, and filter `service = aas-truewatch-demo`. Allow one to two minutes.

| Request | Expected in the trace |
| --- | --- |
| `/api/orders/5` | Server span, `order.lookup`, `order.db.query` |
| `/api/checkout` | `checkout.process`, two HTTP client spans, two nested server spans |
| `/api/error` | Error status, exception details |
| `/api/slow?ms=1500` | Long-duration span |

| Symptom | Check |
| --- | --- |
| No traces | The token and gateway address, both headers (`X-Token` and `To-Headless`) in `OTEL_EXPORTER_OTLP_HEADERS`, and outbound HTTPS from the app |
| 404 or 400 from the gateway | The path must end in `/otel/v1/traces` or `/otel/v1/metrics` |
| Duplicate traces | Only one APM mode may be active. Keep `CORECLR_ENABLE_PROFILING=0` |
| `az webapp deploy` fails with `CERTIFICATE_VERIFY_FAILED` | A proxy with a self-signed certificate. Export its CA to a PEM file and run `export REQUESTS_CA_BUNDLE=/path/to/ca.pem`, then rerun only the deploy |
| Plan creation fails on quota | Another region or SKU (S1, P0v3, P1v3), or a quota request |
| Windows runtime not found | List the names with `az webapp list-runtimes --os-type windows` and set `RUNTIME` to one of them |

Roll back and clean up:

```bash
# Stop sending telemetry but keep the app
az webapp config appsettings set -g $RG -n $APP --settings APM_MODE=none -o none

# Delete everything
az group delete -n $RG --yes --no-wait
```

## Sources

- [Microsoft: Sidecar containers in App Service](https://learn.microsoft.com/azure/app-service/overview-sidecar)
- [TrueWatch: DataKit in Docker](https://docs.truewatch.com/datakit/datakit-docker-deploy/)
- [TrueWatch: OpenTelemetry](https://docs.truewatch.com/opentelemetry/)
