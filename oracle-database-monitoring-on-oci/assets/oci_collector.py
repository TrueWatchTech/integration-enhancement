# -*- coding: utf-8 -*-
"""
OCI integration demo -- collector.

Collects, with a read-only OCI API signing key:
    1. Custom objects
         oci_compute_instance   Compute instances
         oci_db_system          Base Database Service DB systems
         oci_database_instance  databases inside those DB systems
    2. Metrics (OCI Monitoring, three namespaces)
         oci_computeagent       compute host metrics      (1 min)
         oci_database_cluster   database host metrics     (1 min, ASM 10 min)
         oci_database           database instance metrics (5 min, storage 1 h)
    Metric points are enriched with the matching object's tags (display name,
    shape, compartment) by matching the resource OCID dimension.

Script ID suggestion: oci_demo__main
Entry: run()  -> Cron Job every 5 minutes

Environment variables (prefix is this workspace's naming rule):
    OCI_TENANCY_OCID     string
    OCI_USER_OCID        string
    OCI_FINGERPRINT      string
    OCI_PRIVATE_KEY      password   PEM; real newlines, literal \\n, or base64 of the PEM
    OCI_REGION           string     e.g. ap-singapore-1
    OCI_COMPARTMENT_ID   string     optional. Must be a real compartment OCID
                                          (starting with "ocid1.compartment."). Leave
                                          the variable out entirely to collect from the
                                          whole tenancy -- do NOT put the word "tenancy"
                                          in it.
    OCI_COLLECTOR_WRITE       string     "true" to write; anything else = dry run
    OCI_COLLECTOR_CONNECTOR   string     optional, TrueWatch connector ID, default "truewatch"
    OCI_COLLECTOR_LOOKBACK_MIN int       optional, overrides the per-group default look-back

Status: NOT VERIFIED. To be run by the user in the hosted Func, dry run first.
"""

import base64
import json
import time
from datetime import datetime, timedelta, timezone

import oci
import oci.retry  # oci/__init__ already pulls this in, imported explicitly so
                  # the dependency is visible where DEFAULT_RETRY_STRATEGY is used

SCRIPT_VERSION = '0.3.1'

# ---------------------------------------------------------------------------
# Metric groups
#
# interval   = the MQL window, must match what the namespace actually publishes.
#              Querying a 5-minute metric with [1m] yields mostly empty buckets.
# resolution = returned point spacing; the API requires resolution <= interval.
# lookback   = how far back to query; must cover several publish intervals.
#
# Statistics: percentages and gauges use mean(); status/allocation use max().
#
# Settled by the stage 1 probe on 2026-11-25, against a live DB system:
#   - The Count-unit oci_database metrics are interval values, not cumulative
#     counters. TransactionCount sampled 0.2, 1.6, 0.0, 0.0 on an idle database,
#     and CurrentLogons sat flat around 94 to 96. max() is therefore correct and
#     rate() is not needed.
#   - oci_computeagent MemoryUtilization is a percentage gauge (unit=Percent,
#     maxRange=100), so mean() is correct.
#   - The byte and IOPS metrics ARE cumulative since boot: NetworksBytesIn
#     sampled 815363932, 815395698, 815405241, 815407907 over four minutes. The
#     raw counter is collected as-is, which is the honest value, but anything
#     plotting them has to difference them first or the chart is a flat line at
#     a huge number. The same caution applies to DiskBytesRead, DiskBytesWritten,
#     DiskIopsRead and DiskIopsWritten, which were not sampled individually.
#
# The metric sets below match exactly what ListMetrics reported as published:
# 10 in oci_computeagent, 7 in oci_database_cluster, 13 in oci_database, so 30
# in total. That measured figure, not a count read off the documentation, is
# what the customer-facing deck should quote.
# ---------------------------------------------------------------------------
METRIC_GROUPS = [
    {
        'namespace'   : 'oci_computeagent',
        'interval'    : '1m',
        'resolution'  : '1m',
        'lookback_min': 10,
        'metrics'     : {
            'CpuUtilization'   : 'mean',
            'MemoryUtilization': 'mean',
            'LoadAverage'      : 'mean',
            'DiskBytesRead'    : 'mean',
            'DiskBytesWritten' : 'mean',
            'DiskIopsRead'     : 'mean',
            'DiskIopsWritten'  : 'mean',
            'NetworksBytesIn'  : 'mean',
            'NetworksBytesOut' : 'mean',
            'MemoryAllocationStalls': 'max',
        },
    },
    {
        'namespace'   : 'oci_database_cluster',
        'interval'    : '1m',
        'resolution'  : '1m',
        'lookback_min': 10,
        'metrics'     : {
            'CpuUtilization'       : 'mean',
            'MemoryUtilization'    : 'mean',
            'SwapUtilization'      : 'mean',
            'LoadAverage'          : 'mean',
            'FilesystemUtilization': 'mean',
            'NodeStatus'           : 'max',
            'OcpusAllocated'       : 'max',
        },
    },
    # ASMDiskgroupUtilization used to be queried here as an optional group. The
    # stage 1 probe settled the question: ListMetrics on oci_database_cluster
    # returns 7 metrics and ASMDiskgroupUtilization is not among them, because
    # VM.BaseDB.x86 only supports LVM and never creates an ASM disk group. The
    # group was removed rather than left optional, so the collector does not
    # spend an API call every run on a metric this DB system cannot publish.
    # Restore it if the platform is ever rebuilt on ASM.
    {
        'namespace'   : 'oci_database',
        'interval'    : '5m',
        'resolution'  : '5m',
        'lookback_min': 30,
        'metrics'     : {
            'CpuUtilization'  : 'mean',
            'CurrentLogons'   : 'max',
            'TransactionCount': 'max',
            'ExecuteCount'    : 'max',
            'UserCalls'       : 'max',
            'ParseCount'      : 'max',
            # BlockChanges is documented as "Average number of blocks changed
            # per second", unit "Changes per second". It is a rate, not a count,
            # so mean() is right and it must not be labelled as a count on a
            # dashboard the way the other Count-unit metrics here are.
            'BlockChanges'    : 'mean',
        },
    },
    {
        'namespace'   : 'oci_database',
        'interval'    : '1h',
        'resolution'  : '1h',
        # Storage metrics have a long first-publish delay. On a DB system created
        # at 13:53 UTC the first storage datapoint appeared at 16:00 UTC, so a
        # little over two hours. A freshly built environment that reports no
        # storage metrics is therefore not necessarily broken. The delay is not
        # documented; this figure is from a single observation.
        'lookback_min': 180,
        'metrics'     : {
            'StorageUtilization'           : 'max',
            'StorageUsed'                  : 'max',
            'StorageAllocated'             : 'max',
            'StorageUsedByTablespace'      : 'max',
            'StorageAllocatedByTablespace' : 'max',
            'StorageUtilizationByTablespace': 'max',
        },
    },
]

OBJ_INSTANCE = 'oci_compute_instance'
OBJ_DBSYSTEM = 'oci_db_system'
OBJ_DATABASE = 'oci_database_instance'
# 200, not 500. On the earlier AWS billing case the operator rejected a
# 500-point saturated flush straight into post_line_protocol and required the
# standard connector path with 200 per batch, on the grounds that a one-off job
# of known size has no throughput problem worth risking gateway rejections for.
# That ruling applies here too.
BATCH = 200

# Pause between Monitoring calls. At 30 calls per run this adds about four
# seconds, which is irrelevant for a job scheduled every five minutes, and it
# keeps the run under the burst limit that produced the 429 responses.
THROTTLE_S = 0.15

# Dimension names carrying the resource OCID. Case differs between namespaces:
# oci_computeagent uses lowercase resourceId, the Base Database namespaces use
# uppercase RESOURCEID. Matching is done case-insensitively.
OCID_DIM_NAMES = ('resourceid', 'resourceid_database', 'resourceid_pdb')


# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------
def _env(key, default=None):
    try:
        v = DFF.ENV(key)
    except Exception:
        v = None
    return default if v in (None, '') else v


def _private_key():
    raw = str(_env('OCI_PRIVATE_KEY') or '').strip()
    if not raw:
        raise ValueError('OCI_PRIVATE_KEY is empty')
    if not raw.startswith('-----BEGIN'):
        raw = base64.b64decode(raw).decode('utf-8').strip()
    if '\n' not in raw and '\\n' in raw:
        raw = raw.replace('\\n', '\n')
    return raw + '\n'


def _config():
    cfg = {
        'tenancy'    : _env('OCI_TENANCY_OCID'),
        'user'       : _env('OCI_USER_OCID'),
        'fingerprint': _env('OCI_FINGERPRINT'),
        'key_content': _private_key(),
        'region'     : _env('OCI_REGION'),
    }
    missing = [k for k, v in cfg.items() if not v]
    if missing:
        raise ValueError('missing OCI settings: {}'.format(missing))
    oci.config.validate_config(cfg)
    return cfg


def _ts_ms(dt):
    if dt is None:
        return int(time.time() * 1000)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return int(dt.timestamp() * 1000)


def _s(v, default='-'):
    return default if v in (None, '') else str(v)


def _f(v):
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


def _dim(dims, *names):
    """Case-insensitive dimension lookup."""
    if not dims:
        return None
    low = {str(k).lower(): v for k, v in dims.items()}
    for n in names:
        v = low.get(str(n).lower())
        if v:
            return v
    return None


# ---------------------------------------------------------------------------
# Discovery
# ---------------------------------------------------------------------------
def _compartments(identity, root, max_depth=5):
    """Map compartment OCID -> name, covering root and everything beneath it.

    ListCompartments only accepts compartment_id_in_subtree=True when the
    compartment is the tenancy root. Passing a child compartment together with
    the subtree flag fails with 400 InvalidParameter 'compartmentId must be
    tenancy ocid when list all compartments under tenancy is used'. For a child
    compartment the descendants therefore have to be walked one level at a time.
    """
    is_tenancy = root.startswith('ocid1.tenancy')
    names = {root: 'root' if is_tenancy else root}

    if not is_tenancy:
        # ListCompartments returns the CHILDREN of a compartment, never the
        # compartment itself, so a scoped root would otherwise be labelled with
        # its own 83-character OCID. That OCID then lands in the compartment_name
        # tag of every object and metric and shows up on screen in the demo.
        # GetCompartment needs only COMPARTMENT_INSPECT, which the read-only
        # policy already grants.
        try:
            names[root] = identity.get_compartment(root).data.name
        except oci.exceptions.ServiceError:
            pass

    if is_tenancy:
        resp = oci.pagination.list_call_get_all_results(
            identity.list_compartments, compartment_id=root,
            compartment_id_in_subtree=True, access_level='ACCESSIBLE',
            lifecycle_state='ACTIVE')
        for c in resp.data:
            names[c.id] = c.name
        return names

    frontier, depth = [root], 0
    while frontier and depth < max_depth:
        nxt = []
        for cid in frontier:
            resp = oci.pagination.list_call_get_all_results(
                identity.list_compartments, compartment_id=cid,
                lifecycle_state='ACTIVE')
            for c in resp.data:
                if c.id not in names:
                    names[c.id] = c.name
                    nxt.append(c.id)
        frontier, depth = nxt, depth + 1
    return names


def _instances(compute, compartments):
    rows = []
    for cid in compartments:
        resp = oci.pagination.list_call_get_all_results(compute.list_instances, compartment_id=cid)
        rows.extend(i for i in resp.data if i.lifecycle_state not in ('TERMINATED', 'TERMINATING'))
    return rows


def _db_systems(db, compartments):
    rows = []
    for cid in compartments:
        resp = oci.pagination.list_call_get_all_results(db.list_db_systems, compartment_id=cid)
        rows.extend(d for d in resp.data if d.lifecycle_state not in ('TERMINATED', 'TERMINATING'))
    return rows


def _databases(db, compartments, stats):
    """list_databases documents db_home_id as optional but describes itself as
    'databases in the specified Database Home', so enumerate homes first and
    fall back to a compartment-wide call if that yields nothing."""
    rows, seen, home_versions = [], set(), {}
    for cid in compartments:
        home_ids = []
        try:
            homes = oci.pagination.list_call_get_all_results(db.list_db_homes, compartment_id=cid)
            home_ids = [h.id for h in homes.data if h.lifecycle_state not in ('TERMINATED', 'TERMINATING')]
            # The DB system's own `version` field came back null in testing;
            # the Oracle Database release is carried on the DB Home instead.
            # Capture it here so the database object can report it.
            home_versions.update({h.id: getattr(h, 'db_version', None) for h in homes.data})
        except oci.exceptions.ServiceError as e:
            stats['errors'].append('list_db_homes {} -> {} {}'.format(cid[-12:], e.status, e.code))
        for hid in home_ids:
            try:
                resp = oci.pagination.list_call_get_all_results(
                    db.list_databases, compartment_id=cid, db_home_id=hid)
                for d in resp.data:
                    if d.id not in seen and d.lifecycle_state not in ('TERMINATED', 'TERMINATING'):
                        seen.add(d.id)
                        setattr(d, '_tw_db_version', home_versions.get(d.db_home_id))
                        rows.append(d)
            except oci.exceptions.ServiceError as e:
                stats['errors'].append('list_databases home {} -> {} {}'.format(hid[-12:], e.status, e.code))
        if not home_ids:
            try:
                resp = oci.pagination.list_call_get_all_results(db.list_databases, compartment_id=cid)
                for d in resp.data:
                    if d.id not in seen and d.lifecycle_state not in ('TERMINATED', 'TERMINATING'):
                        seen.add(d.id)
                        rows.append(d)
            except oci.exceptions.ServiceError:
                pass
    return rows


# ---------------------------------------------------------------------------
# Object points
# ---------------------------------------------------------------------------
# Business tags. A freeform tag the customer sets on a resource in OCI is
# promoted to a first-class TrueWatch tag, so it can be grouped and filtered on,
# and so the same tag lands on both the object and its metrics. This is how a
# compute instance and a database are shown to belong to one application: the
# relationship is declared once in OCI, where it is also visible in the console,
# and flows through here automatically. Nothing is hard-coded in the collector.
#
# Keys are sanitised and the count is capped, because tag keys that vary per
# resource would inflate cardinality on the metric side.
FREEFORM_TAG_PREFIX = 'oci_tag_'
MAX_FREEFORM_TAGS = 10


def _promote_freeform(freeform):
    out = {}
    if not freeform:
        return out
    for k in sorted(freeform):
        if len(out) >= MAX_FREEFORM_TAGS:
            break
        key = ''.join(c if (c.isalnum() or c == '_') else '_'
                      for c in str(k)).strip('_').lower()
        val = _s(freeform[k])
        if key and val:
            out[FREEFORM_TAG_PREFIX + key[:40]] = val[:200]
    return out


def _raw(obj):
    """Serialise an OCI model for the `message` field, minus the operator identity.

    OCI stamps every resource with defined_tags["Oracle-Tags"]["CreatedBy"], which
    holds the email address of whoever created it. Harmless internally, but this
    payload is shown on screen during a customer demo, so the address is replaced
    rather than published.
    """
    d = oci.util.to_dict(obj)
    tags = d.get('defined_tags')
    if isinstance(tags, dict) and isinstance(tags.get('Oracle-Tags'), dict):
        tags = dict(tags)
        oracle = dict(tags['Oracle-Tags'])
        if 'CreatedBy' in oracle:
            oracle['CreatedBy'] = 'redacted'
        tags['Oracle-Tags'] = oracle
        d['defined_tags'] = tags
    return json.dumps(d, default=str, ensure_ascii=False)


def _instance_object(i, region, comp_names, now_ms):
    sc = i.shape_config
    tags = {
        'name'               : i.id,
        'display_name'       : _s(i.display_name),
        'lifecycle_state'    : _s(i.lifecycle_state),
        'shape'              : _s(i.shape),
        'region'             : _s(i.region or region),
        'availability_domain': _s(i.availability_domain),
        'fault_domain'       : _s(i.fault_domain),
        'compartment_id'     : _s(i.compartment_id),
        'compartment_name'   : _s(comp_names.get(i.compartment_id)),
        'cloud_provider'     : 'oci',
        'resource_type'      : 'compute_instance',
        # v0.3.1: moved out of fields so a dashboard can group on it directly.
        'time_created'       : _s(i.time_created),
    }
    fields = {
        'ocpus'        : _f(getattr(sc, 'ocpus', 0) if sc else 0),
        'memory_in_gbs': _f(getattr(sc, 'memory_in_gbs', 0) if sc else 0),
        'image_id'     : _s(i.image_id),
        'freeform_tags': json.dumps(i.freeform_tags or {}, ensure_ascii=False),
        'message'      : _raw(i),
    }
    tags.update(_promote_freeform(i.freeform_tags))
    return {'category': 'custom_object', 'measurement': OBJ_INSTANCE,
            'tags': tags, 'fields': fields, 'timestamp': now_ms}


def _dbsystem_object(d, region, comp_names, now_ms):
    tags = {
        'name'               : d.id,
        'display_name'       : _s(d.display_name),
        'lifecycle_state'    : _s(d.lifecycle_state),
        'shape'              : _s(d.shape),
        'database_edition'   : _s(d.database_edition),
        'license_model'      : _s(d.license_model),
        'hostname'           : _s(d.hostname),
        # v0.3.1: the raw payload confirmed several useful attributes that were
        # not being surfaced. storage_management is the most valuable of them:
        # it reads "LVM" here, which is the documented reason ASMDiskgroup
        # metrics are never published, so carrying it turns an unexplained gap
        # into a stated configuration fact. `domain` completes the FQDN of the
        # database host together with `hostname`.
        'storage_management' : _s((getattr(d, 'db_system_options', None)
                                   and d.db_system_options.storage_management) or ''),
        'disk_redundancy'    : _s(getattr(d, 'disk_redundancy', None)),
        'domain'             : _s(getattr(d, 'domain', None)),
        # Moved out of fields: a descriptive string belongs in tags, where a
        # dashboard can put it in a BY clause instead of having to coax it out
        # with last() over a string field.
        'compute_model'      : _s(getattr(d, 'compute_model', None)),
        'time_created'       : _s(d.time_created),
        'region'             : _s(region),
        'availability_domain': _s(d.availability_domain),
        'compartment_id'     : _s(d.compartment_id),
        'compartment_name'   : _s(comp_names.get(d.compartment_id)),
        'cloud_provider'     : 'oci',
        'resource_type'      : 'db_system',
    }
    fields = {
        # cpu_core_count reports 1 for an ECPU-metered VM.BaseDB.x86 while the
        # console shows "4 ECPUs". Carry compute_model and compute_count as well
        # so the asset inventory can show the figure the customer sees.
        'cpu_core_count'          : _f(d.cpu_core_count),
        'compute_count'           : _f(getattr(d, 'compute_count', 0)),
        'node_count'              : _f(d.node_count),
        # memory_size_in_gbs was removed in v0.3.1. The raw payload shows OCI
        # returns null for it on this ECPU-metered shape, so the field was always
        # reporting 0 and would have been shown to the customer as a real figure.
        # There is no other source for the host's memory size in these APIs; only
        # oci_database_cluster.MemoryUtilization, a percentage, is available.
        'data_storage_percentage' : _f(getattr(d, 'data_storage_percentage', 0)),
        'data_storage_size_in_gbs': _f(d.data_storage_size_in_gbs),
        'reco_storage_size_in_gb' : _f(getattr(d, 'reco_storage_size_in_gb', 0)),
        'listener_port'           : _f(getattr(d, 'listener_port', 0)),
        'time_created'            : _s(d.time_created),
        'freeform_tags'           : json.dumps(d.freeform_tags or {}, ensure_ascii=False),
        'message'                 : _raw(d),
    }
    tags.update(_promote_freeform(d.freeform_tags))
    return {'category': 'custom_object', 'measurement': OBJ_DBSYSTEM,
            'tags': tags, 'fields': fields, 'timestamp': now_ms}


def _database_object(d, region, comp_names, dbsys_names, now_ms):
    tags = {
        'name'            : d.id,
        'db_name'         : _s(d.db_name),
        'db_unique_name'  : _s(d.db_unique_name),
        'pdb_name'        : _s(d.pdb_name),
        'lifecycle_state' : _s(d.lifecycle_state),
        'db_workload'     : _s(getattr(d, 'db_workload', None)),
        'db_system_id'    : _s(getattr(d, 'db_system_id', None)),
        'db_system_name'  : _s(dbsys_names.get(getattr(d, 'db_system_id', None))),
        # v0.3.1: moved out of fields so a dashboard can group on them directly.
        # These are descriptive strings with one value per resource, so they cost
        # nothing in cardinality, and last() over a string field is awkward.
        'db_version'      : _s(getattr(d, '_tw_db_version', None)),
        'character_set'   : _s(d.character_set),
        'is_cdb'          : _s(getattr(d, 'is_cdb', None)),
        'time_created'    : _s(d.time_created),
        'region'          : _s(region),
        'compartment_id'  : _s(d.compartment_id),
        'compartment_name': _s(comp_names.get(d.compartment_id)),
        'cloud_provider'  : 'oci',
        'resource_type'   : 'database',
    }
    fields = {
        'db_home_id'   : _s(d.db_home_id),
        'freeform_tags': json.dumps(d.freeform_tags or {}, ensure_ascii=False),
        'message'      : _raw(d),
    }
    tags.update(_promote_freeform(d.freeform_tags))
    return {'category': 'custom_object', 'measurement': OBJ_DATABASE,
            'tags': tags, 'fields': fields, 'timestamp': now_ms}


# ---------------------------------------------------------------------------
# Metrics
# ---------------------------------------------------------------------------
def _collect_group(monitoring, metric_root, group, enrich, stats, lookback_override):
    ns = group['namespace']
    interval = group['interval']
    lookback = lookback_override or group['lookback_min']
    end = datetime.now(timezone.utc).replace(second=0, microsecond=0)
    start = end - timedelta(minutes=lookback)

    merged = {}
    for metric, stat in group['metrics'].items():
        query = '{}[{}].{}()'.format(metric, interval, stat)
        details = oci.monitoring.models.SummarizeMetricsDataDetails(
            namespace=ns, query=query, start_time=start, end_time=end,
            resolution=group['resolution'])
        try:
            # Monitoring rejects compartment_id_in_subtree=True for anything
            # other than the tenancy root ("Parameter 'compartmentIdInSubtree'
            # cannot be 'true' for non-tenancy compartment"), so the flag has to
            # follow the compartment. Metrics are published into the compartment
            # that owns the resource, so a scoped root with the flag off still
            # returns every stream for the resources in that compartment.
            # v0.2.5: the whole run fired about 30 Monitoring calls inside five
            # seconds and the last group, the oci_database storage metrics, came
            # back "429 TooManyRequests" on every one of them. The burst was
            # exhausting the service limit, which is why the failures clustered
            # at the end rather than being spread around. DEFAULT_RETRY_STRATEGY
            # backs off exponentially on 429 and on 5xx, which is the handling
            # the OCI SDK is built to provide; the fixed delay below additionally
            # flattens the burst so the retries are rarely needed.
            resp = monitoring.summarize_metrics_data(
                compartment_id=metric_root, summarize_metrics_data_details=details,
                compartment_id_in_subtree=metric_root.startswith('ocid1.tenancy'),
                retry_strategy=oci.retry.DEFAULT_RETRY_STRATEGY)
            stats['calls'] += 1
            time.sleep(THROTTLE_S)
        except oci.exceptions.ServiceError as e:
            msg = '{} {} -> {} {}'.format(ns, metric, e.status, e.code)
            (stats['notes'] if group.get('optional') else stats['errors']).append(msg)
            continue

        streams = resp.data or []
        if not streams:
            stats['empty'].append('{} {}'.format(ns, metric))
        for m in streams:
            dims = {k: _s(v) for k, v in (m.dimensions or {}).items()}
            ocid = _dim(dims, *OCID_DIM_NAMES)
            obj_tags = enrich.get(ocid, {}) if ocid else {}
            key = (tuple(sorted(dims.items())),)
            for p in m.aggregated_datapoints or []:
                ts = _ts_ms(p.timestamp)
                rec = merged.setdefault((key, ts), {'tags': dict(dims), 'fields': {}})
                for k, v in obj_tags.items():
                    rec['tags'].setdefault(k, v)
                rec['fields']['{}_{}'.format(metric, stat)] = _f(p.value)

    points = []
    for (_, ts), rec in merged.items():
        rec['tags']['cloud_provider'] = 'oci'
        rec['tags']['oci_namespace'] = ns
        points.append({'category': 'metric', 'measurement': ns, 'tags': rec['tags'],
                       'fields': rec['fields'], 'timestamp': ts})
    return points


# ---------------------------------------------------------------------------
# Write
# ---------------------------------------------------------------------------
def _write(points, category, write, stats, label):
    """Send a batch of points through the connector's own write path.

    v0.2.4. The previous version called DFF.CONN(id).dataway.post_line_protocol
    and raised "AttributeError: 'DataWayHelper' object has no attribute
    'dataway'". Two things were wrong.

    First, DFF.CONN returns the helper itself; there is no .dataway. For a
    DataWay connector the helper is a DataWayHelper that forwards unknown
    attributes to its .client, a DataWay, so the write methods are reachable
    straight off the object returned by DFF.CONN. Note that the built-in
    `truewatch` connector is a different class, DataPlatformHelper, which talks
    to the OpenAPI and does not offer these methods at all, so a script written
    against one connector kind will not run against the other.

    Second, post_line_protocol is the raw transport. The proven path, and the
    one the operator required on the earlier AWS billing case, is
    write_by_category_many(category, data). It takes the category by name
    instead of a hard-coded URL path, so there is no endpoint string to get
    wrong. Success is signalled as a (status, body) tuple with status 200.
    """
    if not points:
        stats[label] = {'points': 0}
        return
    if not write:
        print('[dry-run] {}: {} points; sample: {}'.format(
            label, len(points), json.dumps(points[0], default=str, ensure_ascii=False)[:1500]))
        stats[label] = {'dry_run_points': len(points)}
        return

    dw = DFF.CONN(_env('OCI_COLLECTOR_CONNECTOR', 'truewatch'))
    ok = failed = 0
    for i in range(0, len(points), BATCH):
        # The category travels as its own argument, so drop the per-point copy
        # rather than send a key the writer does not expect.
        chunk = [{k: v for k, v in p.items() if k != 'category'}
                 for p in points[i:i + BATCH]]
        try:
            res = dw.write_by_category_many(category=category, data=chunk)
            if isinstance(res, tuple) and res[0] == 200:
                ok += len(chunk)
            else:
                failed += len(chunk)
                print('[write] {} rejected: {}'.format(label, str(res)[:500]))
        except Exception as e:
            failed += len(chunk)
            print('[write] {} error: {}: {}'.format(label, type(e).__name__, e))
    stats[label] = {'ok': ok, 'failed': failed}


# ---------------------------------------------------------------------------
# Entry
# ---------------------------------------------------------------------------
@DFF.API('OCI demo - collect objects and metrics', timeout=300)
def run():
    started = time.time()
    stats = {'version': SCRIPT_VERSION, 'calls': 0, 'errors': [], 'notes': [], 'empty': []}
    write = str(_env('OCI_COLLECTOR_WRITE', 'false')).lower() == 'true'
    lookback_override = _env('OCI_COLLECTOR_LOOKBACK_MIN')
    lookback_override = int(lookback_override) if lookback_override else None

    cfg = _config()
    tenancy, region = cfg['tenancy'], cfg['region']
    # v0.2.1: OCI_COMPARTMENT_ID used to be taken on trust. A value that is
    # not a well-formed compartment OCID silently kills every control-plane call
    # (400 InvalidParameter from Core and DbHome, 404 NotAuthorizedOrNotFound from
    # Identity and DbSystem) while the metric calls keep working, because those are
    # issued against the tenancy. The result looks like a partial permission problem
    # and is hard to read. Validate the value and fall back to the tenancy root.
    raw_root = _env('OCI_COMPARTMENT_ID')
    root = tenancy
    if raw_root:
        stripped = str(raw_root).strip()
        if (stripped.startswith('ocid1.compartment.')
                or stripped.startswith('ocid1.tenancy.')):
            root = stripped
        else:
            stats['notes'].append(
                'OCI_COMPARTMENT_ID is not a compartment OCID (len={}), '
                'falling back to the tenancy root'.format(len(stripped)))

    identity   = oci.identity.IdentityClient(cfg)
    compute    = oci.core.ComputeClient(cfg)
    database   = oci.database.DatabaseClient(cfg)
    monitoring = oci.monitoring.MonitoringClient(cfg)

    now_ms = int(time.time() * 1000)
    comp_names = _compartments(identity, root)
    instances  = _instances(compute, comp_names)
    dbsystems  = _db_systems(database, comp_names)
    databases  = _databases(database, comp_names, stats)
    stats.update({'compartments': len(comp_names), 'instances': len(instances),
                  'db_systems': len(dbsystems), 'databases': len(databases)})

    dbsys_names = {d.id: d.display_name for d in dbsystems}
    obj_points  = [_instance_object(i, region, comp_names, now_ms) for i in instances]
    obj_points += [_dbsystem_object(d, region, comp_names, now_ms) for d in dbsystems]
    obj_points += [_database_object(d, region, comp_names, dbsys_names, now_ms) for d in databases]
    _write(obj_points, 'custom_object', write, stats, 'objects')

    # Tags copied onto metrics, keyed by the resource OCID (lowercased for lookup).
    enrich = {}
    for p in obj_points:
        t = p['tags']
        copied = {k: t[k] for k in ('display_name', 'db_name', 'shape',
                                    'compartment_name', 'resource_type') if k in t}
        # Carry the promoted OCI freeform tags onto the metrics as well. Without
        # this, a business tag would exist on the object but not on the metric,
        # and a dashboard could not group metrics from the compute instance and
        # the database under one application.
        copied.update({k: v for k, v in t.items()
                       if k.startswith(FREEFORM_TAG_PREFIX)})
        enrich[t['name']] = copied
    enrich = {k.lower(): v for k, v in enrich.items()}
    lookup = dict(enrich)

    class _CaseInsensitive(dict):
        def get(self, k, default=None):
            return lookup.get(str(k).lower(), default) if k else default

    metric_points = []
    for group in METRIC_GROUPS:
        metric_points += _collect_group(monitoring, root, group, _CaseInsensitive(),
                                        stats, lookback_override)
    stats['metric_points'] = len(metric_points)
    _write(metric_points, 'metric', write, stats, 'metrics')

    stats['write'] = write
    stats['elapsed_s'] = round(time.time() - started, 1)
    print('[summary] ' + json.dumps(stats, default=str, ensure_ascii=False))
    return stats
