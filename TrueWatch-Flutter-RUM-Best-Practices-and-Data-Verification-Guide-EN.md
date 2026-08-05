# TrueWatch Flutter RUM Integration Best Practices and Data Verification Guide

This guide is intended for development teams integrating TrueWatch Real User Monitoring (RUM) into Flutter applications on both Android and iOS. It describes the collection switches, activation conditions, and common verification methods for each type of monitoring data. The interfaces and fields described here follow the TrueWatch official documentation as the authoritative source; every technical conclusion in this guide can be traced back to the corresponding section of the official documentation (see the Appendix for links).

## 1. Overview

RUM data collection in Flutter applications follows the principle of **enabling each data type individually**, rather than turning everything on through a single master switch. Apart from a few baseline capabilities, most collection items are disabled by default and must be configured explicitly during initialization. Keeping this in mind helps set correct expectations: when a certain type of data is missing in the console, it is usually due to one of four situations — the corresponding collection switch is not enabled, the application has not triggered that type of event, the data is still being reported, or the query condition in the dashboard does not match the field semantics used on mobile. Section 6 provides a troubleshooting sequence based on these situations.

## 2. Initialization Model

Flutter integration consists of two layers, both of which must be configured correctly for data to be collected completely.

The **Dart layer** handles application-side initialization and collection configuration, in a fixed order: first `sdkConfig` to configure the reporting endpoint and authentication, then `setConfig` to configure the RUM collection switches; if Session Replay is enabled, call `FTSessionReplayManager().setConfig` after the RUM configuration; finally register the error hooks (`FlutterError.onError` and `runZonedGuarded`).

The **native layer** handles launch instrumentation and low-level capabilities such as crash and performance monitoring. It comprises the build-time bytecode instrumentation component (which injects a launch listener into `Application.onCreate`) and a custom Application base class. This layer determines whether capabilities such as app launch performance and native crash reporting take effect; see Section 5.

The Dart-layer initialization skeleton is as follows:

```dart
Future<void> main() async {
  runZonedGuarded(() async {
    WidgetsFlutterBinding.ensureInitialized();

    await FTMobileFlutter.sdkConfig(
      datawayUrl: datawayUrl,
      cliToken: cliToken,
      serviceName: 'your-service',
      env: 'production',
      debug: kDebugMode,
    );

    await FTRUMManager().setConfig(
      androidAppId: androidAppId,
      iOSAppId: iOSAppId,
      sampleRate: 1.0,
      // See Sections 3 and 4 for the individual collection switches
    );

    FlutterError.onError = FTRUMManager().addFlutterError;
    runApp(const YourApp());
  }, (error, stack) => FTRUMManager().addError(error, stack));
}
```

## 3. Collection Switches and Data Types

### 3.1 Collection Capability Overview

The table below summarizes the collection switch, default state, and activation condition for each data type. **Pay particular attention to the "Default" column: apart from baseline capabilities such as views and errors, most switches are disabled by default, and no data is collected unless they are explicitly enabled.**

| Data type | Collection switch | Default | Activation condition |
| --- | --- | --- | --- |
| View | Manual `starView` or `FTRouteObserver` | — | Page navigation or dwell time |
| View loading time (loading_time) | `createView(name, duration)` | Not generated | Must be called before `starView` |
| View performance (fps / cpu / memory) | `deviceMetricsMonitorType` | Off | Switch enabled and render frames present |
| Battery (battery_current_avg) | `deviceMetricsMonitorType` (battery bit) | Off | Switch enabled; depends on device battery data |
| Resource | `enableUserResource` | Off | Dart HTTP requests present |
| Action | Manual `startAction` | — | Explicit instrumentation |
| Error (Dart) | `FlutterError.onError` + `runZonedGuarded` | — | Uncaught errors present |
| Crash (native) | `enableTrackNativeCrash` | Off | Native crash occurs; reported on next launch |
| ANR | `enableTrackNativeAppANR` | Off | Main thread frozen beyond threshold |
| Jank (long_task) | `enableLongTask` / `enableNativeAppUIBlock` | Off | Main thread or Isolate blocked beyond threshold |
| App launch (launch_cold / launch_hot) | `enableNativeUserAction` + custom Application | Off | See 3.7 |
| Session Replay | Separate component, see Section 4 | — | See Section 4 |

In a **pure Flutter application** (an application whose UI is built entirely with Flutter, as opposed to a hybrid application in which Flutter is embedded into an existing native project via add-to-app, with native and Flutter UI coexisting), it is recommended to keep `enableNativeUserView` and `enableNativeUserResource` disabled: the native layer cannot observe Flutter-rendered widgets or Dart-issued HTTP requests, so enabling them produces no meaningful data. Conversely, in a hybrid application, where genuine native screens and native network requests exist, these switches may be enabled as needed to collect the native portion.

### 3.2 View

There are two ways to collect views; choose one.

The first is automatic collection: configure `navigatorObservers: [FTRouteObserver()]` on `MaterialApp`, and the SDK opens and closes views automatically as routes are pushed and popped. This approach has the lowest integration cost, but view names are taken from route names; an unnamed route appears as `MaterialPageRoute<dynamic>`, and bottom-tab switching based on `IndexedStack` is not a route change and is therefore not recognized as a distinct view.

The second is manual collection: call `FTRUMManager().starView('<view name>')` and `stopView()` yourself. This approach yields readable, controllable view names, but you must maintain the symmetry of the view lifecycle — in particular, when returning from a pushed page, the underlying view should be reopened; otherwise there will be an interval with no active view.

Recommendation: if only basic functionality and minimal integration are needed, use automatic collection; if readable view names are required (for example, naming views per business page), use manual collection and accept the associated lifecycle maintenance cost.

> **Do not mix the two approaches.** If `FTRouteObserver` automatic collection is already attached, do not also call `starView` manually for the same screens — both drive the "current view", so a screen may be opened twice, producing duplicate or inconsistent view records. Pick one approach and apply it consistently.

> The method name is `starView` (spelled without a "t"), not `startView`.

The **view loading time (loading_time)** field is generated only when `createView(viewName, duration)` is called, and only when that call precedes `starView`; automatic route collection does not compute this metric. It is therefore a developer-instrumented metric, suitable for pages with a genuine asynchronous loading process (measuring the time from entry to content readiness), and need not be collected for pages that render instantly.

### 3.3 View Performance Metrics (fps / cpu / memory / battery)

The metrics `fps_avg`, `cpu_tick_count`, and the memory-related fields are controlled by the dedicated switch `deviceMetricsMonitorType`, which is disabled by default and has no dependency on `enableNativeUserView`. The switch value is a bitmask; the available options are `battery`, `memory`, `cpu`, `fps`, and `all`, and the corresponding `.value` is passed when configuring:

```dart
await FTRUMManager().setConfig(
  // ...
  deviceMetricsMonitorType: DeviceMetricsMonitorType.all.value,
);
```

When this switch is not enabled, the frame-rate and CPU charts in the analysis dashboard show no data, which is expected. Frame rate is sampled in software and can be collected in a simulator environment as well.

The battery current metric `battery_current_avg` depends on the device's battery information interface. In some simulator and emulator environments, valid values will most likely not be available, so verification should be performed on a physical device.

### 3.4 Resource

When `enableUserResource: true` is set, the SDK automatically collects HTTP requests issued on the Dart side as resource data. A pure Flutter application should keep `enableNativeUserResource: false`.

Note the semantics of the resource type field: on mobile (Flutter, Android, iOS), the values of `resource_type` are `native`, `image`, `media`, `font`, `css`, and `js` — the Web-side values `xhr`, `fetch`, and `network` are not used. If a dashboard query filters resource types using Web semantics, mobile resource data — although collected — will be filtered out and not displayed. This is a query-semantics issue, not a collection gap.

The resource phase-timing fields (`resource_dns`, `resource_tcp`, `resource_ssl`, `resource_ttfb`, `resource_trans`, `resource_first_byte`) are not implemented on Flutter, and the official documentation marks these fields with strikethrough. This is a limitation of the Flutter platform itself: resource collection in Flutter occurs at the Dart layer, intercepting `dart:io`'s `HttpClient` via `HttpOverrides`, and the `dart:io` network interface exposes only the overall boundaries of the request and response — it does not provide timing points for connection sub-phases such as DNS resolution, TCP connection, TLS handshake, and first byte. The native side can provide these phase timings because its collection is based on iOS's `URLSessionTaskMetrics` and Android's OkHttp `EventListener`, which expose per-phase timing; the Dart network layer has no equivalent capability, so these fields cannot be collected on Flutter.

### 3.5 Action

Flutter renders the entire UI onto a single native rendering surface, and individual widgets do not correspond to distinct native views (such as a UIButton or an Android View). Automatic action collection at the native layer relies on hooking click events on the native view hierarchy; in Flutter, the native layer only observes a single canvas that carries the entire UI, and cannot identify taps on individual widgets. Therefore, taps on pure Flutter components cannot be collected automatically by the native layer and must be instrumented explicitly at the Dart layer:

```dart
FTRUMManager().startAction('submit_order', 'tap', property: {'order_id': id});
```

### 3.6 Error and Crash

Dart-layer errors are reported through `FlutterError.onError = FTRUMManager().addFlutterError` (framework build and layout errors) and, via `runZonedGuarded`, through `FTRUMManager().addError` (uncaught asynchronous errors). Once caught, such errors do not crash the application; they are reported only as error events.

Native crashes require `enableTrackNativeCrash`. Two points warrant special attention. First, a genuine native crash must originate in the native layer; an error thrown at the Dart layer, once caught by the error hooks, does not constitute a crash. Second, native crashes use a mechanism of writing to disk and reporting on the next launch, which introduces a delay. If the application is not restarted after a crash, or if reporting has not yet completed, the crash will not appear in the console immediately — this is normal.

Application Not Responding (ANR) requires `enableTrackNativeAppANR`. An ANR refers to the main thread being unresponsive for a certain duration and differs from a crash; if it is a timed freeze that recovers when the time elapses, the process is usually not terminated and no crash is produced.

### 3.7 App Launch Performance (launch_cold / launch_hot)

Collection of app launch performance depends on two conditions simultaneously: enabling `enableNativeUserAction`, and correctly configuring and registering a custom Application in the manifest (see Section 5).

Note in particular that `enableNativeUserAction` has a dual role: it controls the collection of native user actions and is also a prerequisite for reporting app launch performance. Therefore, even if an application does not need native action collection, this switch must still be set to `true` whenever app launch performance is to be collected.

The choice of base class for the custom Application depends on the Flutter framework version. Build-time launch instrumentation is injected based on a match against the direct base class of the custom Application; on newer Flutter versions (approximately from 3.29.2 onward), `io.flutter.app.FlutterApplication` has become a deprecated, empty class into which the instrumentation cannot be injected, which causes cold-start performance (launch_cold) to be silently missing. Therefore, on these versions, the custom Application should extend `android.app.Application` (Flutter embedding v2 does not require extending FlutterApplication) to ensure that launch instrumentation takes effect.

**Technical first frame vs. user-perceived startup.** `launch_cold` measures the time from process / `Application.onCreate` to the **first frame**, which is usually just the splash screen — it reflects framework and native bring-up and does **not** include the interval from the first frame until the first screen is actually usable, i.e., the time the user waits on a splash or loading page while various initializations (network requests, third-party SDKs, first-screen data) complete. That interval is what correlates most with perceived latency and startup complaints. To measure this user-perceived / time-to-interactive startup, use a **custom metric** rather than `launch_cold`: record a start timestamp as early as possible (for example, at the entry of `main()`), and when the first interactive screen is ready, compute the elapsed time and record it as that view's `loading_time` via `createView(viewName, duration)` (called before `starView`), or report it via `addAction` carrying the duration. The two metrics serve different purposes — `launch_cold` for the framework's first frame, `loading_time` for the user-perceived wait — and are best collected together. For both to be reliable, initialize RUM as early as possible (see the launch-metric troubleshooting in §6).

Example (with manual view tracking):

```dart
// Record the startup start point as early as possible (entry of main(), or earlier)
final _sw = Stopwatch()..start();

// When the first interactive screen is ready (e.g., first-screen data loaded, Home usable):
final durationNs = _sw.elapsedMicroseconds * 1000; // duration is in nanoseconds
FTRUMManager().createView('Home', durationNs);      // must be called before starView
FTRUMManager().starView('Home');
```

Constraints (otherwise it has no effect): `createView` works only with **manual `starView` tracking**; it does not take effect with the automatic `FTRouteObserver` route mode (in that case, report the duration via `addAction` instead). `duration` is in **nanoseconds**, and must be called **before** `starView`. You can then aggregate the metric by view name in the workspace, e.g. `R::view:(avg(\`loading_time\`)) { \`view_name\` = 'Home' }`.

If the app uses `FTRouteObserver` automatic routing (where `createView` is unavailable and manual `starView` should not be added, as it would conflict with automatic collection), record user-perceived startup with a **custom Action** instead — report the measured duration as an action property, without interfering with automatic view collection:

```dart
// Record the startup start point as early as possible (entry of main())
final _sw = Stopwatch()..start();

// When the first interactive screen is ready:
final durationMs = _sw.elapsedMilliseconds; // reported as a custom property; keep the unit consistent when aggregating
FTRUMManager().addAction(
  'app_time_to_interactive', // custom action name
  'launch',                  // custom action type (distinct from native launch_cold / launch_hot)
  property: {'duration_ms': durationMs},
);
```

Then aggregate by that custom property in the workspace (confirm the exact property field name from the reported data). This approach only appends an action to the "current view"; it does not alter the view lifecycle and coexists with `FTRouteObserver` without conflict.

### 3.8 Jank (long_task)

Jank data corresponds to `long_task` records and is controlled by two independent switches, both disabled by default: `enableLongTask` detects blocking of the Flutter Dart main Isolate (with the threshold configured by `dartLongTaskThreshold`, default 100 ms); `enableNativeAppUIBlock` detects blocking of the native main thread (with the threshold configured by `nativeUiBlockDurationMS`, default 1000 ms on Android and 250 ms on iOS). Data produced by either switch belongs to `long_task`.

Jank collection is an optional capability, suitable for investigating UI stalls, monitoring performance regressions across releases, and providing early warning before a stall escalates into an unresponsive state. If there is no such need at present, it can be left disabled.

### 3.9 Session

One application process corresponds to one session. Both a cold start and a restart after a crash begin a new session. Therefore, the appearance of multiple sessions in the list usually results from multiple launches (for example, automatic launch after installation, manual opening, restart after a crash, or repeated cold-start testing) and is normal behavior.

## 4. Session Replay

Session Replay requires the two components `ft_mobile_agent_flutter` and `ft_session_replay_flutter`. The configuration order is: call `FTSessionReplayManager().setConfig(...)` after the RUM `setConfig`; wrap the widget tree to be recorded with `SessionReplayCapture`; and ensure that replay data can be associated with the RUM view context (via `FTRouteObserver` or manual `starView` / `stopView`). If the base SDK or RUM has not been initialized, the replay configuration will not cause the application to malfunction, but it will not produce uploadable replay data.

Privacy control is divided into three dimensions, each of which can be set to its own level: `touchPrivacy` (touch), `textAndInputPrivacy` (text and input), and `imagePrivacy` (images), combined according to compliance requirements.

Regarding view association, using the automatic route observer is the simplest to integrate and keeps the replay naturally continuous, but view names are taken from routes; if readable view names are required while keeping the replay continuous, manual view collection must be used, with the page-transition lifecycle maintained manually. The trade-off is the same as in 3.2.

## 5. Native Integration (Android)

Native integration requires attention to the following points.

The build plugin and dependency repository should use a consistent brand throughout; the dependency coordinates and the Maven repository address must match and must not be mixed across brands, otherwise dependencies cannot be resolved. The location of the repository declaration depends on the Gradle project structure; in the newer structure it is declared under `pluginManagement` in `settings.gradle`.

The custom Application must be referenced through `android:name` on the `<application>` node of `AndroidManifest.xml`, for example `android:name=".YourApplication"`, otherwise it does not take effect. For the choice of its base class, see 3.7.

The build plugin performs build-time instrumentation; after any related configuration change, run `flutter clean` and reinstall to avoid an incremental build hitting the cache and leaving instrumentation incomplete.

## 6. Data Verification and Troubleshooting

When a certain type of data is missing in the console, it is recommended to troubleshoot in the following order; most issues are resolved within the first two steps.

First, check the collection switch: confirm that the switch corresponding to that data type is enabled (see the overview table in 3.1; note that most switches are disabled by default).

Second, check the activation condition: confirm that the application actually produced that type of event within the observation window. For example, jank requires the main thread to be blocked beyond the threshold, a crash requires an actual occurrence followed by reporting on the next launch, actions require explicit instrumentation, and battery metrics require a physical device.

Third, check the reporting path: confirm that the network is reachable, and check for man-in-the-middle interception of reporting requests by a corporate proxy (when certificate errors occur, the proxy can be temporarily disabled to verify); also account for reporting delay, and allow a few minutes before checking data such as crashes.

Fourth, check the dashboard query semantics: confirm that the dashboard query conditions have not applied Web-side field semantics that filter out mobile data. Typical cases include filtering resource types by `xhr` / `fetch` / `network` and requiring `view_referrer` to exist in crash-related charts. Such data is in fact collected and is merely not displayed due to the query conditions.

A targeted technique for app-launch metrics (launch_cold / launch_hot): compare the two. Both are produced by the same mechanism and the same switch, differing only in timing — launch_hot is generated when the app returns to the foreground (RUM is already initialized by then), whereas launch_cold is generated at the first frame of a cold start. If both are missing, troubleshoot via the switch / version / network / query semantics above. If only launch_cold is missing while launch_hot is present, RUM is almost certainly initializing too late and missing the cold-start reporting window — initialize RUM as early as possible, at the very start of `main()`, before other startup logic.

## 7. Appendix: Official Documentation Index

- RUM configuration: `real-user-monitoring/flutter/config-rum/`
- Data collection fields: `real-user-monitoring/flutter/app-data-collection/`
- Application access: `real-user-monitoring/flutter/app-access/`
- Session Replay: `real-user-monitoring/session-replay/mobile/flutter/`

> Conclusions regarding versions and compatibility are time-sensitive; for specific SDK versions, refer to the official changelog rather than fixed values in the text.
