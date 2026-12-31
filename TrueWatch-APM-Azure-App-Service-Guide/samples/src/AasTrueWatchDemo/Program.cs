using System.Diagnostics;
using OpenTelemetry.Metrics;
using OpenTelemetry.Resources;
using OpenTelemetry.Trace;

// -----------------------------------------------------------------------------
// Sample app for Azure App Service -> TrueWatch APM
//
// APM_MODE selects how the app is instrumented (set it as an App Service setting):
//   ddtrace : Datadog .NET tracer via CLR profiler (zero code). Configured by env vars only.
//   otel    : OpenTelemetry .NET SDK, OTLP/HTTP to DataKit. Configured in code + OTEL_* env vars.
//   none    : no APM (baseline).
// Run only ONE mode at a time, otherwise every request is traced twice.
// -----------------------------------------------------------------------------

var builder = WebApplication.CreateBuilder(args);

var mode = (Environment.GetEnvironmentVariable("APM_MODE") ?? "none").Trim().ToLowerInvariant();
var serviceName = Environment.GetEnvironmentVariable("OTEL_SERVICE_NAME")
                  ?? Environment.GetEnvironmentVariable("DD_SERVICE")
                  ?? "aas-truewatch-demo";

// Custom business spans. In ddtrace mode, DD_TRACE_OTEL_ENABLED=true makes the Datadog tracer
// pick up this ActivitySource. In otel mode, AddSource() below does the same.
const string ActivitySourceName = "AasTrueWatchDemo.Orders";
var activitySource = new ActivitySource(ActivitySourceName);
builder.Services.AddSingleton(activitySource);

if (mode == "otel")
{
    // OTLP/HTTP needs the *full* DataKit path. The SDK default is /v1/traces, DataKit expects /otel/v1/traces.
    var endpoint = Environment.GetEnvironmentVariable("OTEL_EXPORTER_OTLP_ENDPOINT") ?? "http://127.0.0.1:9529/otel";
    var tracesUri  = new Uri(Environment.GetEnvironmentVariable("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT")  ?? $"{endpoint.TrimEnd('/')}/v1/traces");
    var metricsUri = new Uri(Environment.GetEnvironmentVariable("OTEL_EXPORTER_OTLP_METRICS_ENDPOINT") ?? $"{endpoint.TrimEnd('/')}/v1/metrics");

    var env = Environment.GetEnvironmentVariable("DEPLOYMENT_ENV") ?? "poc";
    var version = Environment.GetEnvironmentVariable("SERVICE_VERSION") ?? "1.0.0";
    // Azure App Service sets WEBSITE_SITE_NAME / WEBSITE_INSTANCE_ID / REGION_NAME. Surface them as resource attributes.
    var siteName = Environment.GetEnvironmentVariable("WEBSITE_SITE_NAME") ?? Environment.MachineName;

    builder.Services.AddOpenTelemetry()
        .ConfigureResource(r => r
            .AddService(serviceName, serviceVersion: version)
            .AddAttributes(new Dictionary<string, object>
            {
                ["deployment.environment"] = env,
                ["deployment.environment.name"] = env,   // newer semantic-convention name; harmless to send both
                ["cloud.provider"] = "azure",
                ["cloud.platform"] = "azure_app_service",
                ["cloud.region"] = Environment.GetEnvironmentVariable("REGION_NAME") ?? "unknown",
                ["azure.app_service.site"] = siteName,
                ["service.instance.id"] = Environment.GetEnvironmentVariable("WEBSITE_INSTANCE_ID") ?? Environment.MachineName,
            }))
        .WithTracing(t => t
            .AddAspNetCoreInstrumentation(o => o.Filter = ctx => !ctx.Request.Path.StartsWithSegments("/health"))
            .AddHttpClientInstrumentation()
            .AddSource(ActivitySourceName)
            .AddOtlpExporter(o =>
            {
                o.Endpoint = tracesUri;
                o.Protocol = OpenTelemetry.Exporter.OtlpExportProtocol.HttpProtobuf;
            }))
        .WithMetrics(m => m
            .AddAspNetCoreInstrumentation()
            .AddHttpClientInstrumentation()
            .AddRuntimeInstrumentation()
            .AddOtlpExporter((o, reader) =>
            {
                o.Endpoint = metricsUri;
                o.Protocol = OpenTelemetry.Exporter.OtlpExportProtocol.HttpProtobuf;
                reader.PeriodicExportingMetricReaderOptions.ExportIntervalMilliseconds = 30_000;
            }));
}

builder.Services.AddHttpClient("self");

var app = builder.Build();

app.MapGet("/", () => Results.Ok(new
{
    app = "aas-truewatch-demo",
    apmMode = mode,
    service = serviceName,
    endpoints = new[] { "/health", "/api/info", "/api/orders/{id}", "/api/checkout", "/api/slow?ms=1500", "/api/error", "/api/load?n=20" }
}));

app.MapGet("/health", () => Results.Ok("ok"));

// Shows what the runtime sees. Handy to confirm App Settings reached the process and the profiler attached.
app.MapGet("/api/info", () =>
{
    string? Get(string k) => Environment.GetEnvironmentVariable(k);
    return Results.Ok(new
    {
        apmMode = mode,
        runtime = System.Runtime.InteropServices.RuntimeInformation.FrameworkDescription,
        os = System.Runtime.InteropServices.RuntimeInformation.OSDescription,
        aasSite = Get("WEBSITE_SITE_NAME"),
        aasInstance = Get("WEBSITE_INSTANCE_ID"),
        profilerAttached = Get("CORECLR_ENABLE_PROFILING") == "1" && !string.IsNullOrEmpty(Get("CORECLR_PROFILER")),
        // Only non-secret, non-sensitive diagnostics are returned.
        dd = new { service = Get("DD_SERVICE"), env = Get("DD_ENV"), version = Get("DD_VERSION"), agentUrl = Get("DD_TRACE_AGENT_URL") },
        otel = new { service = Get("OTEL_SERVICE_NAME"), endpoint = Get("OTEL_EXPORTER_OTLP_ENDPOINT") },
    });
});

// Business operation with a custom span and tags.
app.MapGet("/api/orders/{id:int}", async (int id, ActivitySource src, ILogger<Program> log) =>
{
    using var span = src.StartActivity("order.lookup");
    span?.SetTag("order.id", id);
    span?.SetTag("order.channel", "web");

    await Task.Delay(Random.Shared.Next(20, 80));   // pretend DB call
    using (var db = src.StartActivity("order.db.query", ActivityKind.Client))
    {
        db?.SetTag("db.system", "sqlserver");
        db?.SetTag("db.statement", "SELECT * FROM Orders WHERE Id = @id");
        await Task.Delay(Random.Shared.Next(10, 60));
    }

    log.LogInformation("Order {OrderId} fetched", id);
    return Results.Ok(new { id, status = "SHIPPED", total = 120.50m + id });
});

// Multi-span trace: this endpoint calls /api/orders/{id} twice over HTTP, so you get a distributed trace
// (client span -> server span) inside one service. Point DOWNSTREAM_URL at another service to make it cross-service.
app.MapGet("/api/checkout", async (HttpContext ctx, IHttpClientFactory f, ActivitySource src) =>
{
    using var span = src.StartActivity("checkout.process");
    var baseUrl = Environment.GetEnvironmentVariable("DOWNSTREAM_URL")
                  ?? $"{ctx.Request.Scheme}://{ctx.Request.Host}";
    var http = f.CreateClient("self");

    var r1 = await http.GetStringAsync($"{baseUrl}/api/orders/1");
    var r2 = await http.GetStringAsync($"{baseUrl}/api/orders/2");
    span?.SetTag("checkout.items", 2);
    return Results.Ok(new { ok = true, lines = new[] { r1.Length, r2.Length } });
});

app.MapGet("/api/slow", async (int? ms) =>
{
    var delay = Math.Clamp(ms ?? 1500, 0, 30_000);
    await Task.Delay(delay);
    return Results.Ok(new { sleptMs = delay });
});

// Produces an error trace with exception details.
app.MapGet("/api/error", (ActivitySource src) =>
{
    using var span = src.StartActivity("payment.charge");
    try
    {
        throw new InvalidOperationException("Payment gateway timeout (simulated)");
    }
    catch (Exception ex)
    {
        span?.SetStatus(ActivityStatusCode.Error, ex.Message);
        span?.AddEvent(new ActivityEvent("exception", tags: new ActivityTagsCollection
        {
            ["exception.type"] = ex.GetType().FullName,
            ["exception.message"] = ex.Message,
            ["exception.stacktrace"] = ex.ToString(),
        }));
        throw; // let ASP.NET Core return 500 so the server span is flagged as an error too
    }
});

// Quick traffic generator for POCs: hits the app a few times so traces show up without external tooling.
app.MapGet("/api/load", async (int? n, HttpContext ctx, IHttpClientFactory f) =>
{
    var count = Math.Clamp(n ?? 20, 1, 200);
    var http = f.CreateClient("self");
    var baseUrl = $"{ctx.Request.Scheme}://{ctx.Request.Host}";
    var paths = new[] { "/api/orders/7", "/api/checkout", "/api/slow?ms=300", "/api/error" };
    var codes = new Dictionary<int, int>();
    for (var i = 0; i < count; i++)
    {
        var resp = await http.GetAsync(baseUrl + paths[i % paths.Length]);
        codes[(int)resp.StatusCode] = codes.GetValueOrDefault((int)resp.StatusCode) + 1;
    }
    return Results.Ok(new { requests = count, statusCodes = codes });
});

app.Run();
