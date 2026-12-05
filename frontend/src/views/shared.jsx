import React, { useEffect, useState } from "react";
import { Apple, CheckCircle2, Circle, Download, KeyRound, Laptop, Loader2, MonitorSmartphone, RefreshCw, ShieldOff, Terminal, UserX } from "lucide-react";
import { api, fmt } from "../api.js";
import { Badge, Banner, Button, ConfirmDialog, CopyField, Dialog, Segmented, UsageBar, cx } from "../ui.jsx";

export const REPORTING = {
  reporting: ["ok", "Reporting"],
  stale: ["warn", "Stale"],
  waiting_first_report: ["accent", "Awaiting first report"],
  not_enrolled: ["neutral", "Not enrolled"],
  revoked: ["crit", "Revoked"],
  offboarded: ["neutral", "Offboarded"],
  telemetry_only: ["neutral", "Telemetry only"],
};
export const ENROLLMENT = {
  registered: ["neutral", "Registered"],
  invited: ["accent", "Invited"],
  active: ["ok", "Active"],
  revoked: ["crit", "Revoked"],
  offboarded: ["neutral", "Offboarded"],
  mapped: ["neutral", "Mapped (legacy)"],
};

export function ReportingBadge({ value }) {
  const [tone, label] = REPORTING[value] || ["neutral", value || "Unknown"];
  return <Badge tone={tone} dot>{label}</Badge>;
}
export function EnrollmentBadge({ value }) {
  const [tone, label] = ENROLLMENT[value] || ["neutral", value || "Unknown"];
  return <Badge tone={tone}>{label}</Badge>;
}

export const osLabel = (os) => ({ windows: "Windows", macos: "macOS", linux: "Linux" }[os] || "—");

export const OS_OPTIONS = [
  { value: "windows", label: "Windows", icon: MonitorSmartphone },
  { value: "macos", label: "macOS", icon: Apple },
  { value: "linux", label: "Linux", icon: Laptop },
];

function Row({ label, children }) {
  return (
    <div className="flex items-start justify-between gap-4 py-2 text-sm">
      <span className="text-muted">{label}</span>
      <span className="text-right">{children}</span>
    </div>
  );
}

// Connection checklist for one employee (used by the wizard and the detail dialog).
const ENROLL_ERRORS = {
  email_mismatch: "Their Claude Code is signed in with a different account than the one registered. Ask them to sign in with their work account and run the same setup file again.",
  org_mismatch: "Their Claude account is not in the INGSOL organization. Check the account, or register the correct email.",
  domain: "Their email domain is not allowed for enrollment.",
  no_consent: "Monitoring was not authorized on their computer. They can run the same setup file again and type YES.",
};

// Real-time enrollment progress, from setup-file download to telemetry.
export function ConnectionChecklist({ emp }) {
  const inv = emp?.invitation || {};
  const enrolled = emp?.status === "active" || emp?.status === "revoked" || !!emp?.consent_at;
  const items = [
    ["Setup file downloaded", !!inv.downloaded_at || !!inv.last_seen_at || enrolled, inv.downloaded_at],
    ["Employee's computer reached the server", !!inv.last_seen_at || enrolled, inv.last_seen_at,
      inv.last_seen_ip ? `from ${inv.last_seen_ip}` : ""],
    ["Monitoring authorized and computer enrolled", enrolled, emp?.consent_at],
    ["First subscription-limits report", !!emp?.last_quota_at, emp?.last_quota_at],
    ["Telemetry received through the gateway", !!emp?.last_otel_at, emp?.last_otel_at],
    ["Claude account linked (UUID discovered)", !!emp?.account_uuid, null],
  ];
  const err = inv.last_error && (!emp?.consent_at || (inv.last_error_at || 0) > emp.consent_at) ? inv.last_error : null;
  return (
    <>
      <ul className="space-y-2.5">
        {items.map(([label, done, at, extra]) => (
          <li key={label} className="flex items-center gap-3 text-sm">
            {done ? <CheckCircle2 size={18} className="shrink-0 text-ok" /> : <Circle size={18} className="shrink-0 text-line" />}
            <span className={done ? "text-ink" : "text-muted"}>{label}</span>
            {done && at && <span className="ml-auto whitespace-nowrap text-xs text-muted">{fmt.rel(at)}{extra ? ` ${extra}` : ""}</span>}
          </li>
        ))}
      </ul>
      {err && (
        <div className="mt-4 rounded-control border border-warn/40 bg-warn/[0.08] p-3 text-[13px]">
          <div className="font-medium">Last attempt was refused {inv.last_error_at ? fmt.rel(inv.last_error_at) : ""}</div>
          <div className="mt-0.5 text-muted">{ENROLL_ERRORS[err] || `Reason: ${err}.`} The setup file is still valid.</div>
        </div>
      )}
    </>
  );
}

// Personalised onboarding package: OS instructions, command, script download.
export function OnboardingPackage({ pkg, emp, demo }) {
  const [os, setOs] = useState(pkg?.recommended_os || emp?.os || "windows");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  if (!pkg) return null;
  const pilot = pkg.network_mode === "ssh_tunnel_pilot";

  async function download() {
    setErr("");
    if (demo) { setErr("Demo mode: script download is disabled (no real invitation)."); return; }
    setBusy(true);
    try {
      const r = await api.onboardingScript(os, pkg.token);
      const blob = new Blob([r.script], { type: "application/octet-stream" });
      const a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = r.filename;
      a.click();
      URL.revokeObjectURL(a.href);
    } catch (e) { setErr(e.message); } finally { setBusy(false); }
  }

  return (
    <div className="space-y-5">
      <Banner tone="warn" title="Shown once: single-use invitation" icon={KeyRound}>
        Expires {fmt.time(pkg.token_expires_at)} ({fmt.until(pkg.token_expires_at)}). Send it to the employee through a private
        channel. It contains no admin, viewer or reporter credential; the employee's computer exchanges it for its own.
      </Banner>
      <Segmented value={os} onChange={setOs} options={OS_OPTIONS} ariaLabel="Operating system" />
      <ol className="space-y-2 text-sm">
        {(pkg.instructions?.[os] || []).map((s, i) => (
          <li key={i} className="flex gap-3">
            <span className="flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-subtle text-[11px] font-semibold text-muted">{i + 1}</span>
            <span className="leading-relaxed">{s}</span>
          </li>
        ))}
      </ol>
      {pilot ? (
        <>
          <CopyField label="1. SSH tunnel (pilot network path; keep it open)" value={pkg.tunnel_command} />
          <CopyField label={`2. Installation command (${os === "windows" ? "PowerShell" : "Terminal"})`}
            value={pkg.commands?.[os] || ""} multiline secret />
        </>
      ) : (
        <p className="text-sm text-muted">
          No SSH or command line needed: download the setup file below and send it to the employee privately
          (for example as a Teams or email attachment). It connects to the secure gateway at{" "}
          <code className="font-mono text-xs">{pkg.server}</code>
          {pkg.server_certificate_sha256 && <> and trusts only the Synergia server certificate (SHA-256{" "}
            <code className="font-mono text-xs">{pkg.server_certificate_sha256.slice(0, 16)}…</code>)</>}.
        </p>
      )}
      <div className="flex flex-wrap items-center gap-3">
        <Button icon={Download} loading={busy} onClick={download}>
          Download {pkg.setup_files?.[os] || (os === "windows" ? "Synergia-Setup.cmd" : "synergia-setup.sh")}
        </Button>
        <span className="text-xs text-muted">
          {os === "windows" ? "One file: the employee double-clicks it." : "One file: the employee runs it with bash."} Contains this
          single-use invitation.
        </span>
      </div>
      {err && <p className="text-sm text-crit-ink">{err}</p>}
    </div>
  );
}

// Detail dialog with status and admin actions.
export function EmployeeDialog({ emp: initial, open, onClose, live, isAdmin, reload }) {
  const [emp, setEmp] = useState(initial);
  const [pkg, setPkg] = useState(null);
  const [confirm, setConfirm] = useState(null);
  const [purge, setPurge] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  useEffect(() => { setEmp(initial); setPkg(null); setErr(""); setPurge(false); }, [initial]);
  if (!emp) return null;
  const canAct = live && isAdmin && emp.status !== "offboarded";

  async function run(fn, after) {
    setBusy(true); setErr("");
    try { const r = await fn(); after?.(r); reload?.(); if (live) setEmp(await api.employee(emp.id)); }
    catch (e) { setErr(e.message); }
    finally { setBusy(false); setConfirm(null); }
  }

  const q = emp.quota || {};
  return (
    <>
      <Dialog open={open} onClose={onClose} wide title={emp.full_name}
        description={[emp.team, emp.email, emp.os && osLabel(emp.os)].filter(Boolean).join(" · ")}>
        <div className="grid gap-6 md:grid-cols-2">
          <div>
            <h3 className="mb-2 text-xs font-medium uppercase tracking-[0.1em] text-muted">Status</h3>
            <div className="divide-y divide-line">
              <Row label="Enrollment"><EnrollmentBadge value={emp.status} /></Row>
              <Row label="Reporting"><ReportingBadge value={emp.reporting} /></Row>
              <Row label="Monitoring consent">{emp.consent_status === "granted" ? `Granted ${fmt.short(emp.consent_at)}` : emp.consent_status}</Row>
              <Row label="Last successful report">{fmt.rel(emp.last_report_at)}</Row>
              <Row label="Quota agent">{emp.last_quota_at ? fmt.rel(emp.last_quota_at) : "Not connected"}</Row>
              <Row label="Telemetry">{emp.last_otel_at ? fmt.rel(emp.last_otel_at) : "Not received"}</Row>
              <Row label="Credential expires">{emp.credential ? fmt.short(emp.credential.expires_at) : "No active credential"}</Row>
              {emp.invitation && <Row label="Invitation">{emp.invitation.state} · expires {fmt.short(emp.invitation.expires_at)}</Row>}
              <Row label="Account UUID">{emp.account_uuid ? <code className="font-mono text-xs">{emp.account_uuid.slice(0, 13)}…</code> : "Not yet discovered"}</Row>
              {emp.last_rejection && <Row label="Last rejection"><span className="text-crit-ink">{emp.last_rejection} · {fmt.rel(emp.last_rejection_at)}</span></Row>}
            </div>
          </div>
          <div className="space-y-5">
            <div>
              <h3 className="mb-3 text-xs font-medium uppercase tracking-[0.1em] text-muted">Subscription limits (actual)</h3>
              <div className="space-y-4">
                <UsageBar label="Five-hour session" percent={q.five_hour?.percent_used} resetsAt={q.five_hour?.resets_at} state={q.five_hour?.state}
                  sublabel={q.five_hour?.state === "reset_since_observation" && <Badge tone="neutral">reset since last report</Badge>} />
                <UsageBar label="Weekly (all models)" percent={q.weekly?.percent_used} resetsAt={q.weekly?.resets_at} state={q.weekly?.state} />
                {q.freshness === "stale" && <Badge tone="warn">Last report {fmt.rel(q.observed_at)}</Badge>}
              </div>
            </div>
            <div>
              <h3 className="mb-3 text-xs font-medium uppercase tracking-[0.1em] text-muted">Connection</h3>
              <ConnectionChecklist emp={emp} />
            </div>
          </div>
        </div>
        {pkg && <div className="mt-6 border-t border-line pt-6"><OnboardingPackage pkg={pkg} emp={emp} /></div>}
        {err && <p className="mt-4 text-sm text-crit-ink">{err}</p>}
        <div className="mt-6 flex flex-wrap gap-2 border-t border-line pt-5">
          {!canAct && <p className="text-sm text-muted">{live ? "Administrator key required for actions." : "Actions are disabled in demo mode."}</p>}
          {canAct && <>
            <Button icon={RefreshCw} loading={busy && !confirm} onClick={() => run(() => api.regenerateInvite(emp.id), (r) => setPkg(r.onboarding))}>
              Regenerate invitation
            </Button>
            {emp.status !== "revoked" && (
              <Button variant="danger" icon={ShieldOff} onClick={() => setConfirm("revoke")}>Revoke access</Button>
            )}
            <Button variant="danger" icon={UserX} onClick={() => setConfirm("offboard")}>Offboard</Button>
          </>}
        </div>
      </Dialog>
      <ConfirmDialog open={confirm === "revoke"} onClose={() => setConfirm(null)} danger busy={busy}
        title={`Revoke access for ${emp.full_name}?`} confirmLabel="Revoke access"
        onConfirm={() => run(() => api.revokeEmployee(emp.id))}>
        The reporter credential and any open invitation stop working immediately. Reports from this computer will be
        rejected until you regenerate an invitation and the employee reinstalls. History is kept.
      </ConfirmDialog>
      <ConfirmDialog open={confirm === "offboard"} onClose={() => setConfirm(null)} danger busy={busy}
        title={`Offboard ${emp.full_name}?`} confirmLabel="Offboard"
        onConfirm={() => run(() => api.offboardEmployee(emp.id, purge), onClose)}>
        <p>Revokes all access, unlinks the Claude account and frees the email for re-registration.</p>
        <label className="mt-4 flex items-start gap-2 text-ink">
          <input type="checkbox" className="mt-0.5 accent-[rgb(var(--c-accent))]" checked={purge} onChange={(e) => setPurge(e.target.checked)} />
          <span>Also delete this employee's quota history and alerts (cannot be undone).</span>
        </label>
      </ConfirmDialog>
    </>
  );
}

export function Spinner() { return <Loader2 size={16} className="animate-spin text-muted" />; }
export { Terminal, cx };
