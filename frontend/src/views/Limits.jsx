import React, { useState } from "react";
import { Activity, ChevronDown, ChevronUp, Gauge, History, Info } from "lucide-react";
import { api, fmt } from "../api.js";
import { Badge, Banner, Button, Card, CardHeader, EmptyState, LineChart, Loading, PageHeader, Table, Td, Th, UsageBar, asArray, cx } from "../ui.jsx";

const C = { five: "rgb(var(--c-accent))", weekly: "rgb(var(--c-ink) / 0.5)", max: "rgb(var(--c-ink) / 0.45)" };

function demoAccounts(data) {
  return asArray(data.employees).filter((e) => e.quota?.observed_at).map((e) => ({
    label: e.full_name, team: e.team, email_masked: e.email, subscription_type: e.subscription_type,
    observed_at: e.quota.observed_at, age_seconds: Math.floor(Date.now() / 1000) - e.quota.observed_at, freshness: e.quota.freshness,
    employee_id: e.id, enrollment_status: e.status,
    limits: [
      e.quota.five_hour && { kind: "session", label: "Five-hour session", ...e.quota.five_hour },
      e.quota.weekly && { kind: "weekly_all", label: "Weekly (all models)", ...e.quota.weekly },
    ].filter(Boolean),
  }));
}

function AccountCard({ a, demo }) {
  const [open, setOpen] = useState(false);
  const [hist, setHist] = useState(null);
  const [err, setErr] = useState("");
  async function toggle() {
    setOpen((o) => !o);
    if (hist || demo || !a.employee_id) return;
    try { setHist(await api.quotaHistory(a.employee_id, 168)); } catch (e) { setErr(e.message); }
  }
  const pts = (kind) => asArray(hist?.points).map((p) => ({ t: p.observed_at, v: p.limits.find((l) => l.kind === kind)?.percent ?? null }));
  return (
    <Card>
      <div className="mb-5 flex items-start justify-between gap-3">
        <div className="min-w-0">
          <div className="truncate font-medium">{a.label || a.email_masked}</div>
          <div className="truncate text-xs text-muted">{[a.team, a.label ? a.email_masked : null, a.subscription_type].filter(Boolean).join(" · ")}</div>
        </div>
        <Badge tone={a.freshness === "fresh" ? "ok" : "warn"} dot title={`Observed ${fmt.time(a.observed_at)}`}>
          {a.freshness === "fresh" ? "Fresh" : "Stale"} · {fmt.rel(a.observed_at)}
        </Badge>
      </div>
      <div className="space-y-5">
        {asArray(a.limits).map((l) => (
          <UsageBar key={l.kind} label={l.label} percent={l.percent_used} state={l.state}
            resetsAt={l.state === "reset_since_observation" ? null : l.resets_at}
            sublabel={<>
              {l.state === "reset_since_observation" && <span>Reset since last report{l.last_reported_percent != null && ` (was ${Math.round(l.last_reported_percent)}%)`}; awaiting next report</span>}
              {l.state === "stale" && <Badge tone="warn">stale value</Badge>}
            </>} />
        ))}
        {asArray(a.limits).length === 0 && <p className="text-sm text-muted">No limits in the last report.</p>}
      </div>
      {a.extra_usage?.is_enabled && <p className="mt-4 text-xs text-muted">Extra usage enabled · utilization {fmt.pct(a.extra_usage.utilization)}</p>}
      {a.employee_id && !demo && (
        <button onClick={toggle} className="mt-5 flex items-center gap-1.5 text-[13px] text-accent-ink hover:underline">
          <History size={14} /> {open ? "Hide" : "Show"} 7-day history {open ? <ChevronUp size={14} /> : <ChevronDown size={14} />}
        </button>
      )}
      {open && (
        <div className="mt-4">
          {err ? <p className="text-sm text-crit-ink">{err}</p> : !hist ? <Loading rows={2} /> : (
            <>
              <LineChart threshold={90} series={[{ label: "Five-hour", color: C.five, points: pts("session") }, { label: "Weekly", color: C.weekly, points: pts("weekly_all") }]} />
              {asArray(hist.reset_events).length > 0 && (
                <p className="mt-2 text-xs text-muted">{hist.reset_events.length} reset{hist.reset_events.length > 1 ? "s" : ""} observed; last at {fmt.short(hist.reset_events.at(-1).reset_at)}.</p>
              )}
            </>
          )}
        </div>
      )}
    </Card>
  );
}

export default function Limits({ data }) {
  const demo = data.source === "demo";
  const accounts = demo ? demoAccounts(data) : asArray(data.quotaActual?.accounts);
  const series = asArray(data.trend?.series);
  const w = data.windows;
  return (
    <>
      <PageHeader eyebrow="Subscription" title="Limits"
        description="Actual five-hour and weekly Claude subscription limits, reported by each employee's own Claude Code. Observed consumption is shown separately below." />
      <Banner tone="neutral" icon={Info}>
        Limits are per account. Unused quota of one employee cannot be transferred to another.
        Stale reports are marked, and a limit whose reset time has passed shows Unknown until the next report.
      </Banner>

      <Card className="mt-6">
        <CardHeader icon={Gauge} title="Organization trend" description="Hourly average and peak across reporting accounts, last 7 days" />
        {!data.source ? <Loading rows={3} /> : (
          <div className="grid gap-8 md:grid-cols-2">
            <div>
              <div className="mb-2 text-[13px] font-medium">Five-hour session</div>
              <LineChart threshold={90} series={[
                { label: "Average", color: C.five, points: series.map((s) => ({ t: s.t, v: s.five_hour?.avg })) },
                { label: "Peak", color: C.max, points: series.map((s) => ({ t: s.t, v: s.five_hour?.max })) },
              ]} />
            </div>
            <div>
              <div className="mb-2 text-[13px] font-medium">Weekly (all models)</div>
              <LineChart threshold={90} series={[
                { label: "Average", color: C.five, points: series.map((s) => ({ t: s.t, v: s.weekly?.avg })) },
                { label: "Peak", color: C.max, points: series.map((s) => ({ t: s.t, v: s.weekly?.max })) },
              ]} />
            </div>
          </div>
        )}
      </Card>

      <h2 className="mb-4 mt-10 font-serif text-2xl font-medium">By account</h2>
      {!data.source ? <Loading rows={4} /> : accounts.length === 0 ? (
        <Card><EmptyState icon={Gauge} title="No quota reports yet">
          Reports arrive after an employee completes enrollment on their computer. See the <a className="link" href="#/enrollment">Enrollment</a> page.
        </EmptyState></Card>
      ) : (
        <div className="grid gap-5 md:grid-cols-2">
          {accounts.map((a, i) => <AccountCard key={(a.email_masked || "") + i} a={a} demo={demo} />)}
        </div>
      )}

      <h2 className="mb-1 mt-12 font-serif text-2xl font-medium">Observed consumption</h2>
      <p className="mb-5 text-sm text-muted">OpenTelemetry token counts in rolling windows. Not subscription quota: Anthropic publishes no token budget for these limits.</p>
      <Card padded={false}>
        {!w ? <div className="p-6">{data.source ? <EmptyState icon={Activity} title="Consumption unavailable">Prometheus did not answer; values are Unknown.</EmptyState> : <Loading />}</div> : (
          <Table>
            <thead><tr><Th>Account</Th><Th align="right">Tokens · 5 h</Th><Th align="right">Est. cost · 5 h</Th><Th align="right">Tokens · 7 d</Th><Th align="right">Est. cost · 7 d</Th></tr></thead>
            <tbody>
              {asArray(w.users).map((u) => (
                <tr key={u.account_uuid}>
                  <Td>{u.label || <code className="font-mono text-xs text-muted">{String(u.account_uuid).slice(0, 13)}…</code>}<span className="ml-2 text-xs text-muted">{u.team}</span></Td>
                  <Td align="right">{fmt.num(u.tokens_5h)}</Td><Td align="right">{fmt.usd(u.cost_usd_5h)}</Td>
                  <Td align="right">{fmt.num(u.tokens_7d)}</Td><Td align="right">{fmt.usd(u.cost_usd_7d)}</Td>
                </tr>
              ))}
              <tr className={cx("bg-subtle/40 font-medium")}>
                <Td>All accounts</Td>
                <Td align="right">{fmt.num(w.org?.tokens_5h)}</Td><Td align="right">{fmt.usd(w.org?.cost_usd_5h)}</Td>
                <Td align="right">{fmt.num(w.org?.tokens_7d)}</Td><Td align="right">{fmt.usd(w.org?.cost_usd_7d)}</Td>
              </tr>
            </tbody>
          </Table>
        )}
      </Card>
    </>
  );
}
