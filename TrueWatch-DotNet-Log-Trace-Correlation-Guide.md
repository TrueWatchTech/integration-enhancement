# .NET Log–Trace Correlation Guide · TrueWatch

Scope: for .NET applications instrumented with the .NET Tracer (dd-trace-dotnet) reporting to TrueWatch via DataKit, this guide enables each service's logs to carry its trace identifiers and correlate with the corresponding APM service. It covers the full path: identifier injection on the application side, log collection by DataKit, and the one field-alignment step required on the DataKit side. It does not cover base tracer/APM installation.

---

## 1. Prerequisites

1. The application is already instrumented with the .NET Tracer (automatic instrumentation) and trace data reports to TrueWatch through DataKit.
2. Unified Service Tagging (UST) is configured at runtime for each service: `DD_ENV`, `DD_SERVICE`, `DD_VERSION`.
3. DataKit log collection is available on the host (or container) where the application runs.

Supported logging libraries: Serilog (v1.4+), log4net, NLog, and Microsoft.Extensions.Logging.

---

## 2. How it works

Correlation relies on four pieces working together:

1. **Injection** — at log time, the tracer writes the active trace/span identifiers and service tags into each log record (`dd.trace_id`, `dd.span_id`, `dd.service`, `dd.env`, `dd.version`).
2. **JSON formatting** — the logging library emits those fields as structured JSON so they can be parsed without custom rules.
3. **Collection** — DataKit tails the log files (or receives them over a socket) and parses the JSON.
4. **Field alignment** — a DataKit pipeline maps the injected `dd.trace_id` / `dd.span_id` to the `trace_id` / `span_id` fields that TrueWatch uses for correlation, parsed as strings.

TrueWatch correlates a log with an APM trace when the log carries `trace_id`, `span_id`, `service`, `env`, and `version` that match the trace. Steps 1–2 happen in the application; steps 3–4 happen in DataKit.

---

## 3. Step 1 — Enable identifier injection

Injection is controlled by `DD_LOGS_INJECTION`.

- Starting with .NET Tracer version 3.24.0, `DD_LOGS_INJECTION` is enabled by default.
- For older versions, set `DD_LOGS_INJECTION=true` in the application's environment.

Enabling injection alone does not render the fields into the log output — the logging library must also be configured to emit them (Step 2).

---

## 4. Step 2 — Configure the logging library to emit the fields as JSON

Configure the library the application uses. In all cases, ensure the output is JSON.

### Serilog

With automatic instrumentation and UST configured, Serilog receives the correlation properties automatically. Emit them via a JSON formatter/sink. No manual property mapping is required beyond using a JSON output format.

### log4net

Include the Datadog properties in a JSON layout — either individually or by including all properties:

```xml
<layout type="log4net.Layout.SerializedLayout, log4net.Ext.Json">
  <decorator type="log4net.Layout.Decorators.StandardTypesDecorator, log4net.Ext.Json" />
  <default />
  <remove value="ndc" />
  <remove value="message" />
  <member value="message:messageobject" />

  <!-- Include individual properties ... -->
  <member value='dd.env' />
  <member value='dd.service' />
  <member value='dd.version' />
  <member value='dd.trace_id' />
  <member value='dd.span_id' />
  <!-- ... OR include all properties -->
  <member value='properties'/>
</layout>
```

### NLog

Emit mapped diagnostic context in a `JsonLayout`. The attribute name depends on the NLog version:

```xml
<!-- NLog 5.0+ -->
<layout xsi:type="JsonLayout" includeScopeProperties="true">
  <attribute name="date" layout="${longdate}" />
  <attribute name="level" layout="${level:upperCase=true}"/>
  <attribute name="message" layout="${message}" />
  <attribute name="exception" layout="${exception:format=ToString}" />
</layout>

<!-- NLog 4.6+ : use includeMdlc="true" -->
<!-- NLog 4.5  : use includeMdc="true"  -->
```

### Microsoft.Extensions.Logging

Enable log scopes and a JSON formatter:

```csharp
Host.CreateDefaultBuilder(args)
    .ConfigureLogging(logging =>
    {
        logging.AddFile(opts =>
        {
            opts.IncludeScopes = true;   // required so identifiers are added
            opts.FormatterName = "json";
        });
    });
```

When a trace is active, `dd_trace_id` and `dd_span_id` are injected; when no trace is active, only `dd_env`, `dd_service`, and `dd_version` are injected.

> Note on field names: log4net and NLog emit dotted names (`dd.trace_id`, `dd.span_id`, …). Serilog and Microsoft.Extensions.Logging require valid identifiers and emit underscore names (`dd_trace_id`, `dd_span_id`, …). Account for whichever form your library produces in the DataKit pipeline (Step 4).

---

## 5. Step 3 — Configure DataKit log collection

Collect the application's JSON logs with the DataKit `logging` collector. Copy `conf.d/samples/logging.conf.sample` to `logging.conf` and set the file paths, source, and service:

```toml
[[inputs.logging]]
  logfiles = [
    "/opt/app/logs/service-a/*.json",
  ]
  # 'source' selects the pipeline (<source>.p) and labels the data
  source = "service-a"
  # 'service' should match the app's DD_SERVICE for this service
  service = "service-a"
  # pipeline = ""   # defaults to <source>.p
```

Collection method follows the deployment model: tail files for host/self-hosted or IIS deployments; collect container stdout for containerized deployments; or use socket collection where applicable. JSON logs are parsed automatically; non-JSON formats require custom parsing rules in the pipeline.

Ensure the user that DataKit runs as can read the log files. A host install of DataKit runs as root and can typically read them without changes. If DataKit runs as a non-root user, or the application writes logs with restrictive permissions under a dedicated service account, grant read access to the log directory/files (for example, via group permissions). Changing ownership is only necessary when DataKit cannot otherwise read the files.

---

## 6. Step 4 — Align the fields in a DataKit pipeline

TrueWatch correlates on `trace_id` / `span_id`. The tracer injects `dd.trace_id` / `dd.span_id` (or the underscore form). Map them in the pipeline for the source (for example `service-a.p`), and ensure the identifiers are strings:

```python
# service-a.p — for a library that emits dotted names (log4net / NLog)
json(_, `dd.trace_id`, trace_id)
json(_, `dd.span_id`,  span_id)
json(_, `dd.service`,  service)
json(_, `dd.env`,      env)
json(_, `dd.version`,  version)

cast(trace_id, "str")
cast(span_id,  "str")
```

For libraries that emit underscore names (Serilog / Microsoft.Extensions.Logging), extract `dd_trace_id` / `dd_span_id` instead:

```python
json(_, dd_trace_id, trace_id)
json(_, dd_span_id,  span_id)
json(_, dd_service,  service)
json(_, dd_env,      env)
json(_, dd_version,  version)

cast(trace_id, "str")
cast(span_id,  "str")
```

Parsing `trace_id` and `span_id` as strings is required — numeric parsing breaks correlation. Ensure the `trace_id` representation in the logs matches the representation stored on the trace side; if the environment uses 128-bit trace IDs, confirm both sides use the same form.

---

## 7. Multiple services, each correlated with its own APM service

Correlation is per service and is driven entirely by Unified Service Tagging — there is no cross-wiring between services:

1. Give each service its own `DD_SERVICE` (plus `DD_ENV`, `DD_VERSION`) at runtime.
2. With injection enabled, each service's logs carry that service's own `dd.service` and `dd.trace_id`, so each log line correlates only to that service's traces.
3. In DataKit, add one `[[inputs.logging]]` block per service, pointing `logfiles` at that service's log files and setting `source` / `service` to the service name. Apply the same field-alignment pipeline (Section 6) per source.

The result is N services with N sets of tags, each log correctly associated with its respective APM service.

---

## 8. Field reference

| Field (in log) | Meaning | Notes |
|---|---|---|
| `dd.trace_id` / `dd_trace_id` | Active trace ID at log time | Map to `trace_id`; parse as string |
| `dd.span_id` / `dd_span_id` | Active span ID at log time | Map to `span_id`; parse as string |
| `dd.service` / `dd_service` | Service name | From `DD_SERVICE` |
| `dd.env` / `dd_env` | Environment | From `DD_ENV` |
| `dd.version` / `dd_version` | Service version | From `DD_VERSION` |

---

## 9. Verification

1. Confirm the running process actually has `DD_LOGS_INJECTION` (and UST) in effect — inspect the live process environment, not just the shell.
2. Confirm a sample log line is JSON and contains the `dd.trace_id` (or `dd_trace_id`) field with a non-zero value while a request is being traced.
3. In TrueWatch, open a trace for the service and confirm its correlated logs appear; open a log and confirm it links back to the trace.
4. If logs are collected but not correlated, re-check the pipeline field mapping (Section 6) and that `trace_id` is a string.

---

## Appendix: References

- .NET log collection and pipeline (DataKit): `https://docs.truewatch.com/integrations/logging/`
- Correlating APM with logs (TrueWatch): `https://docs.truewatch.com/application-performance-monitoring/collection/connect-log/`
- Pipeline scripting reference (DataKit): `https://docs.truewatch.com/pipeline/`
