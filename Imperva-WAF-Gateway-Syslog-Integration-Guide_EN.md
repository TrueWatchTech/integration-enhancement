# Integrating Imperva WAF Gateway Logs with TrueWatch (Syslog)

## 1. Overview

This guide describes how to send security events and system events from Imperva WAF Gateway (formerly SecureSphere, including X-series hardware gateways such as the X6530) to TrueWatch DataKit over Syslog. DataKit then uploads the logs to TrueWatch.

Imperva gateways and the MX management server are usually deployed in internal network zones without internet access. In this design, Imperva only needs to reach a DataKit collector host on the internal network. The collector host uploads the logs to TrueWatch over HTTPS, so the Imperva appliances themselves do not need internet access.

### 1.1 Data Flow

```text
Imperva MX / WAF Gateway
        │  Syslog (CEF format, TCP or UDP)
        ▼
DataKit collector host (internal Linux host; the logging collector listens on TCP/UDP ports)
        │  HTTPS
        ▼
TrueWatch
```

The DataKit log collector natively supports receiving logs on TCP/UDP ports. No relay component such as Rsyslog or Syslog-ng is required.

### 1.2 Scope

- Imperva side: WAF Gateway deployments managed by MX. Menu names may vary slightly between Imperva versions; follow the interface of the MX version in use.
- TrueWatch side: DataKit host deployment on Linux.
- This guide does not cover log field parsing (Pipeline). After ingestion, the complete raw CEF message is stored in the `message` field and can be searched directly. Structured field parsing can be configured separately later.

## 2. Prerequisites

| Item | Requirement |
|---|---|
| Collector host | An internal Linux host with DataKit installed according to the official documentation. |
| Outbound access from the collector host | The host can reach the TrueWatch data ingestion address over HTTPS. If a proxy is required, see the DataKit proxy documentation. |
| Imperva → collector host | The Imperva appliances that send Syslog (the MX, and the Gateway depending on configuration) can reach the collector host's listening port (TCP and/or UDP). |
| Port | Ports below 1024, such as 514, require DataKit to run as root (DataKit runs as root by default). If DataKit was installed to run as a non-root user, use a port above 1024, for example 5140. |
| Port availability | The selected port is not in use by another process. Check with `ss -lntup | grep <port>`, for example when a local Rsyslog already has network listening enabled. |

## 3. Choosing the Transport Protocol: TCP or UDP

DataKit can listen on TCP and UDP at the same time. Based on the prerequisites in the table below, evaluate your environment and choose one of them, or enable both.

| Aspect | TCP | UDP |
|---|---|---|
| Reliability | Connection-oriented with retransmission. Logs are less likely to be lost during brief network jitter or when DataKit is busy. | Connectionless with no acknowledgement. Messages may be lost during traffic peaks, network congestion, or DataKit restarts, and the sender cannot detect the loss. |
| Size of a single log | Not limited by the size of a single packet. | Each log is limited by the UDP packet size. Very long logs may be truncated or lost through fragmentation in the network. |
| Load on the sender | The sender maintains connections, which adds a small overhead. | Minimal overhead on the sender. |
| Firewall configuration | Allow the TCP port. | Allow the UDP port. |

**When to choose TCP**: the logs are used for security auditing, compliance retention, or alerting, and loss should be minimized; the log volume is large or bursty; the collector host and the Imperva appliances are separated by multiple network zones.

**When UDP is acceptable**: the Imperva side only supports UDP, or existing customer standards require UDP; the log volume is small, the network is a single stable segment, and a small amount of loss is acceptable.

## 4. Sizing the Collector Host

Log volume varies widely with the number of policies, business traffic, and attack activity, so no single sizing recommendation applies. Before implementation, we recommend evaluating as follows:

1. **Estimate log volume**: from Imperva statistics or estimates, determine the events per second (EPS) and the average size of an event, and calculate the daily log volume.
2. **Plan CPU and memory**: DataKit can limit the CPU and memory it uses through `[resource_limit]` in `datakit.conf`, so that other services on the host are not affected. At go-live, start with the example values in the official documentation, observe the actual resource usage, and then adjust.
3. **Plan disk space**: when the network between the collector host and TrueWatch is interrupted, or uploads cannot keep up, DataKit writes data that cannot be uploaded in time to a local disk queue (WAL) and resumes uploading after the network recovers. The disk queue has a capacity limit, and new data is dropped once the limit is exceeded. Reserve disk space on the collector host based on the log volume and the acceptable outage duration, and adjust the `[dataway.wal]` settings as needed.
4. **Observe after go-live**: use `datakit monitor` to check how the logging collector is receiving and uploading data, and adjust resources according to the actual load.

See Section 8 for links to the related official documentation.

## 5. Configuring DataKit

### 5.1 Create the logging collector configuration

Create `imperva-syslog.conf` in the DataKit collector configuration directory `/usr/local/datakit/conf.d/` (or one of its subdirectories). The file name can be customized, but the extension must be `.conf`; otherwise DataKit will not load it. Use the following content:

```toml
[[inputs.logging]]
  ## Socket receiving and local file collection are mutually exclusive in the same block; logfiles must be empty
  logfiles = []

  ## Choose the protocol and port based on Section 3; you can keep only one of them
  sockets = [
    "tcp://0.0.0.0:514",
    "udp://0.0.0.0:514",
  ]

  ## Log source and service name, used to search and distinguish logs in TrueWatch
  source  = "imperva"
  service = "imperva-waf"

  ## Optional: custom tags
  [inputs.logging.tags]
    # env = "production"
```

Notes:

- If DataKit runs as a non-root user, change the port to one above 1024, for example `tcp://0.0.0.0:5140`, and update the destination port on the Imperva side accordingly.
- DataKit adds the `collector_source_ip` tag to logs received over TCP/UDP to record the sender's IP. This can be used to distinguish logs sent by the MX and by each Gateway.
- If a single log exceeds about 819 KiB, DataKit splits it into multiple log records and ingests each of them, instead of truncating and discarding the rest. Imperva events are usually far below this threshold.

### 5.2 Restart DataKit

```shell
datakit service restart
```

### 5.3 Check that the ports are listening

```shell
ss -lntup | grep 514
```

The output should show the DataKit process listening on the configured TCP and/or UDP ports.

### 5.4 Open the firewall

On the collector host's local firewall (such as firewalld or iptables) and on the network firewalls, allow traffic from the Imperva senders to the collector host's listening port.

## 6. Configuring Imperva

The following steps are performed in the MX management console. Menu names may differ slightly between MX versions; follow the actual interface and refer to the Imperva official documentation when necessary.

1. **Create an Action Set**: open the Action Sets configuration page under policies and create a new Action Set, for example named `TrueWatch-Syslog`.
2. **Add a Syslog action interface**: in this Action Set, add a System Log action interface and select the CEF format. Select the event types to send as needed, such as security events, network security events, and system events.
3. **Enter the destination**: set the Syslog host to the IP of the DataKit collector host. If you use a non-default port, append it to the host. Choose the protocol based on Section 3.
4. **Associate with policies**: in each security policy whose events should be sent, set the Followed Action to the Action Set above. To send system events, apply the same setting in the system events policy.
5. **Confirm the sender**: depending on the type of action interface, Syslog may be sent by the MX or by the Gateway. Confirm which appliance actually sends it, and make sure the firewall rules in Section 5.4 cover the IPs of those appliances.

## 7. Verification

### 7.1 Send a test log from the collector host

Before the Imperva configuration takes effect, you can send a test log from the collector host or a host on the same network segment to verify that DataKit receives and uploads logs:

```shell
# TCP
logger -n <collector-host-IP> -P 514 -T "CEF:0|TrueWatch|Test|1.0|100|connectivity test|1|msg=hello"

# UDP
logger -n <collector-host-IP> -P 514 -d "CEF:0|TrueWatch|Test|1.0|100|connectivity test|1|msg=hello"
```

### 7.2 Check DataKit status

```shell
datakit monitor
```

In the collector list, confirm that the logging collector (source `imperva`) is receiving data and reports no errors.

### 7.3 View the logs in TrueWatch

Log in to the TrueWatch workspace, filter by source `imperva` in the log explorer, and confirm that the test log and actual Imperva events have been ingested. Also check that the `collector_source_ip` tag shows the expected sender IP.

### 7.4 Troubleshooting

| Symptom | What to check |
|---|---|
| Even the test log is not received | Check that DataKit is running, the port is listening, and the local firewall allows the traffic. Check that the configuration file is under `conf.d/`, has the `.conf` extension, and that `logfiles` is empty. |
| The test log is received, but Imperva events are not | Check that the Imperva Action Set is associated with the policies, the destination IP and port are correct, the network firewall allows the IP of the actual sender (MX or Gateway), and both sides use the same protocol (TCP/UDP). |
| Logs are occasionally missing | If UDP is used, consider switching to TCP. Check the collector host's resource usage and the status of the DataKit local disk queue. |
| DataKit fails to start or fails to listen on the port | Check whether the port is used by another process. If DataKit runs as a non-root user, use a port above 1024. |

## 8. References

TrueWatch documentation:

- [DataKit Host Installation](https://docs.truewatch.com/datakit/datakit-install/)
- [DataKit Collector Configuration](https://docs.truewatch.com/datakit/datakit-input-conf/)
- [DataKit Proxy Configuration](https://docs.truewatch.com/datakit/datakit-proxy/)
- [Log Collector: TCP/UDP](https://docs.truewatch.com/integrations/logging/)
- [Log Collector: Maximum Log Single Line Length](https://docs.truewatch.com/integrations/logging/#max-log)
- [Log Collector: Mutex of Disk Log Collection and Socket Log Collection](https://docs.truewatch.com/integrations/logging/#exclusion)
- [DataKit Main Configuration: Resource Limit](https://docs.truewatch.com/datakit/datakit-conf/#resource-limit)
- [DataKit Main Configuration: WAL Queue Configuration](https://docs.truewatch.com/datakit/datakit-conf/#dataway-wal)
- [DataKit Service Management](https://docs.truewatch.com/datakit/datakit-service-how-to/)
- [DataKit Status Management](https://docs.truewatch.com/datakit/datakit-monitor/)

Imperva resources:

- [Imperva SecureSphere CEF guide](https://imperva.com/docs/SB_Imperva_SecureSphere_CEF_guide.pdf)
- [Imperva WAF Gateway datasheet](https://www.imperva.com/resources/datasheets/Web-Application-Firewall-WAF-Gateway.pdf)
