import React from "react";
import { Activity, AlertTriangle, Bell, CheckCircle2, Coins, Database, Gauge, Radio, Server, Timer, UserCheck, Users, Wifi, WifiOff } from "lucide-react";
import { fmt } from "../api.js";
import { Badge, Card, CardHeader, EmptyState, PageHeader, Stat, StatusDot, UsageBar, asArray, cx } from "../ui.jsx";

const SEV = { critical: "crit", high: "crit", warning: "warn", info: "neutral" };

export default function Overview({ data }) {
  const f = data.fleet;
  const s = data.summary;
  const emps = asArray(data.employees);
  const loading = !data.source;
  const near = emps
    .map((e) => ({ e, p: Math.max(e.quota?.five_hour?.percent_used ?? -1, e.quota?.weekly?.percent_used ?? -1) }))
    .filter((x) => x.p >= 0)
    .sort((a, b) => b.p - a.p)
    .slice(0, 5);
  const models = asArray(data.models);
  const maxModel = Math.max(1, ...models.map((m) => m.total_tokens || 0));
  const h = data.telemetryHealth;

  return (
    <>
      <PageHeader eyebrow="Organization" title="Overview"
        description="Enrollment, reporting health and subscription limits across registered employees, with observed Claude Code consumption." />

      <div className="grid grid-cols-2 gap-4 md:grid-cols-3 xl:grid-cols-5">
        <Stat label="Registered" value={f?.registered ?? "Unknown"} icon={Users} loading={loading}
          hint={f ? `${f.pending_enrollment} awaiting enrollment` : undefined} />
        <Stat label="Connected" value={f?.connected ?? "Unknown"} icon={UserCheck} tone="ok" loading={loading}
          hint="Enrolled and reported at least once" />
        <Stat label="Reporting now" value={f?.recently_reporting ?? "Unknown"} icon={Wifi} tone="ok" loading={loading}
          hint="Fresh quota report" />
        <Stat label="Stale or offline" value={f?.stale_or_offline ?? "Unknown"} icon={WifiOff} tone={f?.stale_or_offline ? "warn" : undefined}
          loading={loading} hint="No recent report" />
        <Stat label="Near limits" value={f?.approaching_limits ?? "Unknown"} icon={Gauge} tone={f?.approaching_limits ? "crit" : undefined}
          loading={loading} hint="80% or more of a limit" />
      </div>

      <div className="mt-6 grid gap-6 lg:grid-cols-5">
        <Card className="lg:col-span-3">
          <CardHeader icon={Gauge} title="Highest subscription usage" description="Actual limits from each employee's Claude Code"
            actions={<a className="link text-sm" href="#/limits">All limits</a>} />
          {near.length === 0 ? (
            <EmptyState icon={Gauge} title="No quota reports yet">
              Limits appear after an enrolled employee's agent sends its first report.
            </EmptyState>
          ) : (
            <ul className="space-y-5">
              {near.map(({ e }) => (
                <li key={e.id}>
                  <div className="mb-2 flex items-center justify-between gap-3">
                    <div className="min-w-0">
                      <span className="font-medium">{e.full_name}</span>
                      <span className="ml-2 text-sm text-muted">{e.team}</span>
                    </div>
                    {e.quota?.freshness === "stale" && <Badge tone="warn">stale</Badge>}
                  </div>
                  <div className="grid gap-4 sm:grid-cols-2">
                    <UsageBar label="Five-hour" percent={e.quota?.five_hour?.percent_used} resetsAt={e.quota?.five_hour?.resets_at} state={e.quota?.five_hour?.state} />
                    <UsageBar label="Weekly" percent={e.quota?.weekly?.percent_used} resetsAt={e.quota?.weekly?.resets_at} state={e.quota?.weekly?.state} />
                  </div>
                </li>
              ))}
            </ul>
          )}
        </Card>

        <div className="space-y-6 lg:col-span-2">
          <Card>
            <CardHeader icon={Radio} title="Telemetry pipeline" description="Server-side components" />
            <ul className="space-y-3 text-sm">
              {[
                ["Enrollment database", h?.database, Database, h?.database_kind],
                ["Prometheus", h?.prometheus, Activity],
                ["OpenTelemetry Collector", h?.collector_scrape_up, Radio],
                ["Ingestion gateway", h?.gateway, Server],
              ].map(([label, ok, Icon, extra]) => (
                <li key={label} className="flex items-center gap-3">
                  <Icon size={15} className="text-muted" strokeWidth={1.75} />
                  <span>{label}{extra && <span className="text-muted"> · {extra}</span>}</span>
                  <span className="ml-auto flex items-center gap-2 text-xs text-muted">
                    <StatusDot tone={ok === true ? "ok" : ok === false ? "crit" : "neutral"} />
                    {ok === true ? "Healthy" : ok === false ? "Down" : "Unknown"}
                  </span>
                </li>
              ))}
            </ul>
          </Card>
          <Card>
            <CardHeader icon={Bell} title="Recent alerts" actions={<a className="link text-sm" href="#/settings">Configure</a>} />
            {asArray(data.alerts?.events).length === 0 ? (
              <div className="flex items-center gap-2 text-sm text-muted"><CheckCircle2 size={16} className="text-ok" /> No alerts in the last 7 days</div>
            ) : (
              <ul className="space-y-3">
                {asArray(data.alerts?.events).slice(0, 5).map((a) => (
                  <li key={a.id} className="flex gap-3 text-sm">
                    <AlertTriangle size={15} className={cx("mt-0.5 shrink-0", SEV[a.severity] === "crit" ? "text-crit" : SEV[a.severity] === "warn" ? "text-warn-ink" : "text-muted")} />
                    <div className="min-w-0">
                      <div className="leading-snug">{a.message}</div>
                      <div className="mt-0.5 text-xs text-muted">{fmt.rel(a.at)}</div>
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </Card>
        </div>
      </div>

      <h2 className="mb-1 mt-12 font-serif text-2xl font-medium">Observed consumption</h2>
      <p className="mb-5 text-sm text-muted">From Claude Code OpenTelemetry. Not subscription quota; cost is a list-price estimate, excl. tax.</p>
      <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
        <Stat label="Tokens to date" value={fmt.compact(s?.total_tokens)} icon={Activity} loading={loading} />
        <Stat label="Est. cost (USD)" value={fmt.usd(s?.estimated_cost_usd)} icon={Coins} loading={loading} hint="List price, excl. tax" />
        <Stat label="Sessions" value={s?.sessions ?? "Unknown"} icon={Timer} loading={loading} />
        <Stat label="Active accounts" value={s?.active_users ?? "Unknown"} icon={Users} loading={loading}
          hint={s ? `Last activity ${fmt.rel(s.last_activity, "unknown")}` : undefined} />
      </div>
      <Card className="mt-6">
        <CardHeader title="Tokens by model" description="Cumulative, all accounts"
          actions={<span className="text-xs text-muted">Detailed charts in Grafana</span>} />
        {models.length === 0 ? <EmptyState title="No telemetry yet" /> : (
          <ul className="space-y-4">
            {models.map((m) => (
              <li key={m.model}>
                <div className="mb-1.5 flex justify-between text-sm">
                  <span className="font-mono text-[13px]">{m.model}</span>
                  <span className="tabular text-muted">{fmt.num(m.total_tokens)} · {fmt.usd(m.estimated_cost_usd)}</span>
                </div>
                <div className="h-1.5 overflow-hidden rounded-full bg-subtle">
                  <div className="h-full rounded-full bg-accent/80" style={{ width: `${((m.total_tokens || 0) / maxModel) * 100}%` }} />
                </div>
              </li>
            ))}
          </ul>
        )}
      </Card>
    </>
  );
}
