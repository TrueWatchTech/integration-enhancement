# Observing Oracle Database with TrueWatch: Monitoring Practices on OCI

## Abstract

A database is a resource shared between applications and storage, and its performance problems are typically short-lived yet far-reaching. A slow application response does not necessarily originate in the database, and a performance degradation in the database may be caused by only a few sessions. Host-level metrics such as CPU and memory can only show that the database is under high load. They cannot explain the cause or source of that load.

Oracle advocates a time-centric analysis method: first establish where the database spends its time, then drill down layer by layer into wait events, sessions, and SQL. This article describes how to put this method into practice with TrueWatch. The solution requires no components to be installed on the database host. Cloud platform metrics and in-database metrics flow into the same workspace through two pipelines and are analyzed together on a unified timeline.

Using an Oracle database deployed on Oracle Cloud Infrastructure (OCI) as an example, this article walks through nine typical scenarios that demonstrate the analysis method, covering issues such as CPU saturation, application-side resource bottlenecks, row lock blocking, and inefficient execution plans. These scenarios are examples only. The metrics, active sessions, SQL, and logs collected by TrueWatch can all be queried flexibly with DQL, and the dashboards, monitors, and collection items can all be extended to meet a team's business needs.

![Image placeholder: dashboard-overview.png](images/dashboard-overview.png)<br>
*Figure 1. Oracle database observability dashboard in TrueWatch*

---

## 1. Background: Observability Requirements and Analysis Methodology for Oracle Database

### 1.1 Core Observability Dimensions

A complete database observability system should cover the following dimensions:

| Dimension | Focus | Example Key Metrics |
|---|---|---|
| Load | Overall load level of the database | DB Time, DB CPU, Average Active Sessions (AAS) |
| Wait | Composition and distribution of DB Time | Active sessions by wait class |
| SQL | Statements with the highest resource consumption | Top SQL, execution plans, hard parse count, logical reads |
| Concurrency and Blocking | Blocking relationships and resource contention between sessions | Blocked sessions, latch contention |
| Connections | Whether the number of sessions remains within a manageable range | Session count, session limit usage |
| Writes | Source and type of write pressure | Redo generation, commit count |
| Capacity | Storage usage level and growth trend | Tablespace and recovery area usage |
| Security | Whether abnormal access behavior exists | Audit events such as failed logins |

### 1.2 Time-Centric Analysis Method

Oracle uses **DB Time** to measure the total workload of a database. According to the Oracle definition, DB Time is the sum of CPU time and wait time of all non-idle foreground sessions. Dividing the DB Time of a period by the actual duration of that period yields the **Average Active Sessions (AAS)**, which represents how many sessions, on average, were using CPU or waiting during that period (see the Oracle documentation [Measuring Database Performance](https://docs.oracle.com/en/database/oracle/oracle-database/26/tgdba/measuring-database-performance.html) and [Monitoring User Activity](https://docs.oracle.com/en/database/oracle/oracle-database/26/tdppt/monitoring-user-activity.html)).

On this basis, Oracle groups waits into several **wait classes** ([Classes of Wait Events](https://docs.oracle.com/en/database/oracle/oracle-database/26/refrn/classes-of-wait-events.html)). The main classes covered in this article are as follows:

| Wait Class | Meaning |
|---|---|
| CPU | The session is executing on a CPU |
| Scheduler | Waits related to Resource Manager, for example sessions queuing for CPU allocation |
| Application | Waits caused by application code, for example row locks |
| Concurrency | Contention for internal database resources, for example latches |
| Commit | Waiting for the redo write to complete after a commit (`log file sync`) |
| User I/O / System I/O | I/O waits of user sessions or background processes |
| Idle | The session is idle, waiting for the next request from the client |

Stacking active sessions by wait class makes it easy to see whether the database spends its time mainly on computation, CPU queuing, lock waits, or I/O waits. This is the starting point of all the analysis in this article.

### 1.3 General Analysis Principles

**Locate the layer first, then drill down.** When facing feedback such as "the system is responding slowly", first determine whether the problem lies in the application layer, the database layer, or the infrastructure layer, and then analyze in depth within that layer. Focusing too early on individual SQL statements can easily send the investigation in the wrong direction.

**Cross-layer correlation.** Only when the metrics of the application host, the database host, and the database itself are placed on the same timeline can the order in which each metric changed be identified, which in turn makes it possible to distinguish causes from effects.

The demo environment in this article is an Oracle Base Database Service on OCI, running Oracle AI Database 26ai Standard Edition 2.

---

## 2. TrueWatch Solution Design

### 2.1 Design Principles

1. **Zero installation on the database host.** In-database data is collected remotely by DataKit deployed on an application host, and cloud platform data is obtained through the OCI API. Note that "zero installation" applies only to the database host. A host is still required in the environment to run DataKit.
2. **Dual-pipeline collection with complementary strengths.** The cloud platform pipeline provides resources and metrics from the OCI perspective, while the in-database pipeline provides information that only the database itself can supply, such as active sessions, wait events, and SQL.
3. **Unified timeline.** Data from both pipelines flows into the same workspace and is presented in correlation on the same dashboard, with per-database drill-down available on the Databases page.

### 2.2 Relationship with Native OCI Capabilities

OCI itself provides database monitoring capabilities at several levels:

- **OCI Monitoring** automatically provides metrics in the `oci_database` and `oci_database_cluster` namespaces for Base Database Service, covering CPU, storage, sessions, execution counts, and more. CPU and session metrics are collected at a 5-minute interval ([Available Metrics](https://docs.oracle.com/en/cloud/paas/base-database/available-metrics/index.html)).
- **Database Management** offers two management options, Basic and Full, and the Full option is a paid service. For Standard Edition, the Full option does not include features such as Performance Hub and AWR Explorer ([Database Management](https://docs.oracle.com/en-us/iaas/database-management/doc/enable-database-management-oracle-cloud-databases.html)).
- **Ops Insights** focuses on capacity planning and SQL trend analysis ([Ops Insights](https://docs.oracle.com/en-us/iaas/operations-insights/doc/operations-insights.html)).

TrueWatch complements these capabilities. This solution directly reuses the cloud platform metrics already provided by OCI Monitoring and adds value in the following three areas:

1. **A fine-grained view inside the database.** DataKit collects an active session snapshot every 10 seconds, including wait events, blocking relationships, and obfuscated SQL, and also collects SQL statistics and execution plans. All screenshots in this article come from a Standard Edition 2 environment.
2. **Cross-layer correlation.** Metrics from application hosts, cloud platform resources, and the database are presented on the same dashboard and the same timeline, which makes it easier to locate the layer first and then drill down.
3. **A unified platform covering the full stack.** TrueWatch is a one-stop observability platform for cloud, cloud native, applications, and business. It processes metrics, logs, and traces in one place and supports more than 500 technology stacks ([Product Introduction](https://docs.truewatch.com/product-introduction/), [Customer Value](https://docs.truewatch.com/product-introduction/customer-value/)). Oracle databases can be observed in the same platform together with applications, middleware, and resources in other clouds.

In addition, TrueWatch is billed by workspace and data volume, not by the number of database hosts ([Billing](https://docs.truewatch.com/billing-method/)). TOBY AI, the AI capability built into the platform, can provide optimization suggestions directly on the database query pages (see Section 2.4).

### 2.3 Overall Architecture

![Image placeholder: architecture.png](images/architecture.png)<br>
*Figure 2. Collection architecture*

| Pipeline | Collection Method | Data Written to TrueWatch |
|---|---|---|
| Cloud platform pipeline | A collection script in Automata calls the OCI API with a read-only API key, running every 5 minutes | OCI resource objects (compute instances, DB Systems, databases) and OCI Monitoring metrics |
| In-database pipeline | DataKit on the application host connects to the database remotely as a common user | Database metrics, active session snapshots, SQL statistics, execution plans, slow queries, and custom query results |

### 2.4 Core Components

#### DataKit Oracle Collector

- **Role**: Collects information that only the database itself can provide.
- **Data Collected**: Metrics for processes, tablespaces, the system, wait events, locked sessions, and more. When Database Monitoring (DBM) is enabled, SQL statistics, active sessions, and execution plans are also collected. Slow queries are reported as logs. Custom queries can be added through `custom_queries`, and this example uses that feature to count failed login events in Unified Auditing.
- **Where to View**: Sections D–J of the dashboard, and the built-in Infrastructure › Databases page.
- **Official Documentation**: [Oracle Integration](https://docs.truewatch.com/integrations/oracle/), [Database Collection Configuration](https://docs.truewatch.com/infrastructure/database-collect/).

#### Automata

- **Role**: Brings cloud platform resources and metrics into TrueWatch.
- **Overview**: Automata is the DataFlux Func managed by TrueWatch, a Python-based platform for script development, management, and execution ([DataFlux Func](https://docs.truewatch.com/dataflux-func/), [Automata](https://docs.truewatch.com/dataflux-func/automata/)). The TrueWatch script market provides ready-made collection scripts for mainstream cloud platforms such as Alibaba Cloud, AWS, Azure, and Google Cloud ([Cloud Sync Scripts](https://docs.truewatch.com/dataflux-func/script-markets/script-market-integration/)). For OCI, this article provides an Automata collection script based on the native OCI API. The script has been verified in the demo environment and can be deployed directly (see Appendix B).
- **Data Collected**: Three types of objects (compute instances, DB Systems, and databases), plus the compute instance and database metrics in OCI Monitoring. The script adds object attributes such as name and shape to the corresponding metrics.
- **Where to View**: Sections A–D and Section H of the dashboard.

#### Studio Dashboard and Databases Page

- **Dashboard**: Provides the global and cross-layer view. The dashboard in this example is divided into ten sections and consolidates the data from both pipelines ([Dashboards](https://docs.truewatch.com/scene/dashboard/)). All charts are based on DQL queries ([DQL](https://docs.truewatch.com/dql/)) and can be modified or extended as needed.
- **Databases page**: This is the built-in Infrastructure › Databases page, which provides drill-down analysis for a single database ([Database Explorer](https://docs.truewatch.com/infrastructure/database-explorer/)). The instance details page contains tabs such as Overview, Queries, Sessions, Metrics, and Logs. The Sessions tab shows session details and blocking relationships by snapshot, and the Queries tab shows SQL performance trends and sampled records, and provides optimization suggestions through TOBY AI ([TOBY AI](https://docs.truewatch.com/ai/)). In addition, the Databases module provides a standalone [Query Analysis](https://docs.truewatch.com/infrastructure/database-query-analysis/) entry for analyzing SQL across instances, and its details side panel includes the execution plan.
- **Monitors**: The query behind any chart can be configured as a monitor, and combined with alert policies to notify the relevant personnel ([Monitors](https://docs.truewatch.com/monitoring/monitor/)).

![Image placeholder: databases-overview.png](images/databases-overview.png)<br>
*Figure 3. Databases page*

### 2.5 Collection Matrix

The following table summarizes the data source and main collected content for each observability dimension. For the corresponding dashboard sections of each dimension, see Section 3.0.

| Observability Dimension | Data Source | Main Data Collected |
|---|---|---|
| Resource assets | Automata (OCI API) | Inventory and attributes of compute instances, DB Systems, and databases |
| Application host resources | Automata (OCI Monitoring) | CPU, memory, load, disk, and network of application hosts |
| Database host resources | Automata (OCI Monitoring) | CPU, memory, load, and file systems of database hosts |
| Load and waits | DataKit; OCI Monitoring | Database CPU, sessions, AAS, DB Time and DB CPU, and active session snapshots by wait class |
| SQL and execution | DataKit; OCI Monitoring | Transactions, executions and hard parses, commits, redo, logical reads, plus SQL statistics, execution plans, and slow queries |
| Cache and memory | DataKit | Cache hit ratio, PGA |
| Concurrency, blocking, and connections | DataKit | Blocked sessions, latches, session count, and session limit usage |
| Capacity | DataKit; OCI Monitoring | Storage, tablespace, and recovery area usage |
| Security audit | DataKit (custom queries) | Unified Auditing events |

### 2.6 Deployment Essentials

1. **Database side**: Create a monitoring user and grant privileges. To observe the entire CDB and all its PDBs, use a common user and, as described in the official documentation, grant `CONTAINER_DATA=ALL` and query privileges on the related views ([Oracle Integration](https://docs.truewatch.com/integrations/oracle/)).
2. **DataKit**: Install it on a host that can reach the database listener port, and enable the Oracle collector. To collect active sessions, SQL statistics, and execution plans, enable `[inputs.oracle.dbm]`. To collect slow queries, set `slow_query_time`. To collect custom metrics such as audit data, configure `custom_queries` ([Database Collection Configuration](https://docs.truewatch.com/infrastructure/database-collect/)).
3. **Automata**: Create a read-only user, an API key, and a read policy in OCI, then deploy the script provided in Appendix B in Automata and configure the environment variables and scheduled tasks ([Automata](https://docs.truewatch.com/dataflux-func/automata/)).
4. **Dashboard**: Import the dashboard JSON provided in Appendix B.

---

## 3. Database Issue Analysis: Typical Scenarios

### 3.0 Dashboard Section Layout

| Section | Name | Content |
|---|---|---|
| A | Asset Inventory | Inventory of compute instances, DB Systems, and databases |
| B | Application Host Resources | CPU, memory, load, disk, and network of application hosts |
| C | DB System Host Resources | CPU, memory, load, and file systems of database hosts |
| D | Database Load | Database CPU, sessions, AAS, DB Time and DB CPU, wait classes |
| E | SQL & Execution | Transactions, executions and hard parses, commits, redo, logical reads, Top SQL, slow SQL |
| F | Cache & Memory | Cache hit ratio, PGA |
| G | Concurrency & Contention | Blocked sessions, latches, session count, session limit usage |
| H | Storage & Capacity | Storage, tablespaces, recovery area |
| I | Security & Audit | Unified Auditing events, alert log errors |
| J | Cross-Layer Timeline | Cross-layer comparison of key metrics from application hosts and the database |

**Recommended Analysis Sequence**

When analyzing database issues, we recommend narrowing down layer by layer along the path of "overall load, wait attribution, object drill-down":

1. Use Section D to assess the overall load level of the database and the composition of DB Time between CPU and the various wait classes.
2. Based on the wait class with the largest share, move to the corresponding dashboard section for further analysis.
3. In the instance details on the Databases page, locate the specific session or SQL statement.

**Reading the Charts**

- Metrics from OCI Monitoring (the OCI charts in Sections B, C, D, and E, and the storage charts in Section H) are sampled at a 5-minute interval, so their changes usually lag the in-database metrics collected by DataKit by several minutes. The trends of the two types of data are consistent and can corroborate each other.
- When reviewing an event retrospectively, we recommend setting the end of the time range at least 10 minutes after the event ends, so that the recovery process can be observed in full.
- In the rest of this article, charts are referenced in the form "section letter + dashboard chart name", for example D "DB Time vs DB CPU (Seconds per Second)".

All nine scenarios below were reproduced in the demo environment with a simulated workload. Each scenario is presented in four parts: symptoms, relevant charts, diagnosis, and recommended actions. Building on these, Section 3.10 provides a combined analysis of slow SQL.

### 3.1 Session Queuing Caused by CPU Saturation

**When responses slow down during periods of high concurrency, the root cause is often not an abnormal individual SQL statement but CPU saturation, which forces a large number of sessions into a queue.**

- **Symptoms**: The number of concurrent sessions increases significantly within a short time, and every session is running ordinary business SQL.
- **Relevant Charts**: J "Database Active Sessions by Wait Class", D "DB Time vs DB CPU (Seconds per Second)", and Section D as a whole.
- **Diagnosis**: The number of active sessions rises from the normal 1–2 to more than 30. The vast majority of them are in Scheduler class waits (`resmgr:cpu quantum`, that is, waiting for CPU scheduling), and only a few are actually executing on a CPU. DB Time is significantly higher than DB CPU, and the difference between the two is the time spent queuing. Database CPU utilization stays at around 90%.
- **Recommended Actions**: CPU utilization has an upper limit of 100%, while the number of queued sessions has no upper limit, so CPU utilization alone cannot measure the degree of saturation. It must be assessed together with AAS and wait classes. Possible remedies include limiting concurrency or peak shaving, optimizing high-frequency SQL to reduce CPU consumption, adjusting the Resource Manager plan, and adding CPU capacity.

![Image placeholder: c1-wait-class.png](images/c1-wait-class.png)<br>
*Figure 4. Wait class distribution under CPU saturation*

&nbsp;

![Image placeholder: c1-dbtime-vs-dbcpu.png](images/c1-dbtime-vs-dbcpu.png)<br>
*Figure 5. DB Time and DB CPU*

### 3.2 Cross-Layer Identification of Application-Side Resource Bottlenecks

**When application responses slow down while the database load falls at the same time, the bottleneck lies upstream of the database. A cross-layer comparison of the application host and the database can quickly narrow the investigation down to the application side.**

- **Symptoms**: The CPU, memory, or disk resources of the application host become a bottleneck, and the requests sent to the database decrease accordingly.
- **Relevant Charts**: Section B as a whole (application host resources) and Section D as a whole (database load).
- **Diagnosis**: In Section B, CPU, memory, system load, and disk writes rise together, and memory allocation stalls may occur. During the same period, database CPU, AAS, and DB Time in Section D all fall, while the number of connections stays unchanged. This indicates that the connections still exist but the request volume has dropped markedly.
- **Recommended Actions**: Focus the investigation on the processes, memory, and disk usage of the application host, instead of tuning the database.

![Image placeholder: c7-app-host-section.png](images/c7-app-host-section.png)<br>
*Figure 6. Application host resources*

&nbsp;

![Image placeholder: c7-database-load-section.png](images/c7-database-load-section.png)<br>
*Figure 7. Database load during the same period*

### 3.3 Row Lock Blocking and Locating the Blocker

**When a single session holds a row lock for a long time, every subsequent session that accesses the same data is blocked. TrueWatch can directly locate the blocker session and the SQL it is executing, and report how long the blocking has lasted.**

- **Symptoms**: A session updates several rows and neither commits nor rolls back, and other sessions that update the same rows are blocked.
- **Relevant Charts**: G "Blocked and Blocking Sessions by Container", J "Database Active Sessions by Wait Class", and the Sessions tab in the instance details on the Databases page.
- **Diagnosis**: In Section G, the number of blocked sessions (blocked) and the number of blocker sessions (blocking) appear together and remain stable, for example 3 and 1 respectively. In the wait class chart, the Application layer thickens markedly, corresponding to sessions waiting for row locks. The red Idle (Blocker) layer corresponds to the blocker itself. It is idle, which means the session holding the lock is not doing anything. A common cause is that the application did not commit the transaction promptly after acquiring the lock. In the Sessions tab, narrow the time range to the period in which the blocking occurred and turn on "Show Blocking Connections Only" to view the blocker (Root blocker) together with the SQL and wait time of each waiting session.
- **Recommended Actions**: Ask the application that owns the blocker session to commit or roll back the transaction, and terminate the session if necessary. For long-term governance, review the transaction boundaries of the application, and avoid time-consuming operations or waiting for external input while holding locks.

![Image placeholder: c8-blocking-sessions.png](images/c8-blocking-sessions.png)<br>
*Figure 8. Blocking sessions*

&nbsp;

![Image placeholder: c8-blocking-snapshot.png](images/c8-blocking-snapshot.png)<br>
*Figure 9. Blocking snapshot: one blocker and three waiting sessions*

&nbsp;

![Image placeholder: c8-wait-class-idle-blocker.png](images/c8-wait-class-idle-blocker.png)<br>
*Figure 10. The blocker in the wait class chart (Idle (Blocker))*

### 3.4 SQL Performance Degradation Caused by an Inefficient Execution Plan

**A single poorly written SQL statement can consume a large amount of database resources, and the execution plan directly reveals the cause.**

- **Symptoms**: A two-table join query, because of how it is written, has to scan a large amount of data on every execution.
- **Relevant Charts**: E "Top SQL by Elapsed Time", E "Slow SQL (Average Execution Above 1 Second)", E "Logical and Physical Reads per Second by Container", and the execution plan in the Query Analysis entry of the Databases module.
- **Diagnosis**: In Top SQL, the average elapsed time of this statement reaches the level of seconds, and a single execution performs more than a hundred thousand logical reads. The logical reads curve rises markedly while physical reads stay close to zero, which means the data is entirely cached in memory and the main cost is CPU consumption. The execution plan shows a nested loops join (NESTED LOOPS) in which the inner table is accessed by a full table scan. In other words, every time the outer (driving) table returns a row, the inner table is scanned in full.
- **Recommended Actions**: Rewrite the join condition, or create a suitable index for the filter condition. Alternatively, on the Queries tab in the instance details on the Databases page, use TOBY AI to obtain optimization suggestions.

![Image placeholder: c3-top-sql.png](images/c3-top-sql.png)<br>
*Figure 11. Top SQL*

&nbsp;

![Image placeholder: c3-execution-plan.png](images/c3-execution-plan.png)<br>
*Figure 12. Execution plan*

&nbsp;

![Image placeholder: c3-logical-reads.png](images/c3-logical-reads.png)<br>
*Figure 13. Logical and physical reads*

### 3.5 Hard Parse Surge Caused by Not Using Bind Variables

**When an application does not use bind variables, the database has to hard parse essentially identical SQL repeatedly, and a large amount of resources is consumed in the parsing phase.**

- **Symptoms**: The application concatenates parameter values directly into the SQL text, so every statement looks like a new statement to the database.
- **Relevant Charts**: E "Executions and Hard Parses per Second by Container", G "Latch Sleeps (Increase per 5 Minutes, Top 10)".
- **Diagnosis**: The hard parse count rises from close to zero to several hundred per second, and the sleeps of the `shared pool` latch increase significantly while other latches remain largely unchanged. The Oracle documentation states that more than 100 hard parses per second is a very high level and is usually accompanied by shared pool and library cache latch contention ([Instance Tuning Using Performance Views](https://docs.oracle.com/en/database/oracle/oracle-database/26/tgdba/instance-tuning-using-performance-views.html)).
- **Recommended Actions**: Switch to bind variables in the application. The Query Analysis entry of the Databases module groups similar SQL that differs only in literals into the same template, which helps trace the source of the problem statements.

![Image placeholder: c2-hard-parses.png](images/c2-hard-parses.png)<br>
*Figure 14. Executions and hard parses*

&nbsp;

![Image placeholder: c2-latch-sleeps.png](images/c2-latch-sleeps.png)<br>
*Figure 15. Latch contention*

### 3.6 Distinguishing the Load Profiles of Bulk Writes and High-Frequency Commits

**Both are write workloads, but the pressure of bulk writes concentrates on redo generation, whereas the pressure of row-by-row commits concentrates on commit frequency. Comparing the relevant charts makes it easy to tell them apart.**

- **Symptoms**: One batch job writes data in batches of 10,000 rows, while another program commits after every single row it writes.
- **Relevant Charts**: E "Redo Generated (Bytes/s) by Container", E "OCI · Block Changes (per second)", E "Commits and Rollbacks per Second by Container", and D "Active Sessions by Wait Class (10-Second Sampling)".
- **Diagnosis**: During the bulk write, redo generation jumps to tens of MB per second and the OCI block change count rises sharply in step, while the commit count remains essentially unchanged. During the row-by-row commits, the commit count jumps from about ten per second to more than two hundred, and a sustained Commit layer (`log file sync`) appears in the wait class chart.
- **Recommended Actions**: Schedule bulk write jobs for off-peak business hours and watch redo and archive space usage. Change row-by-row commits to commit once every N rows. The Oracle documentation likewise recommends batched commits when `log file sync` has a high wait count and a short wait time per wait ([Instance Tuning Using Performance Views](https://docs.oracle.com/en/database/oracle/oracle-database/26/tgdba/instance-tuning-using-performance-views.html)).

![Image placeholder: c4-redo.png](images/c4-redo.png)<br>
*Figure 16. Redo generation*

&nbsp;

![Image placeholder: c4-block-changes.png](images/c4-block-changes.png)<br>
*Figure 17. OCI block change count*

&nbsp;

![Image placeholder: c45-commits.png](images/c45-commits.png)<br>
*Figure 18. Commit count: bulk writes, row-by-row commits, and the business peak*

### 3.7 Connection Leaks and Session Limit Risk

**A session count that keeps growing in one direction is a typical sign of a connection leak. From the slope of the growth, the time at which the session limit will be exhausted can be estimated.**

- **Symptoms**: The application keeps establishing new connections and never releases them.
- **Relevant Charts**: G "Sessions by Container", G "Session Limit Usage (%)", D "OCI · Current Logons".
- **Diagnosis**: The session count of the PDB grows linearly, and the session limit usage rises accordingly. After the application restarts or the connection pool reclaims connections, the session count drops abruptly. OCI Current Logons follows the same trend, with a delay of only a few minutes.
- **Recommended Actions**: Check the connection pool configuration and the connection release logic of the application, and configure a monitor on session limit usage to give early warning.

![Image placeholder: c6-sessions.png](images/c6-sessions.png)<br>
*Figure 19. Session count*

&nbsp;

![Image placeholder: c6-session-limit.png](images/c6-session-limit.png)<br>
*Figure 20. Session limit usage*

### 3.8 Identifying Abnormal Logins with Unified Auditing

**Abnormal login behavior can be clearly identified through Unified Auditing events.**

- **Symptoms**: Multiple failed logins occur within a short time, for example repeated login attempts with a wrong user name.
- **Relevant Charts**: I "Unified Audit Events (per 5 Minutes)".
- **Diagnosis**: Among the sporadic routine audit events, a distinct `LOGON` / `FAILED` bar appears. The data in this chart comes from a DataKit custom query with a 5-minute statistics interval, so a bar can appear at most one interval later than the event that caused it.
- **Recommended Actions**: Trace the source using the client information in the audit records, and configure a monitor on the number of failed logins.

![Image placeholder: c9-audit-events.png](images/c9-audit-events.png)<br>
*Figure 21. Unified Auditing events*

### 3.9 Storage Capacity Growth Trend Analysis

**Storage space is a slowly changing metric, and its growth trend is more informative than its current value.**

- **Symptoms**: Business data keeps growing.
- **Relevant Charts**: H "Tablespace Usage (%) by Container", H "Recovery Area Filesystem /u03 (%, Last 7 Days)", and the storage charts in Section H.
- **Diagnosis**: Tablespace usage keeps rising, and the remaining time available can be estimated from the slope of the growth.
- **Recommended Actions**: Expand capacity in advance, or archive and clean up historical data, and configure a monitor on usage.

![Image placeholder: c10-capacity.png](images/c10-capacity.png)<br>
*Figure 22. Tablespace and recovery area*

### 3.10 Combined Analysis: Two Causes of Slow SQL

E "Slow SQL (Average Execution Above 1 Second)" lists SQL statements whose average execution time exceeds 1 second. By comparing the "elapsed time" and "CPU time" columns, slow SQL can be classified into the following two types:

- **Wait-bound**: The elapsed time is very long while the CPU time is close to zero. An example is the update statement waiting for a row lock in Section 3.3, whose average elapsed time is about 1,500 seconds while its CPU time is only 0.14 seconds. Such SQL has no defect of its own, and the right step is to locate the session that blocks it.
- **Compute-bound**: CPU time accounts for a high share and logical reads are high. An example is the inefficient query in Section 3.4. Such SQL needs to be optimized with the help of its execution plan.

The slow SQL list is suited to finding statements that are persistently slow. Statements that run very frequently and become slow only for a short time are better identified with active sessions and wait classes, as in the scenario described in Section 3.1.

![Image placeholder: slow-sql-table.png](images/slow-sql-table.png)<br>
*Figure 23. Slow SQL list*

---

## 4. Conclusion

Using an Oracle database on OCI as an example, this article has shown in full how to put the time-centric analysis method into practice with TrueWatch:

1. **Zero installation on the database host**: DataKit collects in-database data remotely, and Automata collects cloud platform data through the OCI API.
2. **Unified timeline**: Metrics from application hosts, cloud platform resources, and the database are presented in correlation on the same dashboard, which supports locating the layer first and then drilling down.
3. **From symptom to root cause**: Active sessions, wait classes, blocking relationships, SQL statistics, and execution plans work together to help the team go from the symptom of "high database load" to a clear understanding of where the problem comes from and what causes it.

The nine scenarios in this article are examples only. TrueWatch data can be queried flexibly with DQL. Dashboards, monitors, and DataKit custom queries can all be extended to fit business needs, and TOBY AI can help write queries, analyze anomalies, and optimize SQL. We recommend the following path for adoption: first deploy DataKit and import the dashboard to establish the in-database view, then connect the cloud platform pipeline as needed and configure monitors for key metrics.

---

## Appendix A: Dashboard Chart Index

| Section | Chart | Purpose | Related Scenarios |
|---|---|---|---|
| B | Entire section | Application host resources | 3.2 |
| D | DB Time vs DB CPU (Seconds per Second) | Load and queuing analysis | 3.1 |
| D | Active Sessions by Wait Class (10-Second Sampling) | DB Time composition analysis | 3.1, 3.3, 3.5, 3.6 |
| D | OCI · Current Logons | Session count from the cloud platform perspective | 3.7 |
| E | Executions and Hard Parses per Second by Container | Hard parse analysis | 3.5 |
| E | Commits and Rollbacks per Second by Container | Commit pattern analysis | 3.6 |
| E | Redo Generated (Bytes/s) by Container | Write volume analysis | 3.6 |
| E | Logical and Physical Reads per Second by Container | SQL resource consumption analysis | 3.4 |
| E | Top SQL by Elapsed Time | Identifying high-elapsed-time SQL | 3.4 |
| E | Slow SQL (Average Execution Above 1 Second) | Slow SQL classification | 3.10 |
| G | Blocked and Blocking Sessions by Container | Blocking analysis | 3.3 |
| G | Latch Sleeps (Increase per 5 Minutes, Top 10) | Latch contention analysis | 3.5 |
| G | Sessions by Container | Session count | 3.7 |
| G | Session Limit Usage (%) | Session limit usage | 3.7 |
| H | Tablespace Usage (%) by Container, etc. | Capacity analysis | 3.9 |
| I | Unified Audit Events (per 5 Minutes) | Audit events | 3.8 |
| J | Database Active Sessions by Wait Class, etc. | Cross-layer correlation | 3.1, 3.3 |

## Appendix B: Reference Implementation

This directory provides the following files for reference and reuse:

- [`assets/oci_collector.py`](assets/oci_collector.py): A script that collects OCI resources and metrics in Automata.
- [`assets/oracle-oci-dashboard.json`](assets/oracle-oci-dashboard.json): The dashboard used in this article.

The files above are reference implementations provided "as is". Before use, evaluate and test them in your own environment, and adjust the configuration to your actual situation.

## Appendix C: References

**Oracle Official Documentation**

- [Measuring Database Performance](https://docs.oracle.com/en/database/oracle/oracle-database/26/tgdba/measuring-database-performance.html)
- [Monitoring User Activity](https://docs.oracle.com/en/database/oracle/oracle-database/26/tdppt/monitoring-user-activity.html)
- [Classes of Wait Events](https://docs.oracle.com/en/database/oracle/oracle-database/26/refrn/classes-of-wait-events.html)
- [Instance Tuning Using Performance Views](https://docs.oracle.com/en/database/oracle/oracle-database/26/tgdba/instance-tuning-using-performance-views.html)
- [Base Database Service Available Metrics](https://docs.oracle.com/en/cloud/paas/base-database/available-metrics/index.html)

**TrueWatch Official Documentation**

- [Oracle Integration](https://docs.truewatch.com/integrations/oracle/)
- [Database Collection Configuration](https://docs.truewatch.com/infrastructure/database-collect/)
- [Database Explorer](https://docs.truewatch.com/infrastructure/database-explorer/)
- [Query Analysis](https://docs.truewatch.com/infrastructure/database-query-analysis/)
- [DataFlux Func / Automata](https://docs.truewatch.com/dataflux-func/automata/)
- [Dashboards](https://docs.truewatch.com/scene/dashboard/)
- [DQL](https://docs.truewatch.com/dql/)
- [Monitors](https://docs.truewatch.com/monitoring/monitor/)
- [TOBY AI](https://docs.truewatch.com/ai/)
