# Integrating Node.js Applications with Distributed Tracing and Profiling via dd-trace on Kubernetes

This guide describes how to use dd-trace to collect both trace data and Profiling data from Node.js applications in a Kubernetes cluster, report the data to TrueWatch through the DataKit instance on each node, and verify the result in TrueWatch.

After completing the configuration in this guide, the following capabilities are available:

- **Distributed tracing**: Spans for HTTP entry points, outbound calls, and database access are generated automatically, and cross-service calls are linked into complete traces.
- **Profiling**: Wall Time and CPU Time profiling data is collected continuously.
- **Trace-linked Profiling (Code Hotspots)**: In span details, view the CPU time and the method call tree for the duration of the span, and jump to the Span Duration view in Profiling.
- **Per-service Profiling**: The service name of Profiling data is taken from `DD_SERVICE`. Multiple services can report to the same DataKit port (9529), and TrueWatch still displays them separately by service.

## 1. Before You Begin: Confirm Environment Information

Before starting the configuration, collect the following environment information and compare it with the verified environment in Section 2. If any item differs from the verified environment or falls outside the scenarios covered in this guide, contact TrueWatch technical support to confirm applicability first. Provide this information as well whenever technical support is needed later.

| Information to confirm | Purpose |
|---|---|
| DataKit version and deployment method (Helm or the official `datakit.yaml`); for a Helm deployment, also the release name, namespace, and Chart version | Determine how to enable the collectors (Section 5) |
| Whether access from application Pods to port 9529 on the node IP is restricted by a NetworkPolicy, a security group, or a host firewall | Confirm that dd-trace can send data to the DataKit on the same node |
| The list of services to integrate, and the service name, environment name, and version planned for each service | Plan `DD_SERVICE`, `DD_ENV`, and `DD_VERSION` (Section 7) |
| The Node.js version of each service | The dd-trace version must be compatible with the Node.js version |
| The web framework and version (such as Express or Next.js), and the module format (whether the `type` field in `package.json` is `commonjs` or `module`) | Confirm that the dd-trace preload method is applicable |
| The container start command (such as `node server.js`, `next start`, `npm start`, or a start through a process manager such as PM2) | Confirm that `NODE_OPTIONS` takes effect in the Node.js process that actually runs |
| The base image of the application (such as `node:22-slim` or `node:22-alpine`) | Confirm the compatibility of dd-trace and its Profiling component with the image |
| The existing value of `NODE_OPTIONS` in the image or Deployment | Merge the startup options to avoid overriding each other |
| How the application is deployed (Helm Chart or Deployment manifest); for a Helm deployment, whether the Chart supports custom environment variables and Pod annotations | Confirm where to make the changes in Section 7 and Section 8 |
| Whether the service is currently injected automatically by the OpenTelemetry Operator, and if so, whether the injection annotation is set on the Pod template of the Deployment or on the namespace | Determine whether Section 8 is required and which handling applies |

When using the DataKit Operator method in Appendix A, also confirm the environment information listed in A.1. When using the method in Appendix B, also confirm the environment information listed in B.2.

Some of the information can be collected with the following commands. Before running them, change the namespace and the Deployment name in the first two lines to the actual values. The output of `helm list -A` shows the release names, namespaces, and Chart versions of DataKit and the application:

```bash
APP_NS="your-namespace"
APP_DEPLOY="your-deployment"

helm list -A
kubectl get daemonset -A -o wide | grep -i datakit
kubectl -n "$APP_NS" exec deploy/"$APP_DEPLOY" -- node -v
kubectl -n "$APP_NS" exec deploy/"$APP_DEPLOY" -- \
  sh -c 'echo "NODE_OPTIONS=$NODE_OPTIONS"; cat /etc/os-release'
kubectl -n "$APP_NS" get deploy "$APP_DEPLOY" \
  -o jsonpath='{.spec.template.metadata.annotations}{"\n"}'
kubectl get namespace "$APP_NS" -o jsonpath='{.metadata.annotations}{"\n"}'
```

## 2. Verified Environment and Scope

The steps and conclusions in this guide are based on the following versions, verified on 2026-12-11. Configuration options and behavior may change after the components are updated. When using other versions, refer to the official documentation of the corresponding version.

| Component | Verified version |
|---|---|
| Node.js | 22.24.0 |
| dd-trace (npm package) | 6.27.0 |
| Web framework | Express 5.3.0; Next.js 16.5.1 (started with `next start`) |
| DataKit | 2.20.0 |

Scope:

- The npm package of dd-trace 6.27.0 declares a runtime requirement of Node.js 22 or later.
- This guide addresses the scenario in which dd-trace is solely responsible for the traces and Profiling of a service. Loading both dd-trace and OpenTelemetry in the same process, or mixing the two on the same call chain, is out of scope.
- The Profiling types visible in TrueWatch are **Wall Time** and **CPU Time**.

## 3. Data Path

The data travels from the application to TrueWatch along the following path:

1. The application process preloads dd-trace at startup through `NODE_OPTIONS`.
2. dd-trace sends trace data and Profiling data to port 9529 of the DataKit on **the same node**. The application obtains the node IP (`status.hostIP`) through the Kubernetes Downward API.
3. The `ddtrace` collector of DataKit receives the trace data, and the `profile` collector receives the Profiling data (receiving path `/profiling/v1/input`).
4. DataKit reports the data to the TrueWatch workspace.

## 4. Prerequisites

- DataKit is deployed in the cluster as a DaemonSet by an official method. For deployment instructions, see [Deploy DataKit with Helm](https://docs.truewatch.com/datakit/datakit-helm/) or [Deploy DataKit as a Kubernetes DaemonSet](https://docs.truewatch.com/datakit/datakit-daemonset-deploy/).
- The deployment configuration of DataKit (Helm values or `datakit.yaml`) and the deployment configuration of the application (Helm Chart or Deployment manifest) can be modified.
- The application image can be rebuilt. The method in the main text requires dd-trace to be installed in the application image. If rebuilding the image is not possible, use the method in [Appendix B](#appendix-b-integration-without-rebuilding-the-application-image) to install dd-trace when the Pod starts. If the cluster meets the requirements, the automatic injection method with the DataKit Operator in [Appendix A](#appendix-a-automatic-injection-of-dd-trace-with-datakit-operator) can also be evaluated.

## 5. Enable the ddtrace and profile Collectors in DataKit

The collectors enabled by default in DataKit do not include `ddtrace` and `profile`. Append both to the list of default enabled collectors. After they are appended, the two collectors are enabled with their default configuration, and the default receiving path of the `profile` collector is `/profiling/v1/input`.

Once set, the list of default enabled collectors **replaces the original list as a whole**. Keep all of the original values and append only `ddtrace,profile` at the end. Follow 5.1 or 5.2 according to how DataKit is deployed.

### 5.1 DataKit Deployed with Helm

Step 1: Export the custom configuration of the current release and confirm the current Chart version. In the following commands, the release name and namespace use the official example `datakit`. Change the first two lines according to the actual output of `helm list -A`:

```bash
DK_RELEASE="datakit"
DK_NS="datakit"

helm -n "$DK_NS" list --filter "^${DK_RELEASE}$"
helm -n "$DK_NS" get values "$DK_RELEASE" -o yaml > datakit-values.yaml
cat datakit-values.yaml
```

The `CHART` column in the `helm list` output has the form `datakit-<Chart version>`, and the `APP VERSION` column shows the DataKit version. The following commands read the current Chart version automatically, so it does not need to be entered manually.

Step 2: Edit `datakit-values.yaml` and set `datakit.default_enabled_inputs`. If the file already contains this item, append `,ddtrace,profile` to the end of the existing value. If it does not, start from the default list of the Chart and append the two collectors. The following is an example:

```yaml
datakit:
  default_enabled_inputs: statsd,dk,cpu,disk,diskio,mem,swap,system,hostobject,net,host_processes,container,kubernetesprometheus,ddtrace,profile
```

The default list of the Chart can be viewed with the following commands. The commands first read the Chart version from the current release. Change the first two lines as in Step 1:

```bash
DK_RELEASE="datakit"
DK_NS="datakit"
CHART_VERSION=$(helm -n "$DK_NS" list --filter "^${DK_RELEASE}$" -o yaml \
  | awk '/chart:/{sub(/^.*-/, "", $2); print $2}')
echo "CHART_VERSION=$CHART_VERSION"

helm show values datakit \
  --repo https://pubrepo.truewatch.com/chartrepo/datakit \
  --version "$CHART_VERSION" | grep -n default_enabled_inputs
```

Step 3: Upgrade the release with the current Chart version to apply the configuration. Keeping the current Chart version avoids upgrading DataKit as a side effect. Before running the commands, confirm that the Chart version printed by `echo` matches the one shown by `helm list` in Step 1:

```bash
DK_RELEASE="datakit"
DK_NS="datakit"
CHART_VERSION=$(helm -n "$DK_NS" list --filter "^${DK_RELEASE}$" -o yaml \
  | awk '/chart:/{sub(/^.*-/, "", $2); print $2}')
echo "CHART_VERSION=$CHART_VERSION"

helm upgrade "$DK_RELEASE" datakit \
  --repo https://pubrepo.truewatch.com/chartrepo/datakit \
  --version "$CHART_VERSION" \
  -n "$DK_NS" \
  -f datakit-values.yaml
kubectl -n "$DK_NS" get daemonset,pod -l app.kubernetes.io/instance="$DK_RELEASE" -o wide
```

Expected result: Each node has one DataKit Pod in the `Running` state, and the creation time of the Pod is later than this upgrade.

### 5.2 DataKit Deployed with datakit.yaml

In the container environment variables of the DaemonSet in `datakit.yaml`, find `ENV_DEFAULT_ENABLED_INPUTS` and append `,ddtrace,profile` to the end of the existing value. The following is an example:

```yaml
        - name: ENV_DEFAULT_ENABLED_INPUTS
          value: statsd,dk,cpu,disk,diskio,mem,swap,system,hostobject,net,host_processes,container,kubernetesprometheus,ddtrace,profile
```

Apply the modified manifest and confirm that the DataKit Pod on every node is ready:

```bash
kubectl apply -f datakit.yaml
kubectl -n datakit rollout status daemonset/datakit
kubectl -n datakit get pods -l app=daemonset-datakit -o wide
```

Expected result: Each node has one DataKit Pod in the `Running` state.

References: [Deploy DataKit with Helm](https://docs.truewatch.com/datakit/datakit-helm/), [DDTrace collector](https://docs.truewatch.com/integrations/ddtrace/), [Profiling collector](https://docs.truewatch.com/integrations/profile/).

## 6. Install dd-trace in the Application

Install dd-trace in the root directory of the application project and write it to the dependencies in `package.json`. Pin it to the verified version:

```bash
npm install dd-trace@6.27.0 --save
```

dd-trace is preloaded through a startup option (see Section 7), so **no changes to the application code are required**. After installation, rebuild and push the application image through the existing process, and make sure that `node_modules` in the image contains `dd-trace`.

If rebuilding the image is not convenient, skip this step and use one of the following two methods instead:

- [Appendix A](#appendix-a-automatic-injection-of-dd-trace-with-datakit-operator): The DataKit Operator injects dd-trace automatically when a Pod is created. The injected dd-trace version differs from the version verified in this guide.
- [Appendix B](#appendix-b-integration-without-rebuilding-the-application-image): An init container installs dd-trace when the Pod starts. The version is the same as the version verified in this guide.

## 7. Configure the Application Deployment

This step describes the configuration to add in the form of a Deployment manifest. If the application is deployed through a Helm Chart, write the configuration into the Chart. If the values of the Chart support custom environment variables (common key names include `env` and `extraEnv`), write them to the values. If not, modify the corresponding position in the Deployment template of the Chart. Do not modify a Deployment managed by Helm directly with `kubectl edit`, because the modification is overwritten the next time `helm upgrade` is run.

### 7.1 Environment Variables

Add the following environment variables to the application container:

| Environment variable | Value | Purpose |
|---|---|---|
| `NODE_OPTIONS` | `--require dd-trace/init` | Preload and initialize dd-trace before the application code runs |
| `DD_SERVICE` | User-defined | Service name. Both traces and Profiling are attributed to this name |
| `DD_ENV` | User-defined | Environment name, for example `production` for a production environment |
| `DD_VERSION` | User-defined | Release version of the application. Keep it consistent with the image tag or release version number so that data can be filtered and compared by version in TrueWatch |
| `DD_AGENT_HOST` | Injected through `status.hostIP` | Address of the DataKit on the same node |
| `DD_TRACE_AGENT_PORT` | `9529` | HTTP port of DataKit |
| `DD_PROFILING_ENABLED` | `true` | Enable Profiling |

Each service uses its own `DD_SERVICE`. Even if all services report to the same DataKit port, TrueWatch displays traces and Profiling separately by service name.

If `NODE_OPTIONS` is already set in the application image or the existing Deployment (for example `--max-old-space-size=2048`), merge `--require dd-trace/init` into the same value, for example `--max-old-space-size=2048 --require dd-trace/init`. Do not define two variables with the same name.

### 7.2 Express and Other Standard Node.js Applications

Taking an Express application as an example, the configuration of the application container in the Deployment is as follows. In the example, content marked with `<...>` is a placeholder and must be replaced with the actual value:

```yaml
apiVersion: apps/v1
kind: Deployment
metadata:
  name: <DEPLOYMENT_NAME>
spec:
  template:
    spec:
      containers:
      - name: <CONTAINER_NAME>
        image: <APP_IMAGE>
        command: ["node", "server.js"]
        env:
        - name: NODE_OPTIONS
          value: "--require dd-trace/init"
        - name: DD_SERVICE
          value: "<SERVICE_NAME>"
        - name: DD_ENV
          value: "<ENV>"
        - name: DD_VERSION
          value: "<APP_VERSION>"
        - name: DD_AGENT_HOST
          valueFrom:
            fieldRef:
              fieldPath: status.hostIP
        - name: DD_TRACE_AGENT_PORT
          value: "9529"
        - name: DD_PROFILING_ENABLED
          value: "true"
```

The placeholders are described as follows:

| Placeholder | Content to fill in |
|---|---|
| `<DEPLOYMENT_NAME>`, `<CONTAINER_NAME>`, `<APP_IMAGE>` | The existing Deployment name, container name, and image address of the application. Keep them unchanged |
| `<SERVICE_NAME>` | The service name displayed for this service in TrueWatch |
| `<ENV>` | The environment name |
| `<APP_VERSION>` | The release version of the application |

The `command` in the example is for illustration only. Keep the original start command of the application. The example lists only the fields relevant to this guide. Keep the other fields (`selector`, `labels`, ports, resource limits, and so on) as in the original configuration of the application.

### 7.3 Next.js Applications

The environment variables of a Next.js application are the same as in 7.2. The difference is that the start command is `next start`. `NODE_OPTIONS` takes effect in the Node.js process started by `next start`:

```yaml
      containers:
      - name: <CONTAINER_NAME>
        image: <APP_IMAGE>
        command: ["npx", "next", "start", "-p", "3000"]
        env:
        - name: NODE_OPTIONS
          value: "--require dd-trace/init"
        - name: DD_SERVICE
          value: "<SERVICE_NAME>"
        # The other DD_ environment variables are the same as in 7.2
```

After integration, two types of spans, `web.request` and `next.request`, appear in the traces of the Next.js service.

## 8. Check for Existing Automatic Injection Before Startup

Some clusters use the OpenTelemetry Operator to inject OpenTelemetry into applications automatically. Before deploying an application integrated with dd-trace, check whether the service has this kind of injection, so that two sets of instrumentation, OpenTelemetry and dd-trace, do not run in the same process.

The OpenTelemetry Operator injection annotation `instrumentation.opentelemetry.io/inject-nodejs` can be set either on the Pod template of a Deployment or on a namespace. When it is set on a namespace, all Pods in that namespace are injected. Therefore, check both locations. Before running the commands, change the first two lines to the actual values:

```bash
APP_NS="your-namespace"
APP_DEPLOY="your-deployment"

kubectl get namespace "$APP_NS" -o jsonpath='{.metadata.annotations}{"\n"}'
kubectl -n "$APP_NS" get deploy "$APP_DEPLOY" \
  -o jsonpath='{.spec.template.metadata.annotations}{"\n"}'
```

Handle the result as follows:

| Check result | Handling |
|---|---|
| Neither location has the annotation | OpenTelemetry injection is not enabled for the service through an annotation. Skip this section and proceed to Section 9 |
| Only the Pod template has the annotation | Remove the annotation as described in 8.1 |
| The namespace has the annotation (whether or not the Pod template also has it) | Explicitly disable injection on the Pod template as described in 8.2 |

### 8.1 Annotation Set on the Pod Template

Remove the annotation from the Pod template of the Deployment of the service:

```yaml
spec:
  template:
    metadata:
      annotations:
        instrumentation.opentelemetry.io/inject-nodejs: "true"   # Remove this line
```

### 8.2 Annotation Set on the Namespace

Do not remove the annotation from the namespace. Otherwise, other services in the same namespace that still use OpenTelemetry also stop being injected. Instead, explicitly set the annotation to `"false"` only on the Pod template of the Deployment that switches to dd-trace. If the Pod template already has this annotation, change its value to `"false"`:

```yaml
spec:
  template:
    metadata:
      annotations:
        instrumentation.opentelemetry.io/inject-nodejs: "false"
```

### 8.3 Apply the Change

If the application is deployed through a Helm Chart, the Pod annotations usually come from the Pod annotation configuration in the Chart values (common key names include `podAnnotations`). Make the change in the values or in the Chart template, rather than modifying the Deployment in the cluster directly.

The OpenTelemetry Operator injects only when a Pod is created, so the Pods must be recreated after the annotation is changed. Modifying the Pod template triggers a rolling update of the Deployment, which recreates the Pods automatically. The changes in this section can be made in the same change as the environment variable changes in Section 7, and deployed in Section 9. If the Pods are not recreated after deployment, recreate them manually. Before running the commands, change the first two lines to the actual values:

```bash
APP_NS="your-namespace"
APP_DEPLOY="your-deployment"

kubectl -n "$APP_NS" rollout restart deployment/"$APP_DEPLOY"
kubectl -n "$APP_NS" rollout status deployment/"$APP_DEPLOY"
```

Whether injection has stopped is determined by the checks in Section 9.

## 9. Deploy and Check Application Startup

Apply the modified configuration and wait for the rolling update to complete. Choose one of the following sets of commands according to how the application is deployed.

For an application deployed through a Helm Chart, change the first four lines to the actual values before running the commands. `APP_RELEASE` is the release name of the application. `APP_CHART` is the Chart used by the release, which can be a local Chart directory or the form `repository-name/chart-name`. `app-values.yaml` is the values file that contains the changes from Section 7 and Section 8:

```bash
APP_NS="your-namespace"
APP_DEPLOY="your-deployment"
APP_RELEASE="your-release"
APP_CHART="./your-chart"

helm -n "$APP_NS" upgrade "$APP_RELEASE" "$APP_CHART" -f app-values.yaml
kubectl -n "$APP_NS" rollout status deployment/"$APP_DEPLOY"
```

For an application deployed through a Deployment manifest, change the first two lines to the actual values before running the commands:

```bash
APP_NS="your-namespace"
APP_DEPLOY="your-deployment"

kubectl -n "$APP_NS" apply -f deployment.yaml
kubectl -n "$APP_NS" rollout status deployment/"$APP_DEPLOY"
```

Confirm that the new Pods have the dd-trace variables set (the variables are the same as in the previous set of commands):

```bash
APP_NS="your-namespace"
APP_DEPLOY="your-deployment"

kubectl -n "$APP_NS" get pod -l app="$APP_DEPLOY" \
  -o jsonpath='{range .items[*]}{.metadata.name}{"\n"}{range .spec.containers[*].env[*]}{"  "}{.name}={.value}{"\n"}{end}{end}'
```

Expected result: The environment variables of each Pod contain `NODE_OPTIONS=--require dd-trace/init` and the `DD_` variables. Adjust the `app` label in the command to the Pod label actually used by the Deployment.

For a service that went through Section 8, also confirm that OpenTelemetry injection has stopped. Before running the commands, change the first three lines to the actual values. `APP_CONTAINER` is the name of the application container:

```bash
APP_NS="your-namespace"
APP_DEPLOY="your-deployment"
APP_CONTAINER="your-container"

kubectl -n "$APP_NS" get pods -l app="$APP_DEPLOY" \
  -o custom-columns='POD:.metadata.name,INIT:.spec.initContainers[*].name'
kubectl -n "$APP_NS" exec deploy/"$APP_DEPLOY" -c "$APP_CONTAINER" -- \
  sh -c 'echo "NODE_OPTIONS=$NODE_OPTIONS"'
```

Expected results:

- In the `INIT` column of the first command, there is no init container whose name starts with `opentelemetry-auto-instrumentation`. The OpenTelemetry Operator adds this init container when it injects, and its name may be `opentelemetry-auto-instrumentation` or `opentelemetry-auto-instrumentation-nodejs`. The absence of this init container is the primary evidence that injection has stopped.
- The `NODE_OPTIONS` output by the second command contains `--require dd-trace/init` and the original options of the application, but does not contain the `/otel-auto-instrumentation` path.

If the init container or the path is still present, injection is still taking place. Check the annotation settings in Section 8 again, and confirm that the Pods have been recreated.

The presence of environment variables starting with `OTEL_` in the container is not a valid criterion. If the application sets variables such as `OTEL_SERVICE_NAME` in its Deployment, these variables remain even after injection has stopped. Because the OpenTelemetry SDK is not loaded, they have no effect.

## 10. Verify in TrueWatch

A few minutes after the application receives requests, verify in TrueWatch in the following order. If the operation is performed in a test environment without continuous business traffic, first access the application endpoints manually a few times to generate trace data.

### 10.1 Services and Traces

1. Go to **APM → Services** and confirm that the service name set in `DD_SERVICE` appears in the list.
2. Go to **APM → Traces**, filter by service name, open a trace, and confirm that the HTTP entry span and its downstream calls are visible.
3. For scenarios with cross-service calls, confirm that the spans of the upstream and downstream services are in the same trace.

### 10.2 Profiling

1. Go to **APM → Profiling**, filter by service name, and confirm that Profiling data exists.
2. Open a Profiling record and confirm that both **Wall Time** and **CPU Time** can be switched between.

### 10.3 Trace-Linked Profiling (Code Hotspots)

1. In the trace explorer, select a span with a **long duration**, for example a request in the application that takes more than 2 seconds and is dominated by CPU computation. If the application has no such request for now, a long-running request can be created temporarily in a test environment to view the result in the interface. The method is described at the end of this section.
2. Open Code Hotspots in the span details and confirm that the CPU Time and the method call tree for the duration of the span are visible, and that business functions can be located.
3. Click **View details** and confirm that it jumps to the Span Duration view in Profiling.

A span with a very short duration (for example, milliseconds) shows the message "Profile data analysis is not supported when Span execution time is too short". This is expected. Select a span with a longer duration for verification.

**Method for creating a long-running request**: Taking an Express application as an example, an endpoint that occupies the CPU for several seconds can be added temporarily in a test environment. The following code is for verification only. Remove it after verification, and do not deploy it to a production environment:

```javascript
// Temporary endpoint for verifying Code Hotspots. Remove after verification.
app.get('/debug/cpu-burn', (req, res) => {
  const ms = Number(req.query.ms) || 3000;
  const end = Date.now() + ms;
  let x = 0;
  while (Date.now() < end) {
    x += Math.sqrt(Math.random());
  }
  res.send(`done ${x > 0}`);
});
```

After deployment, access this endpoint a few times (for example `/debug/cpu-burn?ms=3000`), wait a few minutes, find the corresponding span by resource name in the trace explorer, and view Code Hotspots following the steps above.

## 11. Common Observations

| Observation | Explanation |
|---|---|
| A service such as `<service-name>-postgres` appears in the service list | By default, dd-trace attributes database calls to a separate service name suffixed with the database type. For example, PostgreSQL calls are displayed as `<service-name>-postgres`. |
| Express traces contain many `router.middleware` spans named `handle`, `<anonymous>`, and so on | By default, dd-trace generates one span for each Express middleware. This is normal behavior. |
| Only Wall Time and CPU Time are visible in Profiling | For Node.js Profiling collected through dd-trace, TrueWatch displays the Wall Time and CPU Time types. This is expected. |
| In the request logs of DataKit or in a network capture, dd-trace periodically requests `/v0.7/config` and receives a 404 | This is the polling request of the dd-trace remote configuration feature, and DataKit does not provide this endpoint. This does not affect the reporting of trace and Profiling data and can be ignored. |

## 12. References

- [Deploy DataKit with Helm](https://docs.truewatch.com/datakit/datakit-helm/)
- [Deploy DataKit as a Kubernetes DaemonSet](https://docs.truewatch.com/datakit/datakit-daemonset-deploy/)
- [DDTrace collector](https://docs.truewatch.com/integrations/ddtrace/)
- [DDTrace NodeJS](https://docs.truewatch.com/integrations/ddtrace-nodejs/)
- [Profiling collector](https://docs.truewatch.com/integrations/profile/)
- [Profiling](https://docs.truewatch.com/application-performance-monitoring/profile/)
- [DataKit Operator](https://docs.truewatch.com/datakit/datakit-operator/)
- [DataKit Operator injection of DDTrace](https://docs.truewatch.com/datakit/operator-ddtrace/)

## Appendix A: Automatic Injection of dd-trace with DataKit Operator

The DataKit Operator can inject dd-trace into the application container through an init container when a Pod is created, and automatically sets `NODE_OPTIONS` and the required environment variables. With this method, dd-trace does not need to be installed in the application and the image does not need to be rebuilt. It can replace Section 6 of the main text and simplifies the configuration in Section 7. However, the injected dd-trace version differs from the version verified in the main text, so read A.2 before adopting this method.

### A.1 Prerequisites

Before adopting this method, confirm that the cluster meets all of the following conditions:

- The cluster has **no OpenTelemetry Operator deployed**. Both the DataKit Operator and the OpenTelemetry Operator modify the startup options of Pods, and this guide does not cover the coexistence of the two.
- The dd-trace version listed in A.2 is acceptable. This version differs from the version verified in the main text.
- Section 5 of the main text has been completed, and DataKit has the `ddtrace` and `profile` collectors enabled.
- Kubernetes supports `admissionregistration.k8s.io/v1` (v1.24 or later is recommended), and `MutatingAdmissionWebhook` is enabled.
- Nodes can pull images from `pubrepo.truewatch.com`. In an offline environment, synchronize the images to a private registry first, and enter the full image address of the private registry in the rule.
- When using AWS EKS, the cluster control plane can access port 9543 of the DataKit Operator webhook.

In addition to the information in Section 1 of the main text, this method requires confirming the following environment information:

| Information to confirm | Purpose |
|---|---|
| Kubernetes version and distribution (such as EKS, AKS, ACK, or a self-managed cluster) | Confirm that the admission webhook requirements are met |
| Whether the OpenTelemetry Operator is deployed in the cluster | Confirm that the prerequisites of this method are met |
| Whether the DataKit Operator is already installed in the cluster, and its version | Determine whether A.3 is required |
| Whether nodes can access `pubrepo.truewatch.com`, or whether a private image registry is required | Confirm that the injection image can be pulled |

The information can be collected with the following commands:

```bash
kubectl version
kubectl get crd | grep -i opentelemetry
kubectl -n datakit get deployment datakit-operator \
  -o jsonpath='{.spec.template.spec.containers[0].image}{"\n"}'
```

If the second command produces no output, it usually means that the resource definitions of the OpenTelemetry Operator are not installed in the cluster. If the third command reports `NotFound`, the DataKit Operator is not yet installed.

### A.2 Applicable Versions (Important)

With this method, the dd-trace version running in the application is **determined by the injection image**, not by the dependencies of the application itself. `dd-lib-js-init` is the init container image used by the DataKit Operator. It contains only the dd-trace library and does not change the application image or the Node.js runtime of the application. The default images that the DataKit Operator provides for Node.js are as follows:

| Node.js version of the application | Default image |
|---|---|
| Node.js 16 | `pubrepo.truewatch.com/datakit-operator/dd-lib-js-init:4.55.0` |
| Node.js 18 to 25 | `pubrepo.truewatch.com/datakit-operator/dd-lib-js-init:5.102.0` |

Pay particular attention to the following points:

- The verification conclusions in Section 2 of this guide are based on dd-trace **6.27.0**. The TrueWatch image registry currently provides no corresponding injection image, so the version actually running with this method is one of the versions in the table above, and the verification conclusions in Section 2 do not apply directly to that version.
- If exactly the same dd-trace version as in the main text is required, use the npm installation method in the main text.
- Select the image according to the Node.js version of the application. The image version must be compatible with the Node.js runtime of the application.
- Modifying the `image` field in the rule allows a different image to be specified. Confirm first that the corresponding tag exists in the image registry. Otherwise, the init container fails to pull the image and injection does not occur.
- Before enabling this method in a production environment, complete the verification of traces, Profiling, and Code Hotspots in a test environment according to Section 10 of the main text.

### A.3 Install the DataKit Operator

If the DataKit Operator is not yet installed in the cluster, run the following commands to install it and wait for it to become ready:

```bash
kubectl get namespace datakit || kubectl create namespace datakit
wget https://static.truewatch.com/datakit-operator/datakit-operator.yaml
kubectl apply -f datakit-operator.yaml
kubectl -n datakit rollout status deployment/datakit-operator --timeout=2m
```

If the cluster is managed with Helm, install with Helm instead:

```bash
helm install datakit-operator datakit-operator \
  --repo https://pubrepo.truewatch.com/chartrepo/truewatch \
  -n datakit --create-namespace
kubectl -n datakit rollout status deployment/datakit-operator --timeout=2m
```

Skip this step if the cluster already has it installed.

### A.4 Add the Node.js Injection Rule

The configuration of the DataKit Operator is stored in the `jsonconfig` key of the ConfigMap `datakit-operator-config` in the `datakit` namespace. First view the current configuration:

```bash
kubectl -n datakit get configmap datakit-operator-config \
  -o jsonpath='{.data.jsonconfig}{"\n"}'
```

Then edit the ConfigMap and add a Node.js rule to the `admission_inject_v2.ddtraces` array. Keep the other existing configuration in `jsonconfig` (such as the default Beacon rule and the `otels` list) unchanged, and modify only `ddtraces`:

```bash
kubectl -n datakit edit configmap datakit-operator-config
```

An example rule is as follows:

```json
{
    "admission_inject_v2": {
        "ddtraces": [
            {
                "name": "ddtrace-nodejs",
                "language": "nodejs",
                "namespace_selectors": ["^<NAMESPACE>$"],
                "label_selectors": ["app=<APP_LABEL_1>", "app=<APP_LABEL_2>"],
                "check_annotation": false,
                "image": "pubrepo.truewatch.com/datakit-operator/dd-lib-js-init:5.102.0",
                "envs": {
                    "DD_AGENT_HOST": "{fieldRef:status.hostIP}",
                    "DD_TRACE_AGENT_PORT": "9529",
                    "DD_PROFILING_ENABLED": "true"
                }
            }
        ]
    }
}
```

The fields in the rule are described as follows:

| Field | Description |
|---|---|
| `language` | Fixed to `nodejs` |
| `namespace_selectors` | An array of namespace regular expressions. Use `^` and `$` for an exact match. The example matches only the `<NAMESPACE>` namespace. Replace it with the namespace of the application |
| `label_selectors` | An array of Pod label selection conditions. Multiple conditions in the array have an "or" relationship. The example matches Pods whose `app` label is `<APP_LABEL_1>` or `<APP_LABEL_2>`. Replace them with the actual label values, and add or remove entries as needed |
| `check_annotation` | When `false`, all matching Pods are injected using the image in `image` |
| `image` | The image used for injection. Select it according to the image table in A.2 and the Node.js version of the application. The example applies to Node.js 18 to 25 |
| `envs` | The environment variables injected into the application container. `{fieldRef:status.hostIP}` takes the IP of the node where the Pod runs, which is the address of the DataKit on the same node |

When both `namespace_selectors` and `label_selectors` are configured, a Pod must satisfy both dimensions. The DataKit Operator does not recognize the programming language of the application, so use the selection conditions to select only Node.js applications.

If the DataKit Operator is installed with Helm, do not edit the ConfigMap directly. Instead, write the complete configuration into `configmap.jsonconfig` in the values and then upgrade the release. The `configmap.jsonconfig` in the values replaces the default rules of the Chart as a whole, so use the current configuration retrieved above as the basis and add only the Node.js rule to `ddtraces`:

Step 1: Export the current custom values:

```bash
helm -n datakit get values datakit-operator -o yaml > operator-values.yaml
```

Step 2: Edit `operator-values.yaml` and write `configmap.jsonconfig`. The following example lists only the `ddtraces` part. When writing the actual configuration, keep the other existing content of the current configuration (such as the default Beacon rule and the `otels` list) in the JSON as well:

```yaml
configmap:
  jsonconfig: |
    {
        "admission_inject_v2": {
            "ddtraces": [
                {
                    "name": "ddtrace-nodejs",
                    "language": "nodejs",
                    "namespace_selectors": ["^<NAMESPACE>$"],
                    "label_selectors": ["app=<APP_LABEL_1>", "app=<APP_LABEL_2>"],
                    "check_annotation": false,
                    "image": "pubrepo.truewatch.com/datakit-operator/dd-lib-js-init:5.102.0",
                    "envs": {
                        "DD_AGENT_HOST": "{fieldRef:status.hostIP}",
                        "DD_TRACE_AGENT_PORT": "9529",
                        "DD_PROFILING_ENABLED": "true"
                    }
                }
            ]
        }
    }
```

Step 3: Upgrade the release:

```bash
helm upgrade datakit-operator datakit-operator \
  --repo https://pubrepo.truewatch.com/chartrepo/truewatch \
  -n datakit \
  -f operator-values.yaml
```

Whichever method is used to modify the configuration, restart the DataKit Operator afterward so that the rule takes effect:

```bash
kubectl -n datakit rollout restart deployment/datakit-operator
kubectl -n datakit rollout status deployment/datakit-operator
```

### A.5 Adjust the Application Deployment

With this method, the Deployment of the application needs only the environment variables that identify the service:

```yaml
        env:
        - name: DD_SERVICE
          value: "<SERVICE_NAME>"
        - name: DD_ENV
          value: "<ENV>"
        - name: DD_VERSION
          value: "<APP_VERSION>"
```

The placeholders have the same meaning as in 7.2 of the main text. Note the following two points:

- **Do not** set `NODE_OPTIONS=--require dd-trace/init` in the Deployment. The DataKit Operator automatically appends the injection path to the end of `NODE_OPTIONS`. If dd-trace is not installed in the image, a manually set `--require dd-trace/init` also causes the application to fail to start.
- The variables in `envs` of the rule do not override variables with the same name that already exist in the application container. If variables such as `DD_AGENT_HOST` are already set in the Deployment, the values in the Deployment take precedence.

The DataKit Operator injects only when a Pod is created. Modifying the Deployment triggers a rolling update automatically. If the Deployment has not changed, recreate the Pods manually. Before running the commands, change the first two lines to the actual values:

```bash
APP_NS="your-namespace"
APP_DEPLOY="your-deployment"

kubectl -n "$APP_NS" rollout restart deployment/"$APP_DEPLOY"
kubectl -n "$APP_NS" rollout status deployment/"$APP_DEPLOY"
```

### A.6 Confirm the Injection Result

Check the init containers of the new Pods to confirm that injection has occurred. Before running the command, change the first two lines to the actual values:

```bash
APP_NS="your-namespace"
APP_DEPLOY="your-deployment"

kubectl -n "$APP_NS" get pods -l app="$APP_DEPLOY" \
  -o custom-columns='POD:.metadata.name,INIT:.spec.initContainers[*].name'
```

Expected result: `datakit-lib-init` appears in the `INIT` column.

Confirm that the startup options of the application process contain the injection path (the variables are the same as in the previous command):

```bash
APP_NS="your-namespace"
APP_DEPLOY="your-deployment"

kubectl -n "$APP_NS" exec deploy/"$APP_DEPLOY" -- \
  sh -c 'echo "NODE_OPTIONS=$NODE_OPTIONS"'
```

Expected result: The output contains `--require=/datadog-lib/node_modules/dd-trace/init`.

After confirming the injection, verify traces, Profiling, and Code Hotspots in TrueWatch according to Section 10 of the main text.

### A.7 Troubleshooting When Injection Does Not Take Effect

Check the following in order:

1. After the configuration was modified, whether the DataKit Operator was restarted and the application Pods were recreated.
2. Whether the namespace and the Pod labels of the Pod both match the same rule.
3. Whether `admission.datakit/enabled`, `admission.datakit/tracing.enabled`, or `admission.datakit/ddtrace.enabled` is set to `"false"` on the Pod. These annotations disable injection.
4. Check the DataKit Operator logs for warnings related to selection conditions, images, or environment variables:

```bash
kubectl -n datakit logs deployment/datakit-operator --since=10m
```

If a Pod stays in the initialization phase, check the events and logs of `datakit-lib-init`. If the image pull fails, check the image address, the node network, and the image registry credentials. If injection has occurred but there is no data in TrueWatch, confirm that the process actually started by the application retains the injected `NODE_OPTIONS`, and that it can reach the address pointed to by `DD_AGENT_HOST` and `DD_TRACE_AGENT_PORT`.

## Appendix B: Integration Without Rebuilding the Application Image

This method adds an init container to the application Pod. When the Pod starts, the init container first installs dd-trace into a shared volume. The application container mounts the same volume and loads dd-trace through `NODE_OPTIONS` by absolute path. In this way, the application image does not need to be modified, and the dd-trace version can match the verified version in Section 2.

With this method, Section 6 of the main text is not required, Section 7 is configured according to B.3 of this appendix, and the remaining steps are unchanged.

### B.1 Prerequisites

- When the Pod starts, the init container can access an npm registry. It can be the public registry `registry.npmjs.org` or an internal enterprise npm mirror.
- The image used by the init container must match the application image in Node.js major version, CPU architecture, and libc type (glibc, or musl as used by Alpine). The Profiling component of dd-trace contains native modules, which may fail to load when the platforms differ. **It is recommended to use the application image itself as the init container image**, as long as the application image contains `npm`.
- The Node.js version of the application is 22 or later, to meet the runtime requirement of dd-trace 6.27.0.
- dd-trace is downloaded again every time a Pod is created, so the Pod startup time increases accordingly, and the method depends on the availability of the npm registry.

### B.2 Environment Information to Confirm

In addition to the information in Section 1 of the main text, this method requires confirming the following information:

| Information to confirm | Purpose |
|---|---|
| Whether the application image contains `npm` | Determine whether the application image can be used as the init container image |
| Whether the Pod can access `registry.npmjs.org`, or the address of the internal enterprise npm mirror | Confirm that the init container can download dd-trace |
| Whether the application container enables a read-only root file system (`readOnlyRootFilesystem`), and the user it runs as | Confirm that the npm cache directory is writable |

The following command confirms whether the application image contains `npm`. Before running it, change the first two lines to the actual values:

```bash
APP_NS="your-namespace"
APP_DEPLOY="your-deployment"

kubectl -n "$APP_NS" exec deploy/"$APP_DEPLOY" -- npm -v
```

If a version number is printed, the application image contains `npm`.

### B.3 Configure the Deployment

In the Pod template of the Deployment, add a shared volume and an init container, mount the volume in the application container, and set the environment variables. In the example, content marked with `<...>` is a placeholder, with the same meaning as in 7.2 of the main text:

```yaml
spec:
  template:
    spec:
      volumes:
      - name: dd-trace-lib
        emptyDir: {}
      initContainers:
      - name: dd-trace-install
        image: <APP_IMAGE>
        command:
        - sh
        - -c
        - npm install --prefix /dd-trace-lib --cache /tmp/npm-cache --no-audit --no-fund dd-trace@6.27.0
        volumeMounts:
        - name: dd-trace-lib
          mountPath: /dd-trace-lib
      containers:
      - name: <CONTAINER_NAME>
        image: <APP_IMAGE>
        volumeMounts:
        - name: dd-trace-lib
          mountPath: /dd-trace-lib
        env:
        - name: NODE_OPTIONS
          value: "--require /dd-trace-lib/node_modules/dd-trace/init"
        - name: DD_SERVICE
          value: "<SERVICE_NAME>"
        - name: DD_ENV
          value: "<ENV>"
        - name: DD_VERSION
          value: "<APP_VERSION>"
        - name: DD_AGENT_HOST
          valueFrom:
            fieldRef:
              fieldPath: status.hostIP
        - name: DD_TRACE_AGENT_PORT
          value: "9529"
        - name: DD_PROFILING_ENABLED
          value: "true"
```

Configuration notes:

- **init container image**: The example uses the application image itself. If the application image does not contain `npm`, use the official Node.js image that matches the Node.js major version and the image variant of the application. For example, use `node:22-alpine` when the application is based on `node:22-alpine`.
- **`NODE_OPTIONS`**: Unlike the main text, this uses the absolute path of dd-trace, `/dd-trace-lib/node_modules/dd-trace/init`. If the application already has `NODE_OPTIONS`, it likewise needs to be merged into a single value.
- **Internal enterprise npm mirror**: Add the environment variable `npm_config_registry` to the init container, with the address of the mirror as its value:

```yaml
        env:
        - name: npm_config_registry
          value: "<NPM_REGISTRY_URL>"
```

- **Read-only root file system**: The example sets the npm cache directory to `/tmp/npm-cache`. If the root file system of the init container is read-only, additionally mount an emptyDir volume at `/tmp`.
- **Next.js applications**: The configuration is the same. Keep only the original start command of the application (such as `next start`).
- **Services switching from OpenTelemetry injection**: Still check for and remove the `instrumentation.opentelemetry.io/inject-nodejs` annotation according to Section 8 of the main text.
- **Applications deployed through a Helm Chart**: The Chart must support custom `initContainers`, `volumes`, and `volumeMounts` (common key names include `initContainers`, `extraVolumes`, and `extraVolumeMounts`). If the Chart does not support them, add the configuration above to the Deployment template of the Chart.

### B.4 Confirm the Installation Result

After applying the modified Deployment and waiting for the rolling update to complete, view the logs of the init container. Before running the command, change the first two lines to the actual values:

```bash
APP_NS="your-namespace"
APP_DEPLOY="your-deployment"

kubectl -n "$APP_NS" logs deploy/"$APP_DEPLOY" -c dd-trace-install
```

Expected result: The log contains an installation success message such as `added ... packages`, and no `ERR!` errors.

Confirm that dd-trace can be read in the application container and that the version is correct (the variables are the same as in the previous command):

```bash
APP_NS="your-namespace"
APP_DEPLOY="your-deployment"

kubectl -n "$APP_NS" exec deploy/"$APP_DEPLOY" -- \
  node -p "require('/dd-trace-lib/node_modules/dd-trace/package.json').version"
```

Expected result: The output is `6.27.0`.

After confirmation, verify traces, Profiling, and Code Hotspots in TrueWatch according to Section 10 of the main text. When running the check commands in Section 9 of the main text, `NODE_OPTIONS` should contain `--require /dd-trace-lib/node_modules/dd-trace/init`.

### B.5 Troubleshooting Common Problems

| Observation | Troubleshooting direction |
|---|---|
| The Pod stays in `Init:Error` or `Init:CrashLoopBackOff` | View the logs of `dd-trace-install`. Common causes are that the npm registry cannot be reached, or that the npm cache directory is not writable |
| Network timeouts or `ENOTFOUND` appear in the init container logs | Confirm that the Pod can access the npm registry. When using an internal enterprise mirror, confirm that `npm_config_registry` is configured correctly |
| `EACCES` or `EROFS` appears in the init container logs | The npm cache directory is not writable. Mount an emptyDir volume at `/tmp` as described in B.3 |
| The application fails to start with `Cannot find module '/dd-trace-lib/node_modules/dd-trace/init'` | Confirm that the application container mounts the `dd-trace-lib` volume and that the mount path matches the path in `NODE_OPTIONS` |
| Traces are normal, but Profiling has no data, or the application log shows an error about a native module failing to load | The platform of the init container image differs from that of the application image. Use the application image itself, or a Node.js image that matches the variant of the application image, as the init container image |
