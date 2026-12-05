import React, { useEffect, useState } from "react";
import { CheckCircle2, CircleHelp, Network, RefreshCw, ShieldAlert, XCircle, AlertTriangle } from "lucide-react";
import { api, fmt } from "../api.js";
import { Badge, Button, Card, CardHeader, asArray, cx } from "../ui.jsx";

const ICON = {
  ok: [CheckCircle2, "text-ok"], warn: [AlertTriangle, "text-warn-ink"], fail: [XCircle, "text-crit"],
  unknown: [CircleHelp, "text-muted"],
};

function demoReadiness() {
  const now = Math.floor(Date.now() / 1000);
  return {
    ready: true, gateway_url: "https://192.168.70.32:8443", as_of: now, provisioned_at: now - 86400,
    checks: [
      { id: "gateway", label: "Secure gateway", status: "ok", detail: "https://192.168.70.32:8443 answers over HTTPS with the pinned certificate." },
      { id: "certificate", label: "Server certificate", status: "ok", detail: "Pinned in every setup file; valid 820 more days (IP Address:192.168.70.32)." },
      { id: "networks", label: "Approved office networks", status: "ok", detail: "Any computer on 192.168.20.0/24, 192.168.70.0/24 can enroll. No per-employee setup." },
      { id: "firewall", label: "Server firewall", status: "ok", detail: "Port 8443 open to the approved networks only." },
      { id: "activity", label: "Connections from office computers", status: "ok", detail: "Reached the gateway from 192.168.20.0/24, 192.168.70.0/24." },
    ],
    networks: [
      { cidr: "192.168.20.0/24", last_seen_at: now - 300, last_seen_ip: "192.168.20.41" },
      { cidr: "192.168.70.0/24", last_seen_at: now - 120, last_seen_ip: "192.168.70.55" },
    ],
    recent_refusals: [{ ip: "10.8.0.12", at: now - 5400 }],
  };
}

export function useReadiness(live, demo) {
  const [r, setR] = useState(null);
  const [err, setErr] = useState("");
  const [tick, setTick] = useState(0);
  useEffect(() => {
    if (demo) { setR(demoReadiness()); return undefined; }
    if (!live) return undefined;
    let stop = false;
    const load = async () => {
      try { const x = await api.onboardingReadiness(); if (!stop) { setR(x); setErr(""); } }
      catch (e) { if (!stop) setErr(e.message); }
    };
    load();
    const t = setInterval(load, 15000);
    return () => { stop = true; clearInterval(t); };
  }, [live, demo, tick]);
  return [r, err, () => setTick((n) => n + 1)];
}

// Is the server ready for employees to run their setup file? Diagnostics without commands per employee.
export function OnboardingReadiness({ live, demo, isAdmin, compact = false }) {
  const [r, err, refresh] = useReadiness(live, demo);
  const [open, setOpen] = useState(!compact);
  const nets = asArray(r?.networks);
  const refusals = asArray(r?.recent_refusals);
  const failing = asArray(r?.checks).filter((c) => c.status === "fail");
  return (
    <Card>
      <CardHeader icon={Network} title="Onboarding readiness"
        description={r ? <>Employees connect to <code className="font-mono text-xs">{r.gateway_url}</code> from an approved office network.</> : "Gateway, certificate, approved networks and firewall."}
        actions={
          <div className="flex items-center gap-2">
            {r && (r.ready ? <Badge tone="ok" dot>Ready for employees</Badge> : <Badge tone="crit" dot>Not ready</Badge>)}
            {!r && !err && <Badge>Checking…</Badge>}
            {live && <Button variant="ghost" icon={RefreshCw} onClick={refresh} aria-label="Refresh readiness">Refresh</Button>}
          </div>
        } />
      {err && <p className="text-sm text-crit-ink">{err}</p>}
      {!live && !demo && <p className="text-sm text-muted">Connect with an API key to see the server's readiness.</p>}
      {r && compact && !open && (
        <div className="flex flex-wrap items-center justify-between gap-3 text-sm">
          <span className="text-muted">
            {r.ready ? `Approved networks: ${nets.map((n) => n.cidr).join(", ")}. Nothing to configure per employee.`
              : `${failing.length} check${failing.length === 1 ? "" : "s"} need attention: ${failing.map((c) => c.label).join(", ")}.`}
          </span>
          <button className="link text-sm" onClick={() => setOpen(true)}>Show details</button>
        </div>
      )}
      {r && open && (
        <div className="space-y-6">
          <ul className="space-y-3">
            {asArray(r.checks).map((c) => {
              const [Icon, color] = ICON[c.status] || ICON.unknown;
              return (
                <li key={c.id} className="flex gap-3 text-sm">
                  <Icon size={18} className={cx("mt-0.5 shrink-0", color)} />
                  <div className="min-w-0">
                    <div className="font-medium">{c.label}</div>
                    <div className="text-muted">{c.detail}</div>
                    {c.action && c.status !== "ok" && <div className="mt-1 text-[13px] text-accent-ink">{c.action}</div>}
                  </div>
                </li>
              );
            })}
          </ul>
          {nets.length > 0 && (
            <div>
              <div className="label mb-2">Approved office networks</div>
              <div className="grid gap-2 sm:grid-cols-2">
                {nets.map((n) => (
                  <div key={n.cidr} className="rounded-control border border-line px-3 py-2 text-sm">
                    <div className="font-mono text-[13px]">{n.cidr}</div>
                    <div className="text-xs text-muted">
                      {n.last_seen_at ? <>Last office connection {fmt.rel(n.last_seen_at)}{n.last_seen_ip && ` from ${n.last_seen_ip}`}</> : "No connection from this network yet"}
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )}
          {isAdmin && (
            <div>
              <div className="label mb-2">Computers outside the approved networks (last 7 days)</div>
              {refusals.length === 0 ? <p className="text-sm text-muted">None. Every computer that reached the server was on an approved network.</p> : (
                <>
                  <ul className="space-y-1.5 text-sm">
                    {refusals.slice(0, 8).map((x, i) => (
                      <li key={i} className="flex items-center gap-2">
                        <ShieldAlert size={15} className="shrink-0 text-warn-ink" />
                        <span className="font-mono text-[13px]">{x.ip}</span>
                        <span className="text-muted">refused {fmt.rel(x.at)}</span>
                      </li>
                    ))}
                  </ul>
                  <p className="mt-2 text-xs text-muted">
                    These computers were told they are not on an office network. If the employee is at the office on a network that
                    should be allowed, add it once on the server with <code className="font-mono">deploy/provision-server.sh --network &lt;subnet&gt;</code>.
                    Their setup file stays valid in the meantime.
                  </p>
                </>
              )}
            </div>
          )}
          {compact && <button className="link text-sm" onClick={() => setOpen(false)}>Hide details</button>}
        </div>
      )}
    </Card>
  );
}
