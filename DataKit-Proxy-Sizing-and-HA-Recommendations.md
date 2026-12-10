# DataKit Proxy Sizing and High-Availability Recommendations

## Background and scope

The official documentation describes how to deploy a DataKit proxy but does not publish a minimum hardware specification or a high-availability design. This document fills that gap with engineering recommendations built on what the documentation does state, and lists the customer information needed to choose a final design.

When hosts in an on-premises or IDC network cannot reach the internet directly, a proxy forwards the data collected by internal DataKit agents to the TrueWatch data gateway (DataWay). The official documentation offers two proxy modes:

- **DataKit built-in proxy**: one DataKit that can reach the internet enables the Proxy input (`[[inputs.proxy]]`, default port 9530). Internal DataKit agents point to it with `http_proxy` in the `[dataway]` section of `datakit.conf`.
- **Nginx Layer-4 transparent proxy**: Nginx forwards HTTPS traffic with the `stream` module and `ssl_preread`. Internal hosts resolve the TrueWatch domain names to Nginx through their hosts files.

The sizing figures and architectures below are recommendations, not published specifications. Final sizing should be confirmed against the number of connected agents and the actual data volume.

## How the DataKit proxy works

In its default mode (`mitm = false`), the DataKit proxy handles the HTTPS `CONNECT` method. It opens a TCP tunnel to the DataWay endpoint and forwards encrypted bytes in both directions without decrypting or storing them. The proxy is therefore stateless. Any proxy instance can serve any request, which makes horizontal scaling and active-standby failover simple.

The official benchmark for the Proxy input (Apple M1 Pro, 16 GB memory, 16 concurrent clients, 100 requests each, about 170 KB per request) measured roughly 6,400 requests per second with a P99 latency of about 8 ms. With MITM mode enabled, throughput dropped to about 54 requests per second, so MITM mode is not recommended for production.

Three practical consequences follow from this design:

- **CPU and memory are rarely the bottleneck.** A modest virtual machine can forward traffic for hundreds of agents. Network bandwidth and connection limits matter more.
- **The client supports only one proxy address.** `http_proxy` in the `[dataway]` section accepts a single URL, and DataKit does not fail over between proxies. High availability must therefore be provided by a stable entry point in front of the proxies, such as a virtual IP, a Layer-4 load balancer or a DNS name.
- **Clients buffer data during short outages.** When an upload fails, DataKit writes the data to its local disk queue (WAL) and retries later. The queue holds up to 2 GB per data category by default (`max_capacity_gb`). Logs can be configured to block rather than drop when the queue is full (`no_drop_categories = ["L"]`). A short proxy outage therefore delays data but does not necessarily lose it.

The public DataWay endpoint is a stable domain name served through Cloudflare. The domain does not change, but the IP addresses it resolves to can rotate. Any design that pins DataWay to a fixed IP address will eventually break.

## Sizing

The table below gives recommended specifications for each proxy node. Because the proxy only forwards encrypted bytes, the disk is used for the operating system, the DataKit binary and the proxy's own logs.

| Connected DataKit agents | vCPU | Memory | Disk | Network |
| --- | --- | --- | --- | --- |
| Up to 50 | 2 | 4 GB | 40 GB | 100 Mbps or more |
| 51 to 200 | 4 | 8 GB | 60 GB | 1 Gbps recommended |
| More than 200 | Scale out by adding nodes behind the same entry point | | | |

The DataKit default resource limits (`cpu_cores = 2.0`, `mem_max_mb = 4096`) fit within the smaller specification. For the larger specification, raise the limits in the `[resource_limit]` section of `datakit.conf` accordingly.

### Estimating bandwidth

Bandwidth should be sized from measured data, not from the agent count alone. On a few representative agents, run the following command and read the bytes sent to DataWay over a known period:

```bash
datakit monitor -V
```

Multiply the average upload rate per agent by the number of agents, then add at least 50 percent headroom for peaks and for the backlog that clients replay after an outage. Log collection usually dominates the total, so agents that collect large volumes of logs should be measured separately.

### Proxy configuration

Enable the Proxy input on each proxy node. Copy the sample configuration and edit it:

```bash
cd /usr/local/datakit/conf.d/proxy
cp proxy.conf.sample proxy.conf
```

```toml
[[inputs.proxy]]
  ## Default is 127.0.0.1, which only accepts local connections.
  ## Change it so that other hosts can connect.
  bind = "0.0.0.0"
  port = 9530

  ## Restrict which clients may use the proxy.
  ## If a load balancer performs SNAT, add the load balancer's source range as well.
  allowed_client_cidrs = ["10.0.0.0/8"]

  verbose = false
  mitm = false
```

Restart DataKit after the change:

```bash
datakit service -R
```

### Client configuration

On each internal host, set the proxy address in the `[dataway]` section of `datakit.conf`. In a high-availability design, this address is the virtual IP or load balancer address, not an individual proxy node.

```toml
[dataway]
  http_proxy = "http://10.0.0.100:9530"
```

For DataKit running in Kubernetes, set the equivalent environment variable in the DaemonSet:

```yaml
- name: ENV_DATAWAY_HTTP_PROXY
  value: "http://10.0.0.100:9530"
```

## High-availability options

All four options share one principle. Because each client accepts only one proxy address, that address must stay reachable when an individual proxy node fails. The options differ in what provides the stable address and in how much new infrastructure the customer needs to run.

In the configurations below, `<DATAWAY_DOMAIN>` stands for the DataWay domain of the customer's TrueWatch site, and IP addresses are examples. Replace them with the customer's actual values.

### Option A: Reuse the customer's existing egress proxy

Many hospital and enterprise networks already operate a highly available HTTP egress proxy (for example Squid, Blue Coat or a next-generation firewall's explicit proxy). If that proxy supports the `CONNECT` method to port 443, DataKit can use it directly, and no new proxy layer is needed.

```
DataKit agents --(http_proxy)--> existing egress proxy (HA) --443--> <DATAWAY_DOMAIN>
```

Client configuration is the same as in the Sizing section, with `http_proxy` pointing to the existing proxy. Two points must be confirmed with the customer. First, the proxy must allow `CONNECT` to the DataWay domain on port 443. Second, if the proxy performs TLS inspection (SSL interception), the DataWay domain should be excluded from inspection, or the inspecting CA certificate must be trusted by every DataKit host.

This option adds the least operational burden and should be preferred when such a proxy exists.

### Option B: Two DataKit proxies with a Keepalived virtual IP

Two DataKit proxy nodes run on the same Layer-2 network segment. Keepalived uses VRRP to hold a virtual IP (VIP) on the active node and moves it to the standby node when the active node or its proxy port fails. Clients point `http_proxy` to the VIP.

```
                         +--> proxy-1 (MASTER, holds VIP) --+
DataKit agents --> VIP --|                                  |--443--> <DATAWAY_DOMAIN>
                         +--> proxy-2 (BACKUP)            --+
```

Keepalived configuration on proxy-1 (on proxy-2, set `state BACKUP` and `priority 90`):

```
vrrp_script chk_dk_proxy {
    script "/usr/bin/nc -z 127.0.0.1 9530"
    interval 2
    fall 2
    rise 2
}

vrrp_instance DK_PROXY {
    state MASTER
    interface eth0
    virtual_router_id 51
    priority 100
    advert_int 1
    authentication {
        auth_type PASS
        auth_pass change_me
    }
    virtual_ipaddress {
        10.0.0.100/24
    }
    track_script {
        chk_dk_proxy
    }
}
```

Because the proxy is stateless, failover takes only a few seconds. Connections that were open on the failed node are interrupted, and the affected clients retry from their local buffers. This option requires that VRRP (multicast or unicast) is permitted on the network segment, which some virtualization platforms and cloud networks restrict.

### Option C: Nginx Layer-4 transparent proxies

Instead of the DataKit proxy, two or more Nginx nodes forward HTTPS traffic at Layer 4. Clients do not use `http_proxy`. Instead, each client's hosts file (or the internal DNS) resolves `<DATAWAY_DOMAIN>` to the VIP or load balancer address in front of Nginx. Nginx reads the server name from the TLS handshake (`ssl_preread`) and connects to the real domain.

```
DataKit agents (hosts: <DATAWAY_DOMAIN> -> VIP) --> VIP / L4 LB --> nginx-1 / nginx-2 --443--> <DATAWAY_DOMAIN>
```

Nginx configuration (`stream` block):

```nginx
stream {
    ## Use a public or internal DNS server that can resolve the DataWay domain.
    ## A variable in proxy_pass forces Nginx to re-resolve the name,
    ## which is required because the DataWay IP addresses can rotate.
    resolver 8.8.8.8 1.1.1.1 valid=60s;
    resolver_timeout 5s;

    server {
        listen 443;
        ssl_preread on;
        proxy_pass $ssl_preread_server_name:443;
        proxy_connect_timeout 10s;
    }
}
```

High availability for the Nginx layer is provided in the same way as in Option B (Keepalived VIP) or by an existing Layer-4 load balancer. This option suits customers who already standardize on Nginx. Its main cost is that every client host, or the internal DNS, must map the DataWay domain to the internal address, and this mapping must be maintained when hosts are added.

### Option D: Layer-4 load balancer directly to the DataWay domain

If the customer already runs a hardware or software Layer-4 load balancer (for example F5 BIG-IP, Citrix ADC or HAProxy) with internet egress, the load balancer itself can forward TCP 443 to the DataWay domain. No proxy nodes are needed. As in Option C, clients resolve `<DATAWAY_DOMAIN>` to the load balancer's virtual server address.

```
DataKit agents (hosts: <DATAWAY_DOMAIN> -> LB VIP) --> L4 load balancer (TCP 443) --443--> <DATAWAY_DOMAIN>
```

The critical requirement is that the load balancer must use the DataWay **domain name** as its backend and re-resolve it periodically (for example an FQDN node on F5). DataWay is served through Cloudflare, so the domain is stable but its IP addresses can change. A pool built from IP addresses resolved once at configuration time will fail when those addresses rotate. The load balancer must also forward TLS unchanged (TCP or SSL pass-through mode) so that the server name and certificate reach the client intact.

### Variant: Layer-4 load balancer in front of multiple DataKit proxies

Options B and C can also be scaled out by placing a Layer-4 load balancer in front of several proxy nodes instead of a VIP. This suits deployments with more than 200 agents. The following HAProxy example shows the required settings:

```
frontend dk_proxy_in
    mode tcp
    bind 10.0.0.100:9530
    default_backend dk_proxy_nodes

backend dk_proxy_nodes
    mode tcp
    balance leastconn
    option tcp-check
    server proxy-1 10.0.0.11:9530 check inter 2s fall 2 rise 2
    server proxy-2 10.0.0.12:9530 check inter 2s fall 2 rise 2
```

Two constraints apply to any load balancer used this way:

- **The load balancer must operate in TCP (Layer-4) mode.** An HTTP (Layer-7) virtual server does not pass the `CONNECT` method through correctly and breaks the proxy tunnel.
- **Source NAT affects client filtering.** If the load balancer replaces the client source address (SNAT), the DataKit proxy sees the load balancer's address instead of the client's. Add the load balancer's source range to `allowed_client_cidrs`, or the proxy will reject the connections.

## Comparison and selection

| | A: Existing egress proxy | B: DataKit proxy + Keepalived | C: Nginx L4 + VIP/LB | D: L4 LB to DataWay domain |
| --- | --- | --- | --- | --- |
| New servers | None | 2 | 2 or more | None |
| Client change | `http_proxy` | `http_proxy` | hosts file or internal DNS | hosts file or internal DNS |
| Failover | Provided by the existing proxy | VIP moves in seconds | VIP or LB health check | LB health check |
| Network prerequisite | Proxy allows `CONNECT` to port 443 | VRRP allowed on the segment | VRRP, or an existing L4 LB | LB supports FQDN backends with re-resolution |
| Operated by | Customer network team | Customer or delivery team | Customer or delivery team | Customer network team |
| Main risk | TLS inspection on the proxy | VRRP blocked by the virtualization platform | Name mapping must be maintained on every host | IP-based pool breaks when Cloudflare IPs rotate |

For a hospital data center, the recommended order of evaluation is as follows:

1. If an HTTP egress proxy that supports `CONNECT` already exists, use **Option A**.
2. If an enterprise Layer-4 load balancer with internet egress exists and supports FQDN backends, consider **Option D**, provided the customer accepts managing the name mapping on DataKit hosts.
3. Otherwise, deploy **Option B**. It has the fewest moving parts and keeps the client configuration simple.
4. Choose **Option C** when the customer prefers Nginx as the standard component, or scale B or C out with a load balancer when the agent count exceeds about 200.

The final choice depends on the customer environment, which should be confirmed using the checklist in the appendix.

## Validation

Run the following checks after deployment. In the commands, set the two variables on the first lines to the customer's values: `PROXY` is the VIP or load balancer address with the proxy port, and `DW_DOMAIN` is the DataWay domain.

**1. Reachability through the proxy (Options A, B and the load-balancer variant).** From a client host, request DataWay through the proxy. Any HTTP response from DataWay, including an authentication error, proves that the tunnel works. A connection error or timeout indicates a network or proxy problem.

```bash
PROXY="http://10.0.0.100:9530"
DW_DOMAIN="replace-with-dataway-domain"
curl -sv -x "$PROXY" "https://$DW_DOMAIN/v1/write/metrics" -o /dev/null
```

For Options C and D, run the same request without `-x` after the hosts mapping is in place, and confirm in the verbose output that the connection goes to the internal address.

**2. Data arrival.** Restart DataKit on a client host and confirm that its host object and metrics appear in the TrueWatch workspace within a few minutes. On the client, `datakit monitor` should show DataWay requests succeeding.

**3. Failover.** Stop DataKit (or Nginx) on the active proxy node, or shut the node down, while clients are sending data. Confirm that the VIP moves or the load balancer marks the node as down, that client uploads resume within the expected time, and that there is no gap in the data beyond the failover window. Then restore the node and confirm that it rejoins.

**4. Proxy metrics.** On a DataKit proxy node, the Proxy input exposes counters for accepted tunnels and rejected clients. A growing reject count usually means a client range or the load balancer's SNAT range is missing from `allowed_client_cidrs`.

```bash
curl -s http://127.0.0.1:9529/metrics | grep datakit_input_proxy
```

The proxy nodes themselves should also be monitored with standard host metrics (CPU, memory, network throughput and TCP connections), and an alert should be raised when a node or the VIP becomes unavailable.

## Appendix: Customer environment checklist

The deployment is expected to run in the customer's own data center (IDC) or another on-premises environment. The answers to the questions below determine which option fits and how the proxy nodes should be sized. TrueWatch will review these items together with the customer before the design is finalized.

### Deployment environment and scale

| # | Question | Why it matters |
| --- | --- | --- |
| 1 | Where will the proxy nodes run: the hospital's own data center, a third-party IDC, a private cloud, or a hybrid of these? Which virtualization platform is used (for example VMware, Hyper-V, OpenStack or bare metal)? | Determines whether VRRP (Option B) is allowed and how virtual IPs are provisioned. |
| 2 | How many DataKit agents will connect, now and in 12 months? How many are on hosts and how many in Kubernetes clusters? Which operating systems are used? | Drives sizing and whether a single active node is sufficient. |
| 3 | What will be collected (host metrics, logs, APM, databases, RUM)? What is the expected daily log volume? | Logs usually dominate bandwidth. The volume decides the network specification and buffer size. |
| 4 | Are there multiple sites or campuses that send data through the same proxy? | May require one proxy pair per site or a central pair reached over the WAN. |

### Network and security

| # | Question | Why it matters |
| --- | --- | --- |
| 5 | Does the hospital already operate an HTTP egress proxy? Is it highly available, and does it allow `CONNECT` to external domains on port 443? | If yes, Option A requires no new infrastructure. |
| 6 | Does that proxy or the firewall perform TLS inspection (SSL interception)? Can the DataWay domain be excluded? | TLS inspection breaks certificate validation unless the domain is excluded or the inspecting CA is trusted on every DataKit host. |
| 7 | Is there an existing Layer-4 load balancer (for example F5, Citrix ADC or HAProxy)? Does it support FQDN (domain-name) backends with periodic re-resolution, and TCP or SSL pass-through mode? | Required for Option D and for the load-balancer variant. DataWay IP addresses behind Cloudflare can change. |
| 8 | Which network zone will host the proxy nodes (DMZ or internal zone)? Can that zone open outbound TCP 443 to the DataWay domain? Are firewall rules defined by domain name or only by IP address? | Firewall rules based on fixed IP addresses will fail when the Cloudflare addresses rotate. Domain-based rules or a broader allowance are needed. |
| 9 | Can internal hosts reach the proxy zone on the proxy port (9530 for the DataKit proxy, 443 for Nginx or the load balancer)? | Determines the internal firewall rules. |
| 10 | Is VRRP (multicast or unicast) permitted between two virtual machines on the same network segment? Can an additional IP address be reserved as the VIP? | Required for Options B and C. |
| 11 | Does a load balancer in the path perform source NAT? What is its source address range? | The range must be added to `allowed_client_cidrs` on the DataKit proxy. |
| 12 | Which DNS servers can the proxy nodes use to resolve public domains? | Nginx (Option C) and FQDN-based load balancers need working external name resolution. |
| 13 | Who manages internal DNS and the hosts files on servers? Can the DataWay domain be mapped to an internal address centrally? | Options C and D depend on this mapping. Central DNS is easier to maintain than per-host files. |
| 14 | What outbound bandwidth is available to the proxy zone, and is it shared with other services? | Confirms that peak upload and post-outage replay will not saturate the link. |

### Availability and operations

| # | Question | Why it matters |
| --- | --- | --- |
| 15 | What availability target applies to monitoring data? How long an interruption is acceptable, and is any data loss acceptable? | Decides between a single node, an active-standby pair or an active-active cluster. |
| 16 | How much local disk can be allocated on DataKit hosts for the upload buffer? Should logs block rather than be dropped when the buffer is full? | Sizes `max_capacity_gb` and `no_drop_categories` to cover the longest expected outage. |
| 17 | Who will operate the proxy nodes (hospital IT, a managed-service provider or the delivery team)? What are the change-management and maintenance-window rules? | Affects which components are acceptable and how failover tests are scheduled. |
| 18 | Are there security standards for new servers (hardening baselines, approved operating systems, mandatory agents)? | May constrain the operating system and software used on proxy nodes. |
| 19 | How should the proxy nodes themselves be monitored and alerted, and who receives the alerts? | Ensures a proxy failure is noticed before client buffers fill up. |
| 20 | Are there data-residency or regulatory requirements (for example for patient data) that restrict which data may leave the hospital network? | May require filtering at the collection layer before data reaches the proxy. |

## References

- [DataKit proxy deployment](https://docs.truewatch.com/datakit/datakit-proxy/)
- [Proxy input and benchmark](https://docs.truewatch.com/integrations/proxy/#benchmark)
- [DataWay settings in datakit.conf](https://docs.truewatch.com/datakit/datakit-conf/#dataway-settings)
- [DataWay WAL (local upload buffer)](https://docs.truewatch.com/datakit/datakit-conf/#dataway-wal)
- [Resource limits](https://docs.truewatch.com/datakit/datakit-conf/#resource-limit)
- [DataKit installation](https://docs.truewatch.com/datakit/datakit-install/)
