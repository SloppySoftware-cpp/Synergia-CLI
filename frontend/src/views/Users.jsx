import React, { useMemo, useState } from "react";
import { ArrowDownUp, Link2, Search, Users as UsersIcon } from "lucide-react";
import { api, fmt } from "../api.js";
import { Badge, Button, Card, CardHeader, Dialog, EmptyState, Field, Loading, PageHeader, Table, Td, Th, UsageBar, asArray, cx, usageTone } from "../ui.jsx";
import { EmployeeDialog, EnrollmentBadge, REPORTING, ReportingBadge } from "./shared.jsx";

const SORTS = {
  name: (a, b) => a.full_name.localeCompare(b.full_name),
  five_hour: (a, b) => (b.quota?.five_hour?.percent_used ?? -1) - (a.quota?.five_hour?.percent_used ?? -1),
  weekly: (a, b) => (b.quota?.weekly?.percent_used ?? -1) - (a.quota?.weekly?.percent_used ?? -1),
  tokens: (a, b) => (b._tokens ?? -1) - (a._tokens ?? -1),
  last_report: (a, b) => (b.last_report_at ?? 0) - (a.last_report_at ?? 0),
};

function Pct({ slot }) {
  const p = slot?.percent_used;
  if (p === null || p === undefined) return <span className="text-muted">Unknown</span>;
  const tone = usageTone(p);
  return (
    <div className="w-[92px]">
      <div className="mb-1 flex justify-between text-[13px]">
        <span className={cx("font-semibold tabular", tone === "crit" && "text-crit-ink", tone === "warn" && "text-warn-ink")}>{Math.round(p)}%</span>
        <span className="tabular text-muted">{Math.round(100 - p)}% left</span>
      </div>
      <UsageBar compact percent={p} state={slot.state} label="usage" />
    </div>
  );
}

export default function Users({ data, live, isAdmin, reload }) {
  const [q, setQ] = useState("");
  const [team, setTeam] = useState("");
  const [status, setStatus] = useState("");
  const [usage, setUsage] = useState("");
  const [sort, setSort] = useState("five_hour");
  const [open, setOpen] = useState(null);
  const [mapping, setMapping] = useState(null);

  const tokensByUuid = useMemo(() => Object.fromEntries(asArray(data.usageUsers).map((u) => [u.account_uuid, u])), [data.usageUsers]);
  const win = useMemo(() => Object.fromEntries(asArray(data.windows?.users).map((u) => [u.account_uuid, u])), [data.windows]);
  const emps = asArray(data.employees).map((e) => ({ ...e, _tokens: tokensByUuid[e.account_uuid]?.total_tokens ?? null, _7d: win[e.account_uuid]?.tokens_7d ?? null }));
  const teams = [...new Set(emps.map((e) => e.team).filter(Boolean))].sort();
  const mappedUuids = new Set(emps.map((e) => e.account_uuid).filter(Boolean));
  const unmapped = asArray(data.usageUsers).filter((u) => !mappedUuids.has(u.account_uuid) && !u.enrolled);

  const rows = emps
    .filter((e) => !q || [e.full_name, e.email, e.team, e.employee_code].join(" ").toLowerCase().includes(q.toLowerCase()))
    .filter((e) => !team || e.team === team)
    .filter((e) => !status || e.reporting === status)
    .filter((e) => {
      if (!usage) return true;
      const m = Math.max(e.quota?.five_hour?.percent_used ?? -1, e.quota?.weekly?.percent_used ?? -1);
      return usage === "unknown" ? m < 0 : m >= Number(usage);
    })
    .sort(SORTS[sort]);

  const loading = !data.source;
  return (
    <>
      <PageHeader eyebrow="People" title="Users"
        description="Each registered employee's actual five-hour and weekly limits, observed consumption and reporting status." />
      <Card padded={false}>
        <div className="flex flex-wrap items-end gap-3 border-b border-line p-4">
          <div className="relative min-w-[220px] flex-1">
            <Search size={15} className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-muted" />
            <input className="input pl-9" placeholder="Search name, email, team or ID" value={q} onChange={(e) => setQ(e.target.value)} aria-label="Search users" />
          </div>
          <select className="input w-auto" value={team} onChange={(e) => setTeam(e.target.value)} aria-label="Team">
            <option value="">All teams</option>
            {teams.map((t) => <option key={t}>{t}</option>)}
          </select>
          <select className="input w-auto" value={status} onChange={(e) => setStatus(e.target.value)} aria-label="Reporting status">
            <option value="">Any status</option>
            {Object.entries(REPORTING).map(([k, [, l]]) => <option key={k} value={k}>{l}</option>)}
          </select>
          <select className="input w-auto" value={usage} onChange={(e) => setUsage(e.target.value)} aria-label="Usage">
            <option value="">Any usage</option>
            <option value="80">80% or more</option>
            <option value="90">90% or more</option>
            <option value="100">At limit</option>
            <option value="unknown">Unknown</option>
          </select>
          <label className="flex items-center gap-2 text-sm text-muted">
            <ArrowDownUp size={14} />
            <select className="input w-auto" value={sort} onChange={(e) => setSort(e.target.value)} aria-label="Sort by">
              <option value="five_hour">Five-hour usage</option>
              <option value="weekly">Weekly usage</option>
              <option value="tokens">Observed tokens</option>
              <option value="last_report">Last report</option>
              <option value="name">Name</option>
            </select>
          </label>
        </div>
        {loading ? <div className="p-6"><Loading rows={5} /></div> : rows.length === 0 ? (
          <EmptyState icon={UsersIcon} title={emps.length ? "No users match these filters" : "No employees registered yet"}
            action={!emps.length && <a href="#/enrollment"><Button variant="primary">Register an employee</Button></a>}>
            {emps.length ? "Clear a filter to see more." : "Register employees on the Enrollment page to monitor their limits."}
          </EmptyState>
        ) : (
          <Table>
            <thead>
              <tr>
                <Th>Employee</Th><Th>Plan</Th><Th>Five-hour</Th><Th>Resets</Th><Th>Weekly</Th><Th>Resets</Th>
                <Th align="right">Tokens 7 d</Th><Th align="right">Tokens total</Th><Th>Last report</Th><Th>Status</Th>
              </tr>
            </thead>
            <tbody>
              {rows.map((e) => (
                <tr key={e.id} onClick={() => setOpen(e)} className="cursor-pointer transition-colors hover:bg-subtle/50"
                  tabIndex={0} onKeyDown={(ev) => ev.key === "Enter" && setOpen(e)}>
                  <Td>
                    <div className="whitespace-nowrap font-medium">{e.full_name}</div>
                    <div className="whitespace-nowrap text-xs text-muted">{e.team || "No team"}</div>
                  </Td>
                  <Td><span className="capitalize text-muted">{e.subscription_type || "Unknown"}</span></Td>
                  <Td><Pct slot={e.quota?.five_hour} /></Td>
                  <Td className="whitespace-nowrap text-[13px] text-muted">{e.quota?.five_hour?.state === "reset_since_observation" ? "Reset" : fmt.until(e.quota?.five_hour?.resets_at)}</Td>
                  <Td><Pct slot={e.quota?.weekly} /></Td>
                  <Td className="whitespace-nowrap text-[13px] text-muted">{fmt.until(e.quota?.weekly?.resets_at)}</Td>
                  <Td align="right">{fmt.compact(e._7d)}</Td>
                  <Td align="right">{fmt.compact(e._tokens)}</Td>
                  <Td className="whitespace-nowrap text-[13px] text-muted">{fmt.rel(e.last_report_at)}</Td>
                  <Td><div className="flex flex-col items-start gap-1"><ReportingBadge value={e.reporting} />{e.status !== "active" && <EnrollmentBadge value={e.status} />}</div></Td>
                </tr>
              ))}
            </tbody>
          </Table>
        )}
        <div className="border-t border-line px-4 py-3 text-xs text-muted">
          Percentages are actual subscription limits. Token counts are observed OpenTelemetry consumption and cannot be converted into quota. Unknown is never shown as zero.
        </div>
      </Card>

      {unmapped.length > 0 && (
        <Card className="mt-6">
          <CardHeader icon={Link2} title="Telemetry accounts without an employee"
            description="Seen in OpenTelemetry but not linked to a registered employee. Linking happens automatically when an enrolled employee's computer reports." />
          <Table>
            <thead><tr><Th>Account UUID</Th><Th align="right">Tokens</Th><Th align="right">Est. cost</Th><Th align="right">Sessions</Th><Th /></tr></thead>
            <tbody>
              {unmapped.map((u) => (
                <tr key={u.account_uuid}>
                  <Td><code className="font-mono text-xs">{u.account_uuid}</code></Td>
                  <Td align="right">{fmt.num(u.total_tokens)}</Td>
                  <Td align="right">{fmt.usd(u.estimated_cost_usd)}</Td>
                  <Td align="right">{u.sessions ?? "Unknown"}</Td>
                  <Td align="right">{live && isAdmin && <Button size="sm" onClick={() => setMapping(u)}>Map manually</Button>}</Td>
                </tr>
              ))}
            </tbody>
          </Table>
        </Card>
      )}

      <EmployeeDialog emp={open} open={!!open} onClose={() => setOpen(null)} live={live} isAdmin={isAdmin} reload={reload} />
      <MapDialog account={mapping} onClose={() => setMapping(null)} reload={reload} />
    </>
  );
}

function MapDialog({ account, onClose, reload }) {
  const [label, setLabel] = useState("");
  const [team, setTeam] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  if (!account) return null;
  async function save() {
    setBusy(true); setErr("");
    try { await api.enroll({ account_uuid: account.account_uuid, label, team }); reload(); onClose(); }
    catch (e) { setErr(e.message); } finally { setBusy(false); }
  }
  return (
    <Dialog open onClose={onClose} title="Map telemetry account" description="Legacy label mapping. Prefer full enrollment, which links accounts automatically."
      footer={<><Button onClick={onClose}>Cancel</Button><Button variant="primary" loading={busy} onClick={save} disabled={!label}>Save mapping</Button></>}>
      <div className="space-y-4">
        <Field label="Account UUID"><input className="input font-mono text-xs" value={account.account_uuid} readOnly /></Field>
        <Field label="Name" required><input className="input" value={label} onChange={(e) => setLabel(e.target.value)} /></Field>
        <Field label="Team"><input className="input" value={team} onChange={(e) => setTeam(e.target.value)} /></Field>
        {err && <p className="text-sm text-crit-ink">{err}</p>}
        <Badge tone="neutral">Mapped accounts have no reporter credential and no quota agent.</Badge>
      </div>
    </Dialog>
  );
}
