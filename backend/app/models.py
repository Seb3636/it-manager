from datetime import datetime, timezone

from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, Integer, String, Text, TypeDecorator
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base


def utcnow():
    return datetime.now(timezone.utc)


class TS(TypeDecorator):
    """Timezone-aware DateTime (SQLite drops tzinfo, so we store UTC and re-attach it)."""

    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is not None and value.tzinfo is not None:
            value = value.astimezone(timezone.utc).replace(tzinfo=None)
        return value

    def process_result_value(self, value, dialect):
        if value is not None and value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value


class Customer(Base):
    """Customer (tenant): owns hosts, network devices, certificates and enroll tokens; users can be limited to customers."""
    __tablename__ = "customers"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(128), unique=True)
    short: Mapped[str | None] = mapped_column(String(16))  # abbreviation shown in lists
    color: Mapped[str | None] = mapped_column(String(16))
    notes: Mapped[str | None] = mapped_column(Text)
    own: Mapped[bool] = mapped_column(Boolean, default=False)  # own company: default for new objects
    proxy_client_id: Mapped[int | None] = mapped_column(ForeignKey("hosts.id", ondelete="SET NULL"))  # default client (vantage point) for the virtual browser
    created: Mapped[datetime] = mapped_column(TS(), default=utcnow)


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(64), unique=True)
    email: Mapped[str | None] = mapped_column(String(255))
    password_hash: Mapped[str | None] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(16), default="viewer")  # admin | operator | viewer
    totp_secret: Mapped[str | None] = mapped_column(Text)  # encrypted
    totp_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    oidc_sub: Mapped[str | None] = mapped_column(String(255), unique=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created: Mapped[datetime] = mapped_column(TS(), default=utcnow)
    last_login: Mapped[datetime | None] = mapped_column(TS())
    pw_changed: Mapped[datetime | None] = mapped_column(TS())  # sessions issued before are invalid
    customers: Mapped[list] = mapped_column(JSON, default=list)  # customer ids this user may see; empty = all
    pages: Mapped[list] = mapped_column(JSON, default=list)  # if set, user is confined to these areas (e.g. ["webscan"]); empty = full app
    rss_read_until: Mapped[datetime | None] = mapped_column(TS())  # RSS entries fetched up to here count as read


class Credential(Base):
    __tablename__ = "credentials"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(128))
    username: Mapped[str] = mapped_column(String(64))
    auth_type: Mapped[str] = mapped_column(String(16), default="key")  # key | password
    secret: Mapped[str | None] = mapped_column(Text)  # encrypted private key or password
    passphrase: Mapped[str | None] = mapped_column(Text)  # encrypted
    sudo_password: Mapped[str | None] = mapped_column(Text)  # encrypted
    public_key: Mapped[str | None] = mapped_column(Text)


class Host(Base):
    __tablename__ = "hosts"
    id: Mapped[int] = mapped_column(primary_key=True)
    customer_id: Mapped[int | None] = mapped_column(Integer, index=True)
    name: Mapped[str] = mapped_column(String(128))
    address: Mapped[str] = mapped_column(String(255))
    port: Mapped[int] = mapped_column(Integer, default=22)
    credential_id: Mapped[int | None] = mapped_column(ForeignKey("credentials.id", ondelete="SET NULL"))
    tags: Mapped[list] = mapped_column(JSON, default=list)
    description: Mapped[str | None] = mapped_column(Text)
    subtitle: Mapped[str | None] = mapped_column(String(200))  # free text shown under the name
    monitor_mode: Mapped[str] = mapped_column(String(16), default="ssh")  # agent | ssh | none
    platform: Mapped[str | None] = mapped_column(String(16))  # linux | windows | auto (detect on first contact); None = linux
    transport: Mapped[str | None] = mapped_column(String(8))  # ssh (None) | agent: commands over the agent's channel
    machine_id: Mapped[str | None] = mapped_column(String(64), index=True)
    approved: Mapped[bool | None] = mapped_column(Boolean)  # False = enrolled, waiting for approval (no commands)
    monitor_only: Mapped[bool | None] = mapped_column(Boolean)  # agent refuses commands
    alert_offline: Mapped[bool | None] = mapped_column(Boolean)  # None = default by kind (server: on, client: off); True/False = explicit override
    kind: Mapped[str | None] = mapped_column(String(8))  # server | client; None = auto-detect from OS
    enroll_token_id: Mapped[int | None] = mapped_column(Integer)
    agent_token_hash: Mapped[str | None] = mapped_column(String(128))
    agent_version: Mapped[str | None] = mapped_column(String(32))
    host_key: Mapped[str | None] = mapped_column(String(255))  # TOFU fingerprint
    status: Mapped[str] = mapped_column(String(16), default="unknown")  # online | offline | unknown
    last_seen: Mapped[datetime | None] = mapped_column(TS())
    last_error: Mapped[str | None] = mapped_column(Text)
    snapshot: Mapped[dict] = mapped_column(JSON, default=dict)
    flaps: Mapped[list] = mapped_column(JSON, default=list)  # ISO timestamps of recent offline->online recoveries (flapping detection)
    created: Mapped[datetime] = mapped_column(TS(), default=utcnow)
    desktop: Mapped[dict | None] = mapped_column(JSON)  # remote desktop settings (protocol, port, user, …)
    hyperv: Mapped[dict | None] = mapped_column(JSON)  # Hyper-V role: {installed, checked, ts, data, error}
    veeam: Mapped[dict | None] = mapped_column(JSON)  # Veeam backup: {installed, product, checked, ts, data, error}
    desktop_secrets: Mapped[str | None] = mapped_column(Text)  # encrypted json: {"password": …} if saved
    credential: Mapped[Credential | None] = relationship(lazy="joined")


class Metric(Base):
    __tablename__ = "metrics"
    id: Mapped[int] = mapped_column(primary_key=True)
    host_id: Mapped[int] = mapped_column(ForeignKey("hosts.id", ondelete="CASCADE"), index=True)
    ts: Mapped[datetime] = mapped_column(TS(), index=True)
    cpu: Mapped[float | None] = mapped_column(Float)
    mem: Mapped[float | None] = mapped_column(Float)
    disk: Mapped[float | None] = mapped_column(Float)
    gpu: Mapped[float | None] = mapped_column(Float)  # busiest GPU's utilization %
    load1: Mapped[float | None] = mapped_column(Float)
    rx: Mapped[float | None] = mapped_column(Float)
    tx: Mapped[float | None] = mapped_column(Float)


class DnsProvider(Base):
    __tablename__ = "dns_providers"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(128))
    code: Mapped[str] = mapped_column(String(64))
    env: Mapped[str | None] = mapped_column(Text)  # encrypted json
    resolvers: Mapped[str | None] = mapped_column(String(255))
    propagation_wait: Mapped[int | None] = mapped_column(Integer)


class Certificate(Base):
    __tablename__ = "certificates"
    id: Mapped[int] = mapped_column(primary_key=True)
    customer_id: Mapped[int | None] = mapped_column(Integer, index=True)
    name: Mapped[str] = mapped_column(String(128))
    domains: Mapped[list] = mapped_column(JSON, default=list)
    dns_provider_id: Mapped[int | None] = mapped_column(ForeignKey("dns_providers.id", ondelete="SET NULL"))
    key_type: Mapped[str] = mapped_column(String(16), default="EC256")
    server: Mapped[str] = mapped_column(String(255), default="letsencrypt")
    email: Mapped[str | None] = mapped_column(String(255))
    auto_renew: Mapped[bool] = mapped_column(Boolean, default=True)
    auto_deploy: Mapped[bool] = mapped_column(Boolean, default=True)
    renew_days: Mapped[int] = mapped_column(Integer, default=30)
    status: Mapped[str] = mapped_column(String(16), default="new")  # new | running | valid | error | expired
    not_before: Mapped[datetime | None] = mapped_column(TS())
    not_after: Mapped[datetime | None] = mapped_column(TS())
    issuer: Mapped[str | None] = mapped_column(String(255))
    serial: Mapped[str | None] = mapped_column(String(128))
    last_error: Mapped[str | None] = mapped_column(Text)
    last_log: Mapped[str | None] = mapped_column(Text)
    last_run: Mapped[datetime | None] = mapped_column(TS())
    created: Mapped[datetime] = mapped_column(TS(), default=utcnow)
    deployments: Mapped[list["CertDeployment"]] = relationship(
        back_populates="certificate", cascade="all, delete-orphan", lazy="selectin"
    )


class DeployTarget(Base):
    __tablename__ = "deploy_targets"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(128))
    type: Mapped[str] = mapped_column(String(16))  # sftp | windows | sophos | proxmox | npm | webhook | homeassistant
    host_id: Mapped[int | None] = mapped_column(ForeignKey("hosts.id", ondelete="SET NULL"))
    config: Mapped[dict] = mapped_column(JSON, default=dict)
    secrets: Mapped[str | None] = mapped_column(Text)  # encrypted json


class CertDeployment(Base):
    __tablename__ = "cert_deployments"
    id: Mapped[int] = mapped_column(primary_key=True)
    cert_id: Mapped[int] = mapped_column(ForeignKey("certificates.id", ondelete="CASCADE"))
    target_id: Mapped[int] = mapped_column(ForeignKey("deploy_targets.id", ondelete="CASCADE"))
    options: Mapped[dict] = mapped_column(JSON, default=dict)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    last_status: Mapped[str | None] = mapped_column(String(16))
    last_run: Mapped[datetime | None] = mapped_column(TS())
    last_message: Mapped[str | None] = mapped_column(Text)
    deployed_serial: Mapped[str | None] = mapped_column(String(128))
    certificate: Mapped[Certificate] = relationship(back_populates="deployments")
    target: Mapped[DeployTarget] = relationship(lazy="joined")


class Script(Base):
    __tablename__ = "scripts"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(128))
    description: Mapped[str | None] = mapped_column(Text)
    interpreter: Mapped[str] = mapped_column(String(32), default="bash")
    content: Mapped[str] = mapped_column(Text, default="")
    sudo: Mapped[bool] = mapped_column(Boolean, default=False)
    timeout: Mapped[int] = mapped_column(Integer, default=600)
    updated: Mapped[datetime] = mapped_column(TS(), default=utcnow, onupdate=utcnow)


class Job(Base):
    __tablename__ = "jobs"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(128))
    script_id: Mapped[int] = mapped_column(ForeignKey("scripts.id", ondelete="CASCADE"))
    host_ids: Mapped[list] = mapped_column(JSON, default=list)
    tags: Mapped[list] = mapped_column(JSON, default=list)
    cron: Mapped[str] = mapped_column(String(64))
    trigger: Mapped[str | None] = mapped_column(String(8))  # cron (None) | online
    online_mode: Mapped[str | None] = mapped_column(String(8))  # once: next time each host is online | every: each time it comes back
    online_state: Mapped[dict | None] = mapped_column(JSON)  # once: {host_id: "success"|"failed"|"running"}
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    notify_on_failure: Mapped[bool] = mapped_column(Boolean, default=True)
    last_run: Mapped[datetime | None] = mapped_column(TS())
    last_status: Mapped[str | None] = mapped_column(String(16))


class JobRun(Base):
    __tablename__ = "job_runs"
    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[int | None] = mapped_column(ForeignKey("jobs.id", ondelete="SET NULL"), index=True)
    title: Mapped[str] = mapped_column(String(255))
    triggered_by: Mapped[str] = mapped_column(String(64))
    started: Mapped[datetime] = mapped_column(TS(), default=utcnow, index=True)
    finished: Mapped[datetime | None] = mapped_column(TS())
    status: Mapped[str] = mapped_column(String(16), default="running")  # running | success | failed | partial
    results: Mapped[dict] = mapped_column(JSON, default=dict)


class NotifyChannel(Base):
    __tablename__ = "notify_channels"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(128))
    type: Mapped[str] = mapped_column(String(16))  # webhook | ntfy | gotify | telegram | smtp
    config: Mapped[dict] = mapped_column(JSON, default=dict)
    secrets: Mapped[str | None] = mapped_column(Text)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)


class AlertRule(Base):
    __tablename__ = "alert_rules"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(128))
    kind: Mapped[str] = mapped_column(String(32))  # cpu | mem | disk | load | offline | service | container | cert_expiry | updates
    threshold: Mapped[float] = mapped_column(Float, default=90)
    host_ids: Mapped[list] = mapped_column(JSON, default=list)
    device_ids: Mapped[list] = mapped_column(JSON, default=list)
    tags: Mapped[list] = mapped_column(JSON, default=list)
    channel_ids: Mapped[list] = mapped_column(JSON, default=list)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)


class AlertEvent(Base):
    __tablename__ = "alert_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    rule_id: Mapped[int] = mapped_column(ForeignKey("alert_rules.id", ondelete="CASCADE"), index=True)
    key: Mapped[str] = mapped_column(String(255), index=True)
    severity: Mapped[str] = mapped_column(String(16), default="warning")
    message: Mapped[str] = mapped_column(Text)
    started: Mapped[datetime] = mapped_column(TS(), default=utcnow)
    resolved: Mapped[datetime | None] = mapped_column(TS())
    acknowledged: Mapped[bool] = mapped_column(Boolean, default=False)


class Setting(Base):
    __tablename__ = "settings"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[dict | list | str | int | bool | None] = mapped_column(JSON)


class AuditLog(Base):
    __tablename__ = "audit_log"
    id: Mapped[int] = mapped_column(primary_key=True)
    ts: Mapped[datetime] = mapped_column(TS(), default=utcnow, index=True)
    username: Mapped[str | None] = mapped_column(String(64))
    action: Mapped[str] = mapped_column(String(64))
    target: Mapped[str | None] = mapped_column(String(255))
    detail: Mapped[str | None] = mapped_column(Text)
    ip: Mapped[str | None] = mapped_column(String(64))


class MailRoute(Base):
    """Routes alert events to e-mail recipients (filter by kind, hosts/tags, certificates, severity)."""
    __tablename__ = "mail_routes"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(128))
    recipients: Mapped[list] = mapped_column(JSON, default=list)
    kinds: Mapped[list] = mapped_column(JSON, default=list)  # empty = all kinds
    host_ids: Mapped[list] = mapped_column(JSON, default=list)
    tags: Mapped[list] = mapped_column(JSON, default=list)
    cert_ids: Mapped[list] = mapped_column(JSON, default=list)
    device_ids: Mapped[list] = mapped_column(JSON, default=list)
    customer_ids: Mapped[list] = mapped_column(JSON, default=list)  # only events of these customers; empty = all
    channel_ids: Mapped[list] = mapped_column(JSON, default=list)  # push/chat channels in addition to e-mail recipients
    min_severity: Mapped[str] = mapped_column(String(16), default="warning")
    send_resolved: Mapped[bool] = mapped_column(Boolean, default=True)
    repeat_hours: Mapped[int] = mapped_column(Integer, default=0)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    # optional delivery window: {"enabled", "start": "07:00", "end": "22:00", "bypass_critical", "digest", "last_digest"}
    schedule: Mapped[dict | None] = mapped_column(JSON)


class NotifyState(Base):
    """Last reminder per open event and route."""
    __tablename__ = "notify_state"
    event_id: Mapped[int] = mapped_column(ForeignKey("alert_events.id", ondelete="CASCADE"), primary_key=True)
    route_id: Mapped[int] = mapped_column(ForeignKey("mail_routes.id", ondelete="CASCADE"), primary_key=True)
    last_sent: Mapped[datetime] = mapped_column(TS(), default=utcnow)


class NotificationLog(Base):
    __tablename__ = "notification_log"
    id: Mapped[int] = mapped_column(primary_key=True)
    ts: Mapped[datetime] = mapped_column(TS(), default=utcnow, index=True)
    route: Mapped[str | None] = mapped_column(String(128))
    channel: Mapped[str] = mapped_column(String(32), default="email")
    recipients: Mapped[str | None] = mapped_column(Text)
    subject: Mapped[str] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(String(16))  # sent | error
    error: Mapped[str | None] = mapped_column(Text)


class ApiToken(Base):
    """Read-only API tokens for dashboards/widgets (e.g. gethomepage.dev customapi)."""
    __tablename__ = "api_tokens"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(128))
    prefix: Mapped[str] = mapped_column(String(16))
    token_hash: Mapped[str] = mapped_column(String(128), unique=True)
    created_by: Mapped[str | None] = mapped_column(String(64))
    created: Mapped[datetime] = mapped_column(TS(), default=utcnow)
    last_used: Mapped[datetime | None] = mapped_column(TS())
    last_ip: Mapped[str | None] = mapped_column(String(64))


class WebTicketApi(Base):
    """Schreibender API-Key, mit dem eine Website Tickets anlegen darf. Der Name (z. B. „Website XYZ")
    erscheint am Ticket als Herkunft/Betrifft; die Tickets werden fest diesem Kunden zugeordnet."""
    __tablename__ = "web_ticket_apis"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(128))  # Anzeigename, z. B. "Website XYZ"
    customer_id: Mapped[int | None] = mapped_column(ForeignKey("customers.id", ondelete="SET NULL"), index=True, default=None)
    prefix: Mapped[str] = mapped_column(String(16))
    token_hash: Mapped[str] = mapped_column(String(128), unique=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_by: Mapped[str | None] = mapped_column(String(64))
    created: Mapped[datetime] = mapped_column(TS(), default=utcnow)
    last_used: Mapped[datetime | None] = mapped_column(TS())
    last_ip: Mapped[str | None] = mapped_column(String(64))


class SnmpCredential(Base):
    """Reusable SNMP access profile (like SSH credentials for hosts)."""
    __tablename__ = "snmp_credentials"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(128))
    version: Mapped[str] = mapped_column(String(4), default="2c")
    v3_user: Mapped[str | None] = mapped_column(String(128))
    v3_auth: Mapped[str | None] = mapped_column(String(16))
    v3_priv: Mapped[str | None] = mapped_column(String(16))
    secrets: Mapped[str | None] = mapped_column(Text)


class NetworkDevice(Base):
    """SNMP-managed network device (switch, router, firewall, AP)."""
    __tablename__ = "network_devices"
    id: Mapped[int] = mapped_column(primary_key=True)
    customer_id: Mapped[int | None] = mapped_column(Integer, index=True)
    name: Mapped[str] = mapped_column(String(128))
    kind: Mapped[str] = mapped_column(String(16), default="switch")  # switch|router|firewall|ap|printer|camera|ups|iot|server|other
    method: Mapped[str] = mapped_column(String(8), default="snmp")  # snmp | ping
    integration: Mapped[str | None] = mapped_column(String(16))  # e.g. "sophos" (vendor API in addition to SNMP/ping)
    integration_config: Mapped[dict] = mapped_column(JSON, default=dict)  # non-secret settings; secrets live in .secrets
    probe_host_id: Mapped[int | None] = mapped_column(Integer)  # polled through the agent of this host (remote network)
    host_id: Mapped[int | None] = mapped_column(Integer, index=True)  # belongs to a host (e.g. its Proxmox API) – shown there
    watched_names: Mapped[list] = mapped_column(JSON, default=list)  # watched interfaces by name (vendor API)
    credential_id: Mapped[int | None] = mapped_column(ForeignKey("snmp_credentials.id", ondelete="SET NULL"))
    address: Mapped[str] = mapped_column(String(255))
    port: Mapped[int] = mapped_column(Integer, default=161)
    version: Mapped[str] = mapped_column(String(4), default="2c")  # 2c | 3
    secrets: Mapped[str | None] = mapped_column(Text)  # encrypted: community or v3 credentials
    v3_user: Mapped[str | None] = mapped_column(String(128))
    v3_auth: Mapped[str | None] = mapped_column(String(16))
    v3_priv: Mapped[str | None] = mapped_column(String(16))
    tags: Mapped[list] = mapped_column(JSON, default=list)
    description: Mapped[str | None] = mapped_column(Text)
    interval: Mapped[int] = mapped_column(Integer, default=60)
    paused: Mapped[bool | None] = mapped_column(Boolean)  # no polling at all
    offline_delay: Mapped[int | None] = mapped_column(Integer)  # minutes offline before the alert; None = default by method
    unifi_ctrl_id: Mapped[int | None] = mapped_column(Integer, index=True)  # method "unifi": data from this controller
    unifi_mac: Mapped[str | None] = mapped_column(String(32))  # … for the UniFi device with this MAC
    snmp_blocked: Mapped[str | None] = mapped_column(Text)  # emergency stop: reason; only ping until released
    snmp_ok_at: Mapped[datetime | None] = mapped_column(TS())  # last successful SNMP collection
    watched_ports: Mapped[list] = mapped_column(JSON, default=list)  # ifIndex list -> alert when down
    status: Mapped[str] = mapped_column(String(16), default="unknown")
    last_seen: Mapped[datetime | None] = mapped_column(TS())
    last_poll: Mapped[datetime | None] = mapped_column(TS())
    last_error: Mapped[str | None] = mapped_column(Text)
    snapshot: Mapped[dict] = mapped_column(JSON, default=dict)
    created: Mapped[datetime] = mapped_column(TS(), default=utcnow)


class NetMetric(Base):
    """Traffic/port history per network device (port_index NULL = device total)."""
    __tablename__ = "net_metrics"
    id: Mapped[int] = mapped_column(primary_key=True)
    device_id: Mapped[int] = mapped_column(ForeignKey("network_devices.id", ondelete="CASCADE"), index=True)
    port_index: Mapped[int | None] = mapped_column(Integer, index=True)
    ts: Mapped[datetime] = mapped_column(TS(), index=True)
    in_rate: Mapped[float | None] = mapped_column(Float)
    out_rate: Mapped[float | None] = mapped_column(Float)
    ports_up: Mapped[int | None] = mapped_column(Integer)
    errors: Mapped[int | None] = mapped_column(Integer)
    rtt: Mapped[float | None] = mapped_column(Float)  # ms (ping devices)
    cpu: Mapped[float | None] = mapped_column(Float)  # percent (firewalls via vendor MIB)
    mem: Mapped[float | None] = mapped_column(Float)
    loss: Mapped[float | None] = mapped_column(Float)  # percent
    ups_charge: Mapped[float | None] = mapped_column(Float)  # UPS battery charge %
    ups_load: Mapped[float | None] = mapped_column(Float)  # UPS output load %
    ups_runtime: Mapped[float | None] = mapped_column(Float)  # UPS remaining runtime, minutes
    ups_input_v: Mapped[float | None] = mapped_column(Float)  # UPS input voltage


class BackupTarget(Base):
    """Where backups are stored: local | sftp | smb | webdav | s3."""
    __tablename__ = "backup_targets"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(128))
    type: Mapped[str] = mapped_column(String(16))
    config: Mapped[dict] = mapped_column(JSON, default=dict)
    secrets: Mapped[str | None] = mapped_column(Text)
    host_id: Mapped[int | None] = mapped_column(ForeignKey("hosts.id", ondelete="SET NULL"))  # sftp via host credential
    created: Mapped[datetime] = mapped_column(TS(), default=utcnow)


class BackupJob(Base):
    """What to back up (IT-Manager itself or host directories), when, where and how long to keep it."""
    __tablename__ = "backup_jobs"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(128))
    kind: Mapped[str] = mapped_column(String(16), default="itm")  # itm | host
    host_id: Mapped[int | None] = mapped_column(ForeignKey("hosts.id", ondelete="CASCADE"))
    paths: Mapped[list] = mapped_column(JSON, default=list)
    excludes: Mapped[list] = mapped_column(JSON, default=list)
    pre_command: Mapped[str | None] = mapped_column(Text)
    post_command: Mapped[str | None] = mapped_column(Text)
    include_metrics: Mapped[bool] = mapped_column(Boolean, default=False)
    target_id: Mapped[int | None] = mapped_column(ForeignKey("backup_targets.id", ondelete="SET NULL"))
    cron: Mapped[str | None] = mapped_column(String(64))
    retention_count: Mapped[int] = mapped_column(Integer, default=14)
    retention_days: Mapped[int] = mapped_column(Integer, default=0)
    encrypt: Mapped[bool] = mapped_column(Boolean, default=True)
    secrets: Mapped[str | None] = mapped_column(Text)  # encrypted json: {"password": ...}
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    last_run: Mapped[datetime | None] = mapped_column(TS())
    last_status: Mapped[str | None] = mapped_column(String(16))
    last_size: Mapped[int | None] = mapped_column(Integer)


class BackupRun(Base):
    __tablename__ = "backup_runs"
    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[int | None] = mapped_column(ForeignKey("backup_jobs.id", ondelete="SET NULL"), index=True)
    job_name: Mapped[str] = mapped_column(String(128))
    target_id: Mapped[int | None] = mapped_column(ForeignKey("backup_targets.id", ondelete="SET NULL"))
    target_name: Mapped[str | None] = mapped_column(String(128))
    triggered_by: Mapped[str] = mapped_column(String(64), default="scheduler")
    started: Mapped[datetime] = mapped_column(TS(), default=utcnow, index=True)
    finished: Mapped[datetime | None] = mapped_column(TS())
    status: Mapped[str] = mapped_column(String(16), default="running")  # running | success | failed
    filename: Mapped[str | None] = mapped_column(String(255))
    size: Mapped[int | None] = mapped_column(Integer)
    encrypted: Mapped[bool] = mapped_column(Boolean, default=False)
    log: Mapped[str | None] = mapped_column(Text)


class BackupLog(Base):
    """Watch an external backup/cron log file on a host (e.g. mailcow's backup log): the server tails it, judges
    the last run OK/failed, and – if wanted – alerts when it failed or is overdue. The backup itself stays where
    it is (cron/script); this only observes it."""
    __tablename__ = "backup_logs"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(128))
    host_id: Mapped[int | None] = mapped_column(ForeignKey("hosts.id", ondelete="CASCADE"), index=True)
    path: Mapped[str] = mapped_column(String(512))
    lines: Mapped[int] = mapped_column(Integer, default=400)       # how many trailing lines to fetch/show
    sudo: Mapped[bool] = mapped_column(Boolean, default=False)
    success_pattern: Mapped[str | None] = mapped_column(String(300))  # regex marking a good run (optional)
    failure_pattern: Mapped[str | None] = mapped_column(String(300))  # regex marking a failed run (optional)
    overdue_hours: Mapped[int] = mapped_column(Integer, default=0)    # 0 = don't judge overdue
    alert: Mapped[bool] = mapped_column(Boolean, default=True)        # raise a "Backup fehlgeschlagen" alert
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created: Mapped[datetime] = mapped_column(TS(), default=utcnow)
    # cached result of the last check
    last_checked: Mapped[datetime | None] = mapped_column(TS())
    last_run: Mapped[datetime | None] = mapped_column(TS())           # file mtime = when the backup last wrote
    last_status: Mapped[str | None] = mapped_column(String(16))       # ok | failed | overdue | pending | error
    last_size: Mapped[int | None] = mapped_column(Integer)           # log file size
    last_lines: Mapped[str | None] = mapped_column(Text)             # the fetched tail
    last_error: Mapped[str | None] = mapped_column(String(400))


class WebScanTarget(Base):
    """A website to check for security weaknesses from the IT-Manager server. The scan is passive and
    non-intrusive: it fetches the page, inspects the TLS certificate, response headers and cookies,
    fingerprints the server software/version against a small known-CVE list, and makes a few safe GET
    probes for files that must not be public (.env, .git, …). No attacks or exploit payloads are sent."""
    __tablename__ = "web_scan_targets"
    id: Mapped[int] = mapped_column(primary_key=True)
    customer_id: Mapped[int | None] = mapped_column(Integer, index=True)
    name: Mapped[str] = mapped_column(String(128))
    url: Mapped[str] = mapped_column(String(512))
    interval_hours: Mapped[int] = mapped_column(Integer, default=0)   # 0 = only scan manually
    alert: Mapped[bool] = mapped_column(Boolean, default=True)        # raise a "web_vuln" alert on high/critical findings
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created: Mapped[datetime] = mapped_column(TS(), default=utcnow)
    # cached result of the last scan
    last_scanned: Mapped[datetime | None] = mapped_column(TS())
    last_status: Mapped[str | None] = mapped_column(String(16))       # ok | findings | error | pending
    last_grade: Mapped[str | None] = mapped_column(String(2))         # A | B | C | D | F
    last_score: Mapped[int | None] = mapped_column(Integer)          # 0..100 (higher = better)
    last_summary: Mapped[dict | None] = mapped_column(JSON)          # {critical,high,medium,low,info} counts
    last_findings: Mapped[list | None] = mapped_column(JSON)         # [{severity,title,detail,recommendation,cve}]
    last_error: Mapped[str | None] = mapped_column(String(400))


class BreachWatch(Base):
    """An identifier (an e-mail address or a whole domain) to monitor for data-breach exposure. Lookups are
    read-only against public breach databases: the free public breach catalogue and – once a Have I Been Pwned
    API key is configured – that account's/domain's breaches, pastes and infostealer ("stealer log") entries.
    Passwords are never stored or sent; the password check uses the k-anonymity range API (only a hash prefix leaves)."""
    __tablename__ = "breach_watch"
    id: Mapped[int] = mapped_column(primary_key=True)
    customer_id: Mapped[int | None] = mapped_column(Integer, index=True)
    kind: Mapped[str] = mapped_column(String(8), default="email")     # email | domain
    value: Mapped[str] = mapped_column(String(320))                   # the e-mail address or domain (lowercased)
    label: Mapped[str | None] = mapped_column(String(120))            # optional friendly name
    interval_hours: Mapped[int] = mapped_column(Integer, default=0)   # 0 = only check manually
    alert: Mapped[bool] = mapped_column(Boolean, default=True)        # raise a "breach_found" alert on new exposure
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created: Mapped[datetime] = mapped_column(TS(), default=utcnow)
    # cached result of the last check
    last_checked: Mapped[datetime | None] = mapped_column(TS())
    last_status: Mapped[str | None] = mapped_column(String(16))       # ok | exposed | error | pending | nokey
    last_summary: Mapped[dict | None] = mapped_column(JSON)           # {breaches,pastes,stealer_logs,catalog} counts
    last_findings: Mapped[list | None] = mapped_column(JSON)          # [{severity,title,detail,recommendation,source,when}]
    seen: Mapped[list | None] = mapped_column(JSON)                   # identifiers already reported (to alert only on new)
    last_error: Mapped[str | None] = mapped_column(String(400))


class HostCheck(Base):
    """User-defined check that runs on all hosts in its scope (host ids and/or tags; empty = all hosts)."""
    __tablename__ = "host_checks"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(128))
    description: Mapped[str | None] = mapped_column(Text)
    type: Mapped[str] = mapped_column(String(16))  # command | service | process | file | http | tcp
    config: Mapped[dict] = mapped_column(JSON, default=dict)
    host_ids: Mapped[list] = mapped_column(JSON, default=list)
    tags: Mapped[list] = mapped_column(JSON, default=list)
    interval: Mapped[int] = mapped_column(Integer, default=300)  # seconds
    timeout: Mapped[int] = mapped_column(Integer, default=30)
    sudo: Mapped[bool] = mapped_column(Boolean, default=False)
    unit: Mapped[str | None] = mapped_column(String(16))
    warn: Mapped[float | None] = mapped_column(Float)
    crit: Mapped[float | None] = mapped_column(Float)
    compare: Mapped[str] = mapped_column(String(4), default="gt")  # gt: high values are bad | lt: low values are bad
    pinned: Mapped[bool] = mapped_column(Boolean, default=True)  # show on the host overview
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created: Mapped[datetime] = mapped_column(TS(), default=utcnow)


class CheckResult(Base):
    """Latest result per check and host."""
    __tablename__ = "check_results"
    id: Mapped[int] = mapped_column(primary_key=True)
    check_id: Mapped[int] = mapped_column(ForeignKey("host_checks.id", ondelete="CASCADE"), index=True)
    host_id: Mapped[int] = mapped_column(ForeignKey("hosts.id", ondelete="CASCADE"), index=True)
    status: Mapped[str] = mapped_column(String(8))  # ok | warn | crit | unknown
    value: Mapped[float | None] = mapped_column(Float)
    output: Mapped[str | None] = mapped_column(Text)
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    ts: Mapped[datetime] = mapped_column(TS())
    since: Mapped[datetime | None] = mapped_column(TS())  # current status since


class CheckMetric(Base):
    __tablename__ = "check_metrics"
    id: Mapped[int] = mapped_column(primary_key=True)
    check_id: Mapped[int] = mapped_column(ForeignKey("host_checks.id", ondelete="CASCADE"), index=True)
    host_id: Mapped[int] = mapped_column(ForeignKey("hosts.id", ondelete="CASCADE"), index=True)
    ts: Mapped[datetime] = mapped_column(TS(), index=True)
    status: Mapped[str] = mapped_column(String(8))
    value: Mapped[float | None] = mapped_column(Float)


class TriggerEvent(Base):
    """One firing of a trigger check (type "trigger"): the agent on the client detected an event and reported it."""
    __tablename__ = "trigger_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    check_id: Mapped[int] = mapped_column(ForeignKey("host_checks.id", ondelete="CASCADE"), index=True)
    host_id: Mapped[int] = mapped_column(ForeignKey("hosts.id", ondelete="CASCADE"), index=True)
    ts: Mapped[datetime] = mapped_column(TS(), index=True)
    severity: Mapped[str] = mapped_column(String(8), default="warn")  # warn | crit
    title: Mapped[str] = mapped_column(String(300))
    detail: Mapped[str | None] = mapped_column(Text)
    source: Mapped[str | None] = mapped_column(String(16))  # winevent | journal | logfile
    event_id: Mapped[int | None] = mapped_column(Integer)  # the AlertEvent raised, if any


class UserNotice(Base):
    """A message pushed to a host's agent and shown to the logged-in user as a dialog that must be acknowledged.
    One send to several hosts shares a batch id (so the web UI can group them)."""
    __tablename__ = "user_notices"
    id: Mapped[int] = mapped_column(primary_key=True)
    host_id: Mapped[int] = mapped_column(ForeignKey("hosts.id", ondelete="CASCADE"), index=True)
    batch: Mapped[str | None] = mapped_column(String(40), index=True)
    title: Mapped[str] = mapped_column(String(200))
    body: Mapped[str] = mapped_column(Text)
    severity: Mapped[str] = mapped_column(String(8), default="info")  # info | warn | crit
    created: Mapped[datetime] = mapped_column(TS(), default=utcnow)
    created_by: Mapped[str | None] = mapped_column(String(80))
    expires: Mapped[datetime | None] = mapped_column(TS())  # after this no longer shown / re-pushed
    delivered: Mapped[datetime | None] = mapped_column(TS())  # agent displayed it to a user
    acknowledged: Mapped[datetime | None] = mapped_column(TS())  # user clicked OK
    ack_user: Mapped[str | None] = mapped_column(String(120))  # who was logged in when acknowledged


class PushSubscription(Base):
    """Browser push subscription (Web Push) of a user."""
    __tablename__ = "push_subscriptions"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    endpoint: Mapped[str] = mapped_column(Text, unique=True)
    keys: Mapped[dict] = mapped_column(JSON, default=dict)
    agent: Mapped[str | None] = mapped_column(String(255))
    created: Mapped[datetime] = mapped_column(TS(), default=utcnow)
    last_ok: Mapped[datetime | None] = mapped_column(TS())


class PortLink(Base):
    """Documented cabling: what is plugged into a port of a switch/firewall (a host, another device or free text).
    Device-to-device links with target_port are shown on both devices' port lists."""
    __tablename__ = "port_links"
    id: Mapped[int] = mapped_column(primary_key=True)
    device_id: Mapped[int] = mapped_column(ForeignKey("network_devices.id", ondelete="CASCADE"), index=True)
    port: Mapped[str] = mapped_column(String(128))  # interface name (ifName / Sophos hardware name) – stable across reboots
    target_type: Mapped[str] = mapped_column(String(8))  # host | device | other
    target_id: Mapped[int | None] = mapped_column(Integer, index=True)
    target_port: Mapped[str | None] = mapped_column(String(128))  # port on the target device (uplinks)
    label: Mapped[str | None] = mapped_column(String(255))  # free text or note
    created: Mapped[datetime] = mapped_column(TS(), default=utcnow)


class EnrollToken(Base):
    """Token for registering hosts with the agent installer: limited lifetime and number of hosts."""
    __tablename__ = "enroll_tokens"
    id: Mapped[int] = mapped_column(primary_key=True)
    customer_id: Mapped[int | None] = mapped_column(Integer)  # enrolled hosts belong to this customer
    name: Mapped[str] = mapped_column(String(128))
    token_hash: Mapped[str] = mapped_column(String(128), unique=True)
    prefix: Mapped[str] = mapped_column(String(16))
    expires: Mapped[datetime] = mapped_column(TS())
    max_uses: Mapped[int] = mapped_column(Integer, default=1)
    uses: Mapped[int] = mapped_column(Integer, default=0)
    tags: Mapped[list] = mapped_column(JSON, default=list)
    monitor_only: Mapped[bool] = mapped_column(Boolean, default=False)
    require_approval: Mapped[bool] = mapped_column(Boolean, default=False)
    revoked: Mapped[bool] = mapped_column(Boolean, default=False)
    created_by: Mapped[str | None] = mapped_column(String(64))
    created: Mapped[datetime] = mapped_column(TS(), default=utcnow)
    last_used: Mapped[datetime | None] = mapped_column(TS())


class UserReport(Base):
    """Problem reported by a user through the "Hilfe" shortcut on a host (raises an alert event until marked done)."""
    __tablename__ = "user_reports"
    id: Mapped[int] = mapped_column(primary_key=True)
    host_id: Mapped[int | None] = mapped_column(ForeignKey("hosts.id", ondelete="SET NULL"), index=True)  # null = allgemeines Anliegen
    customer_id: Mapped[int | None] = mapped_column(ForeignKey("customers.id", ondelete="SET NULL"), index=True, default=None)
    event_id: Mapped[int | None] = mapped_column(Integer)
    source: Mapped[str | None] = mapped_column(String(128))  # Herkunft bei host-losen Tickets (z. B. Name der Website-API)
    created: Mapped[datetime] = mapped_column(TS(), default=utcnow)
    reporter: Mapped[str | None] = mapped_column(String(128))  # Windows/Linux account
    reporter_name: Mapped[str | None] = mapped_column(String(128))  # display name / entered name
    contact: Mapped[str | None] = mapped_column(String(128))
    scope: Mapped[str] = mapped_column(String(16), default="user")  # user | department | company
    short: Mapped[str] = mapped_column(String(160))
    details: Mapped[str | None] = mapped_column(Text)
    priority: Mapped[str] = mapped_column(String(16), default="normal")  # high | normal | low
    status: Mapped[str] = mapped_column(String(16), default="open")  # open | done
    done_at: Mapped[datetime | None] = mapped_column(TS())
    done_by: Mapped[str | None] = mapped_column(String(64))
    note: Mapped[str | None] = mapped_column(Text)


class ReportAttachment(Base):
    """Bild-Anhang (Screenshot) zu einem Ticket. Die Datei liegt unter /data/attachments/<report_id>/<id>.<ext>;
    in der DB stehen nur die Metadaten (Löschen des Tickets entfernt den Datensatz, Dateien werden best-effort gelöscht)."""
    __tablename__ = "report_attachments"
    id: Mapped[int] = mapped_column(primary_key=True)
    report_id: Mapped[int] = mapped_column(ForeignKey("user_reports.id", ondelete="CASCADE"), index=True)
    filename: Mapped[str] = mapped_column(String(200))
    content_type: Mapped[str] = mapped_column(String(64))
    size: Mapped[int] = mapped_column(Integer, default=0)
    created: Mapped[datetime] = mapped_column(TS(), default=utcnow)


class Document(Base):
    """Note/document of a customer (plain text or Markdown), grouped in folders."""
    __tablename__ = "documents"
    id: Mapped[int] = mapped_column(primary_key=True)
    customer_id: Mapped[int | None] = mapped_column(Integer, index=True)
    title: Mapped[str] = mapped_column(String(200))
    folder: Mapped[str | None] = mapped_column(String(200))
    format: Mapped[str] = mapped_column(String(16), default="markdown")  # markdown | text
    content: Mapped[str] = mapped_column(Text, default="")
    pinned: Mapped[bool] = mapped_column(Boolean, default=False)
    host_ids: Mapped[list] = mapped_column(JSON, default=list)  # optional links: shown on these hosts …
    device_ids: Mapped[list] = mapped_column(JSON, default=list)  # … and network devices
    version: Mapped[int] = mapped_column(Integer, default=1)  # optimistic locking: an edit based on an older version is refused
    created: Mapped[datetime] = mapped_column(TS(), default=utcnow)
    created_by: Mapped[str | None] = mapped_column(String(64))
    updated: Mapped[datetime] = mapped_column(TS(), default=utcnow)
    updated_by: Mapped[str | None] = mapped_column(String(64))


class DocumentVersion(Base):
    """Previous state of a document (kept for the last versions)."""
    __tablename__ = "document_versions"
    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), index=True)
    version: Mapped[int] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(String(200))
    content: Mapped[str] = mapped_column(Text, default="")
    saved: Mapped[datetime] = mapped_column(TS(), default=utcnow)
    saved_by: Mapped[str | None] = mapped_column(String(64))


class RssFeed(Base):
    """A subscribed RSS/Atom feed. Global (not tenant-bound) – e.g. CERT-Bund security advisories."""
    __tablename__ = "rss_feeds"
    id: Mapped[int] = mapped_column(primary_key=True)
    url: Mapped[str] = mapped_column(String(1024))
    title: Mapped[str | None] = mapped_column(String(512))     # feed title (from the feed, user may override)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created: Mapped[datetime] = mapped_column(TS(), default=utcnow)
    last_fetch: Mapped[datetime | None] = mapped_column(TS())
    last_status: Mapped[str | None] = mapped_column(String(300))  # "ok" or an error message
    etag: Mapped[str | None] = mapped_column(String(300))          # conditional-GET caching
    modified: Mapped[str | None] = mapped_column(String(300))


class RssItem(Base):
    """A single entry of a feed, archived permanently (pruned only after the retention window)."""
    __tablename__ = "rss_items"
    id: Mapped[int] = mapped_column(primary_key=True)
    feed_id: Mapped[int] = mapped_column(ForeignKey("rss_feeds.id", ondelete="CASCADE"), index=True)
    guid: Mapped[str] = mapped_column(String(1024), index=True)   # dedupe key per feed (guid, else link)
    title: Mapped[str | None] = mapped_column(Text)
    link: Mapped[str | None] = mapped_column(Text)
    summary: Mapped[str | None] = mapped_column(Text)
    author: Mapped[str | None] = mapped_column(String(300))
    categories: Mapped[list] = mapped_column(JSON, default=list)
    published: Mapped[datetime | None] = mapped_column(TS(), index=True)
    fetched_at: Mapped[datetime] = mapped_column(TS(), default=utcnow)


class RssKeyword(Base):
    """A term the feeds are watched for (e.g. a system in use). Global like the feeds."""
    __tablename__ = "rss_keywords"
    id: Mapped[int] = mapped_column(primary_key=True)
    term: Mapped[str] = mapped_column(String(120))
    notify: Mapped[str] = mapped_column(String(8), default="all")  # all | new ([NEU]) | update ([UPDATE]) | off (mark only)
    created: Mapped[datetime] = mapped_column(TS(), default=utcnow)


class RssHit(Base):
    """Entry matches keyword (filled when an entry arrives and when a keyword is added)."""
    __tablename__ = "rss_hits"
    item_id: Mapped[int] = mapped_column(ForeignKey("rss_items.id", ondelete="CASCADE"), primary_key=True)
    keyword_id: Mapped[int] = mapped_column(ForeignKey("rss_keywords.id", ondelete="CASCADE"), primary_key=True, index=True)


class RssRead(Base):
    """Entry read by a user after User.rss_read_until ("mark all read" moves that date and empties this list)."""
    __tablename__ = "rss_reads"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("rss_items.id", ondelete="CASCADE"), primary_key=True, index=True)
