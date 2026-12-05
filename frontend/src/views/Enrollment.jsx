import React, { useEffect, useState } from "react";
import { ArrowLeft, ArrowRight, Check, ClipboardList, Eye, KeyRound, PlugZap, ShieldCheck, UserPlus } from "lucide-react";
import { api, fmt } from "../api.js";
import { Badge, Banner, Button, Card, CardHeader, EmptyState, Field, PageHeader, Segmented, Table, Td, Th, asArray, cx } from "../ui.jsx";
import { ConnectionChecklist, EmployeeDialog, EnrollmentBadge, OS_OPTIONS, OnboardingPackage, ReportingBadge, osLabel } from "./shared.jsx";
import { OnboardingReadiness } from "./Readiness.jsx";

const STEPS = [
  { title: "Employee information", icon: ClipboardList },
  { title: "Account and authorization", icon: ShieldCheck },
  { title: "Generate invitation", icon: KeyRound },
  { title: "Install and verify", icon: PlugZap },
];
const EMPTY = { full_name: "", email: "", employee_code: "", team: "", subscription_type: "team", os: "windows",
  hostname: "", account_uuid: "", informed: false };

function Stepper({ step }) {
  return (
    <ol className="mb-8 grid grid-cols-2 gap-3 md:grid-cols-4">
      {STEPS.map((s, i) => {
        const done = i < step, active = i === step;
        return (
          <li key={s.title} className={cx("flex items-center gap-3 rounded-control border px-3 py-2.5 transition-colors",
            active ? "border-accent/40 bg-accent/[0.06]" : "border-line bg-card")}>
            <span className={cx("flex h-7 w-7 shrink-0 items-center justify-center rounded-full text-xs font-semibold",
              done ? "bg-ok text-white" : active ? "bg-accent text-white" : "bg-subtle text-muted")}>
              {done ? <Check size={14} /> : i + 1}
            </span>
            <span className={cx("text-[13px] leading-tight", active ? "font-medium text-ink" : "text-muted")}>{s.title}</span>
          </li>
        );
      })}
    </ol>
  );
}

function validate(f) {
  const e = {};
  if (!f.full_name.trim()) e.full_name = "Required";
  if (!/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(f.email.trim())) e.email = "Enter the work email used for Claude";
  if (!f.team.trim()) e.team = "Required";
  if (f.employee_code && !/^[A-Za-z0-9._/-]{1,40}$/.test(f.employee_code)) e.employee_code = "Letters, digits and . _ / - only";
  if (f.hostname && !/^[A-Za-z0-9._-]{1,253}$/.test(f.hostname)) e.hostname = "Invalid hostname";
  if (f.account_uuid && !/^[A-Za-z0-9-]{8,64}$/.test(f.account_uuid)) e.account_uuid = "Invalid UUID";
  return e;
}

function demoPackage(f) {
  const now = Math.floor(Date.now() / 1000);
  return {
    token: "syn_enr_DEMO-NOT-A-REAL-TOKEN", token_expires_at: now + 86400, server: "https://192.168.70.32:8443",
    network_mode: "https_gateway", recommended_os: f.os, tunnel_command: null,
    server_certificate_sha256: "0000000000000000demo",
    setup_files: { windows: "Synergia-Setup.cmd", macos: "synergia-setup.sh", linux: "synergia-setup.sh" },
    commands: { windows: "Double-click Synergia-Setup.cmd in your Downloads folder",
      macos: "bash ~/Downloads/synergia-setup.sh", linux: "bash ~/Downloads/synergia-setup.sh" },
    instructions: {
      windows: [
        "Be on the office network. Open Claude Code once and make sure you are signed in with your own work account.",
        "Save the file Synergia-Setup.cmd you received to your Downloads folder.",
        "Double-click it. If Windows asks whether to run it, check the name and choose Run (or More info, then Run anyway).",
        "Read what is collected, then type YES and press Enter.",
        "Wait for 'Setup finished', press any key to close, then restart Claude Code.",
      ],
      ...Object.fromEntries(["macos", "linux"].map((os) => [os, [
        "Be on the office network. Sign in to Claude Code with your own work account.",
        "Save the file synergia-setup.sh you received to your Downloads folder.",
        "Open Terminal and run: bash ~/Downloads/synergia-setup.sh",
        "Read what is collected, then type YES and press Enter.",
        "Wait for 'Installation complete', then restart any open Claude Code sessions.",
      ]])),
    },
  };
}

function Wizard({ live, isAdmin, reload, demo }) {
  const [step, setStep] = useState(0);
  const [f, setF] = useState(EMPTY);
  const [errors, setErrors] = useState({});
  const [busy, setBusy] = useState(false);
  const [apiErr, setApiErr] = useState("");
  const [result, setResult] = useState(null);
  const [emp, setEmp] = useState(null);
  const set = (k) => (e) => setF({ ...f, [k]: e.target.type === "checkbox" ? e.target.checked : e.target.value });
  const canSubmit = (live && isAdmin) || demo;

  // Step 4: poll the employee's connection status until fully connected.
  useEffect(() => {
    if (step !== 3 || !live || !result) return undefined;
    let stop = false;
    const tick = async () => {
      try { const e = await api.employee(result.employee.id); if (!stop) setEmp(e); } catch { /* keep last */ }
    };
    tick();
    const t = setInterval(tick, 5000);
    return () => { stop = true; clearInterval(t); };
  }, [step, live, result]);

  function next() {
    if (step === 0) {
      const e = validate(f);
      setErrors(e);
      if (Object.keys(e).length) return;
    }
    setStep((s) => s + 1);
  }

  async function create() {
    setBusy(true); setApiErr("");
    if (demo) {
      setResult({ employee: { id: "emp_demo", full_name: f.full_name, status: "invited" }, onboarding: demoPackage(f) });
      setEmp({ status: "invited" });
      setBusy(false); setStep(3);
      return;
    }
    try {
      const { informed, ...body } = f;
      const r = await api.registerEmployee({ ...body, consent_status: "pending", create_invitation: true });
      setResult(r); setEmp(r.employee); setStep(3); reload();
    } catch (e) { setApiErr(e.message); } finally { setBusy(false); }
  }

  function reset() { setF(EMPTY); setResult(null); setEmp(null); setStep(0); setErrors({}); setApiErr(""); }
  const connected = emp?.last_quota_at && emp?.last_otel_at;

  return (
    <Card className="p-6 md:p-8">
      <Stepper step={step} />
      {step === 0 && (
        <div className="grid gap-5 md:grid-cols-2">
          <Field label="Full name" required error={errors.full_name}><input className="input" value={f.full_name} onChange={set("full_name")} autoComplete="off" /></Field>
          <Field label="Work email used for Claude" required error={errors.email} hint="Must match the Claude account the employee signs in with.">
            <input className="input" type="email" value={f.email} onChange={set("email")} autoComplete="off" />
          </Field>
          <Field label="Department or team" required error={errors.team}><input className="input" value={f.team} onChange={set("team")} placeholder="e.g. DigitalX" /></Field>
          <Field label="Employee ID" error={errors.employee_code} hint="Optional"><input className="input" value={f.employee_code} onChange={set("employee_code")} /></Field>
          <Field label="Claude subscription">
            <select className="input" value={f.subscription_type} onChange={set("subscription_type")}>
              <option value="team">Team</option><option value="enterprise">Enterprise</option>
              <option value="max">Max</option><option value="pro">Pro</option><option value="unknown">Unknown</option>
            </select>
          </Field>
          <Field label="Machine hostname" error={errors.hostname} hint="Optional; filled in automatically at install.">
            <input className="input" value={f.hostname} onChange={set("hostname")} />
          </Field>
          <div className="md:col-span-2">
            <div className="label">Operating system</div>
            <Segmented value={f.os} onChange={(os) => setF({ ...f, os })} options={OS_OPTIONS} ariaLabel="Operating system" />
          </div>
        </div>
      )}

      {step === 1 && (
        <div className="grid gap-8 md:grid-cols-2">
          <div className="space-y-4 text-sm leading-relaxed">
            <h3 className="font-serif text-lg font-medium">What will be collected</h3>
            <ul className="list-disc space-y-1.5 pl-5 text-muted">
              <li>Actual five-hour and weekly limits from the employee's own Claude Code, about every 15 minutes.</li>
              <li>Claude Code OpenTelemetry metrics: tokens, estimated cost, sessions, active time, models.</li>
              <li>Work email, organization, plan, hostname and OS, to match reports to this enrollment.</li>
            </ul>
            <h3 className="pt-2 font-serif text-lg font-medium">Never collected</h3>
            <p className="text-muted">Prompts, responses, code, files, Claude passwords, OAuth tokens, browser cookies or SSH passwords.</p>
          </div>
          <div className="space-y-5">
            <Banner tone="accent" icon={ShieldCheck} title="The employee authorizes on their own computer">
              The installer shows this disclosure and records consent only when the employee types YES while signed in to their own Claude account.
              The server rejects the invitation if the signed-in account does not match {f.email || "the registered email"}.
            </Banner>
            <Field label="Claude account UUID" error={errors.account_uuid}
              hint="Leave blank: it is discovered automatically from the employee's first telemetry.">
              <input className="input font-mono text-xs" value={f.account_uuid} onChange={set("account_uuid")} placeholder="Discovered automatically" />
            </Field>
            <label className="flex items-start gap-3 rounded-control border border-line p-3 text-sm">
              <input type="checkbox" className="mt-0.5 h-4 w-4 accent-[rgb(var(--c-accent))]" checked={f.informed} onChange={set("informed")} />
              <span>I have told {f.full_name || "the employee"} about this monitoring, and they agreed to install the agent on a computer they use with their own Claude account.</span>
            </label>
          </div>
        </div>
      )}

      {step === 2 && (
        <div className="grid gap-8 md:grid-cols-2">
          <div>
            <h3 className="mb-3 font-serif text-lg font-medium">Review</h3>
            <dl className="divide-y divide-line rounded-control border border-line text-sm">
              {[["Name", f.full_name], ["Work email", f.email], ["Team", f.team], ["Employee ID", f.employee_code || "None"],
                ["Subscription", f.subscription_type], ["Operating system", OS_OPTIONS.find((o) => o.value === f.os)?.label],
                ["Hostname", f.hostname || "At install"], ["Account UUID", f.account_uuid || "Discovered automatically"]].map(([k, v]) => (
                <div key={k} className="flex justify-between gap-4 px-4 py-2.5"><dt className="text-muted">{k}</dt><dd className="text-right">{v}</dd></div>
              ))}
            </dl>
          </div>
          <div className="space-y-4 text-sm">
            <h3 className="font-serif text-lg font-medium">Invitation</h3>
            <p className="leading-relaxed text-muted">
              Creates the employee record and a single-use enrollment invitation, valid for 24 hours.
              The employee's computer exchanges it for its own reporter credential, bound to this account.
              The invitation is shown once; regenerate it from the directory if it is lost or expires.
            </p>
            {!canSubmit && <Banner tone="warn">{live ? "An administrator API key is required to register employees." : "Connect to the API to register employees."}</Banner>}
            {demo && <Banner tone="accent">Demo mode: this creates a synthetic preview only. Nothing is registered.</Banner>}
            {apiErr && <Banner tone="crit" title="Registration failed">{apiErr}</Banner>}
          </div>
        </div>
      )}

      {step === 3 && result && (
        <div className="grid gap-8 lg:grid-cols-5">
          <div className="lg:col-span-3">
            <h3 className="mb-4 font-serif text-lg font-medium">Send these instructions to {result.employee.full_name}</h3>
            <OnboardingPackage pkg={result.onboarding} emp={{ os: f.os }} demo={demo} />
          </div>
          <div className="lg:col-span-2">
            <div className="rounded-card border border-line bg-subtle/40 p-5">
              <div className="mb-4 flex items-center justify-between">
                <h3 className="text-[15px] font-semibold">Connection status</h3>
                {connected ? <Badge tone="ok" dot>Connected</Badge> : <Badge tone="accent" dot>Waiting</Badge>}
              </div>
              <ConnectionChecklist emp={emp} />
              <p className="mt-4 text-xs text-muted">{live ? "Updates every 5 seconds. You can leave this page; status also appears in the directory." : "Demo mode: no real connection."}</p>
            </div>
          </div>
        </div>
      )}

      <div className="mt-8 flex items-center justify-between border-t border-line pt-5">
        {step > 0 && step < 3 ? <Button variant="ghost" icon={ArrowLeft} onClick={() => setStep(step - 1)}>Back</Button> : <span />}
        {step < 2 && <Button variant="primary" onClick={next} disabled={step === 1 && !f.informed}>Continue <ArrowRight size={15} /></Button>}
        {step === 2 && <Button variant="primary" icon={KeyRound} loading={busy} disabled={!canSubmit} onClick={create}>Create employee and invitation</Button>}
        {step === 3 && <Button icon={UserPlus} onClick={reset}>Register another employee</Button>}
      </div>
    </Card>
  );
}

export default function Enrollment({ data, live, isAdmin, reload }) {
  const demo = data.source === "demo";
  const [open, setOpen] = useState(null);
  const emps = asArray(data.employees);
  return (
    <>
      <PageHeader eyebrow="Onboarding" title="Enrollment"
        description="Register an employee, generate a single-use invitation and verify that their computer connects. Each employee gets a credential bound to their own Claude account." />
      <div className="mb-6"><OnboardingReadiness live={live} demo={demo} isAdmin={isAdmin} compact /></div>
      <Wizard live={live} isAdmin={isAdmin} reload={reload} demo={demo} />

      <Card className="mt-8" padded={false}>
        <div className="p-6 pb-0"><CardHeader icon={UserPlus} title="Employee directory" description="Select an employee for status, invitation, revocation and offboarding." /></div>
        {emps.length === 0 ? <EmptyState title="No employees registered yet">Use the steps above to register the first employee.</EmptyState> : (
          <Table>
            <thead><tr><Th>Employee</Th><Th>OS</Th><Th>Enrollment</Th><Th>Reporting</Th><Th>Quota agent</Th><Th>Telemetry</Th><Th>Last report</Th><Th /></tr></thead>
            <tbody>
              {emps.map((e) => (
                <tr key={e.id} className="hover:bg-subtle/50">
                  <Td><div className="font-medium">{e.full_name}</div><div className="text-xs text-muted">{e.team} · {e.email}</div></Td>
                  <Td className="text-muted">{osLabel(e.os)}</Td>
                  <Td><EnrollmentBadge value={e.status} />{e.invitation?.state === "expired" && <Badge tone="warn" className="ml-1">invite expired</Badge>}</Td>
                  <Td><ReportingBadge value={e.reporting} /></Td>
                  <Td className="text-[13px] text-muted">{e.last_quota_at ? fmt.rel(e.last_quota_at) : "Not connected"}</Td>
                  <Td className="text-[13px] text-muted">{e.last_otel_at ? fmt.rel(e.last_otel_at) : "Not received"}</Td>
                  <Td className="text-[13px] text-muted">{fmt.rel(e.last_report_at)}</Td>
                  <Td align="right"><Button size="sm" variant="ghost" icon={Eye} onClick={() => setOpen(e)}>Manage</Button></Td>
                </tr>
              ))}
            </tbody>
          </Table>
        )}
      </Card>
      <EmployeeDialog emp={open} open={!!open} onClose={() => setOpen(null)} live={live} isAdmin={isAdmin} reload={reload} />
    </>
  );
}
