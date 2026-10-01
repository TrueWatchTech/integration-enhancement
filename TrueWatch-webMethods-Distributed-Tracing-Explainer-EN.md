# Distributed Tracing for Software AG / IBM webMethods Integration Server: Capability Boundaries and Recommended Approach

## 1. Purpose and scope

This document explains why attaching an external Java tracing agent (such as the Datadog Java tracer `dd-trace-java`, or the OpenTelemetry Java agent) to a Software AG / IBM webMethods Integration Server (hereafter "webMethods IS" or "IS") cannot, on its own, achieve end-to-end distributed trace collection, and it describes an approach that can meet that objective.

Target scenario: for an endpoint such as `/reg/v1` hosted on webMethods IS v10.15, collect one complete and connected trace. That trace should include the inbound request and should present the internal Flow Services invoked during its processing (such as `pub.flow:callService`) as child spans, rather than as a set of isolated, unrelated spans.

The conclusions in this document are based on the observed trace data, the official compatibility documentation of the tracing agents, and the official IBM webMethods documentation. Sources are listed in Section 9.

## 2. APM tracing objectives for webMethods

1. The entry span of each trace presents the real endpoint URI (for example `/reg/v1`).
2. The internal Flow Services invoked while handling the request are presented as child spans.
3. A complete end-to-end trace is obtained across the services involved.

The actual result of the current APM approach is as follows: only isolated boundary spans are collected (for example, a span whose resource is `GET /`), with no endpoint URI and no internal Flow Service child spans, and the spans cannot be correlated into a complete trace. The technical explanation for this result follows.

## 3. How auto-instrumentation tracing works

Both `dd-trace-java` and the OpenTelemetry Java agent are auto-instrumentation tracing agents, loaded into the JVM at startup as a Java agent. Their mechanism is to apply bytecode instrumentation to the frameworks and libraries they have built-in support for. For each category of supported framework, the agent carries a dedicated integration that precisely defines which classes and methods to intercept.

Two kinds of instrumentation are relevant to this scenario:

- **Inbound (server-side) instrumentation.** To generate an entry span with the correct route, the agent must recognize the HTTP server framework that receives the request (such as Java Servlet, Tomcat, Jetty, Netty, Spring MVC, or Undertow). The agent intercepts the server's request-handling method, extracts the resolved route, and creates a server span. This server span forms the root of the trace and becomes the parent of all subsequent spans.

- **Outbound and internal instrumentation.** When the application calls a database, a message broker, or another HTTP service, the corresponding integration creates a child span and propagates the trace context.

From this follows a fundamental constraint: **an auto-instrumentation agent can only create spans for frameworks covered by a built-in integration.** If an application executes logic through a framework the agent does not recognize, the agent cannot create spans for that logic, because there is no instrumentation point available to intercept. The agent has no general capability to automatically discover arbitrary application logic.

## 4. Why webMethods Integration Server is different

webMethods Integration Server is a proprietary integration platform. Two of its core components are not standard Java frameworks that the agent can recognize:

- **Its inbound HTTP listener is a proprietary implementation.** Requests do not enter through a standard servlet container that the agent recognizes. The agent's server-side integrations (Servlet, Tomcat, Jetty, Netty, and so on) do not match webMethods' own HTTP server. As a result, no inbound server span is created, and the resolved endpoint URI (`/reg/v1`) is not collected as a span.

- **Its service execution engine is a proprietary implementation.** Flow Services and built-in services such as `pub.flow:callService` are executed by webMethods' own engine (classes under the `com.wm.*` packages). The agent has no integration for this engine, so it does not create child spans for internal Flow Service calls.

The only operations the agent can instrument inside webMethods are those that pass through a standard Java library the agent already supports. The most typical example is an outbound HTTP call made through the JDK class `java.net.HttpURLConnection`. The agent has a built-in `HttpURLConnection` integration, so it creates a client span for each such outbound call.

## 5. What the observed data confirms

A representative span from the environment has the following key attributes:

```
component   = httpurlconnection
span.kind   = client
http.url    = http://10.1.5.12:9000/
resource    = GET /
parent_id   = 0
thread.name = fProcessThreadedQueue - Session 20
```

This span is not the inbound `/reg/v1` request; its attributes are sufficient to determine its nature:

- `component = httpurlconnection` and `span.kind = client` indicate that the span was produced by the JDK `HttpURLConnection` integration — it is an outbound call that webMethods made to an external system (`10.1.5.12:9000`).
- `parent_id = 0` indicates that the span is a root span with no parent. Had the inbound request been traced, this outbound call would have been a child of that inbound server span; instead, it stands alone.
- The resource `GET /` is the path of that outbound call, not an inbound endpoint; the inbound `/reg/v1` request does not appear in the collected data.

This is consistent with the mechanism described in Section 4: because neither the inbound request nor the service execution engine is instrumented, there is no entry span available to serve as a root and correlate the operations. Each outbound call that webMethods makes therefore appears as an isolated, parentless span. This is the direct cause of the "spans are isolated and cannot be correlated into a complete trace" symptom. It is a gap in collection coverage, not an inherent property of the trace data — these spans are meant to be correlated, and appear isolated only because there is no entry span to group them under.

## 6. Why external tracing agents cannot close this coverage gap

### 6.1 The Datadog Java tracer (`dd-trace-java`)

The official list of supported frameworks and libraries for the Datadog Java tracer does not include webMethods Integration Server, nor any Software AG / IBM webMethods component (comparable integration platforms such as MuleSoft and TIBCO BusinessWorks are on the list; webMethods is not). Because there is no integration for webMethods' HTTP server or service engine, the agent cannot create the inbound span or the Flow Service child spans; it can only collect the standard JDK outbound calls described above.

### 6.2 The OpenTelemetry Java agent

Switching to the OpenTelemetry Java auto-instrumentation agent does not change this result. Its official list of supported libraries likewise does not include webMethods or any Software AG component. It uses the same per-framework integration model, has no integration for webMethods, and the coverage gap remains.

### 6.3 Summary

Neither external auto-instrumentation agent can automatically trace webMethods' inbound requests or internal Flow Services, because neither has an integration for webMethods' proprietary components. This is an inherent capability boundary of the approach, not a configuration defect; no agent configuration can make an unrecognized framework visible to an auto-instrumentation agent.

## 7. An approach that meets the collection objective

As established in Sections 3 through 6, the collection objective cannot be met with an external auto-instrumentation agent; the trace data must be generated and exported by webMethods itself.

IBM webMethods provides this capability through its End-to-End Monitoring (E2EM) self-hosted monitoring agent. Deployed onto the Integration Server (package `WmE2EMIntegrationAgent`; the API Gateway uses `WmE2EMAPIAgent`), it can export transaction traces using the OpenTelemetry standard over OTLP/HTTP to a chosen destination. Per IBM's official documentation, this capability applies to Integration Server v10.15 (and v10.11); v10.7 and earlier are not supported, and the Integration Server should be on a current fix level using a JDK 17-compliant fix.

Because the export uses the standard OTLP/HTTP protocol, the trace data can be sent to an OpenTelemetry Collector and then forwarded to TrueWatch, which ingests OpenTelemetry trace data. In an environment that already runs an OpenTelemetry Collector, the data path is:

```
webMethods IS (E2EM agent)  ──OTLP/HTTP──▶  OpenTelemetry Collector  ──▶  TrueWatch
```

Traces produced by this path are generated by webMethods itself, which is the only way to obtain spans that reflect its internal processing.

### 7.1 Constraints to account for in planning

Per IBM's documentation, the E2EM OpenTelemetry capability has the following constraints, which should be considered during solution planning:

- It exports Traces only (not metrics or logs).
- It supports OTLP/HTTP only; OTLP/gRPC is listed as planned for a future release.
- Mutual (two-way) SSL is not supported.

### 7.2 Items to be verified for E2EM

The description of the E2EM approach in this section is compiled from IBM's official documentation. The following two items are required to meet the core objectives of this scenario, are not explicitly stated in IBM's documentation, and should be verified before implementation:

1. **Whether per–Flow Service child spans are produced.** IBM's documentation confirms that the E2EM agent exports transaction traces via OpenTelemetry, but it does not state whether the exported traces include per–Flow Service child spans (such as `pub.flow:callService`), or only transaction-level (inbound) spans.
2. **Whether the entry span carries the real endpoint URI.** It is not stated whether the entry span uses the resolved endpoint URI (such as `/reg/v1`) as its resource and route information.

Because both "per–Flow Service visibility" and "the entry span showing the real endpoint URI" are core objectives of this scenario, these two items should be confirmed with IBM / Software AG before implementation, or validated in a test environment by issuing a single `/reg/v1` request and inspecting the result.

## 8. Comparison of approaches

| Approach | Inbound endpoint span (`/reg/v1`) | Internal Flow Service child spans | Notes |
|---|---|---|---|
| Datadog Java tracer (`dd-trace-java`), default | Not supported | Not supported | webMethods is not in the supported integration list; only standard JDK outbound calls are collected, appearing as isolated spans |
| OpenTelemetry Java agent, default | Not supported | Not supported | webMethods is not in the supported libraries list; same limitation |
| webMethods native OpenTelemetry (E2EM agent) → OTLP/HTTP → OpenTelemetry Collector → TrueWatch | To be verified (see 7.2) | To be verified (see 7.2) | Product-supported path; applies to IS v10.15; Traces only, OTLP/HTTP only; both the inbound endpoint URI and the Flow Service child spans require verification |

## 9. References

- Datadog Java tracer — supported frameworks and libraries: `https://docs.datadoghq.com/tracing/trace_collection/compatibility/java/`
- OpenTelemetry Java instrumentation — supported libraries: `https://github.com/open-telemetry/opentelemetry-java-instrumentation/blob/main/docs/supported-libraries.md`
- IBM webMethods End-to-End Monitoring — OpenTelemetry (OTLP) trace export: `https://docs.webmethods.io/e2e/using_e2e/otlp`
- TrueWatch OpenTelemetry ingestion: `https://docs.truewatch.com/integrations/opentelemetry/`

> Statements in this document regarding versions and support levels reflect the referenced documentation as of 2026-10-01 and should be re-checked against the current vendor documentation before implementation.
