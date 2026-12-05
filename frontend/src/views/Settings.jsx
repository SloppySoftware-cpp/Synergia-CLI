import React, { useEffect, useState } from "react";
import { Bell, Monitor, Moon, Palette, PlugZap, Send, ShieldCheck, Sun } from "lucide-react";
import { api, config } from "../api.js";
import { Badge, Banner, Button, Card, CardHeader, Field, PageHeader, Segmented } from "../ui.jsx";
import { OnboardingReadiness } from "./Readiness.jsx";

const nums = (s) => s.split(/[,\s]+/).filter(Boolean).map(Number);

function AlertSettings({ data, live, isAdmin, reload }) {
  const cfg = data.alertConfig;
  const [f, setF] = useState(null);
  const [msg, setMsg] = useState(null);
  const [busy, setBusy] = useState("");
  useEffect(() => {
    if (cfg) setF({ ...cfg, five: cfg.five_hour_thresholds.join(", "), week: cfg.weekly_thresholds.join(", ") });
  }, [cfg]);
  if (!f) return <Card><CardHeader icon={Bell} title="Alerts" description="Loading alert configuration…" /></Card>;
  const can = live && isAdmin;
  const ch = f.channel || {};
  const setCh = (k, v) => setF({ ...f, channel: { ...ch, [k]: v } });

  async function save() {
    setBusy("save"); setMsg(null);
    try {
      const { five, week, notify_token_configured, evaluator_enabled, ...rest } = f;
      await api.saveAlertConfig({ ...rest, five_hour_thresholds: nums(five), weekly_thresholds: nums(week) });
      setMsg({ tone: "ok", text: "Alert settings saved." }); reload();
    } catch (e) { setMsg({ tone: "crit", text: e.message }); } finally { setBusy(""); }
  }
  async function test() {
    setBusy("test"); setMsg(null);
    try { const r = await api.testAlert(); setMsg({ tone: r.result.endsWith(":ok") ? "ok" : "warn", text: `Test notification: ${r.result}` }); }
    catch (e) { setMsg({ tone: "crit", text: e.message }); } finally { setBusy(""); }
  }

  return (
    <Card>
      <CardHeader icon={Bell} title="Alerts" description="Thresholds, staleness and delivery. Every alert appears on the Overview page for authorized viewers."
        actions={<Badge tone={f.enabled ? "ok" : "neutral"} dot>{f.enabled ? "Enabled" : "Disabled"}</Badge>} />
      <fieldset disabled={!can} className="grid gap-5 md:grid-cols-2">
        <label className="flex items-center gap-2 text-sm md:col-span-2">
          <input type="checkbox" className="h-4 w-4 accent-[rgb(var(--c-accent))]" checked={f.enabled} onChange={(e) => setF({ ...f, enabled: e.target.checked })} />
          Evaluate alerts every minute
        </label>
        <Field label="Five-hour thresholds (%)" hint="Each fires once per reset window"><input className="input" value={f.five} onChange={(e) => setF({ ...f, five: e.target.value })} /></Field>
        <Field label="Weekly thresholds (%)"><input className="input" value={f.week} onChange={(e) => setF({ ...f, week: e.target.value })} /></Field>
        <Field label="Stale after (minutes)" hint="No quota report for this long"><input className="input" type="number" min={15} value={f.stale_minutes} onChange={(e) => setF({ ...f, stale_minutes: Number(e.target.value) })} /></Field>
        <Field label="Telemetry grace (hours)" hint="Before flagging missing OpenTelemetry"><input className="input" type="number" min={1} value={f.telemetry_grace_hours} onChange={(e) => setF({ ...f, telemetry_grace_hours: Number(e.target.value) })} /></Field>
        <Field label="Repeat cooldown (minutes)" hint="For stale and connectivity alerts"><input className="input" type="number" min={5} value={f.cooldown_minutes} onChange={(e) => setF({ ...f, cooldown_minutes: Number(e.target.value) })} /></Field>
        <Field label="Delivery channel">
          <select className="input" value={ch.type} onChange={(e) => setCh("type", e.target.value)}>
            <option value="none">Dashboard only</option><option value="ntfy">ntfy topic</option><option value="webhook">Internal webhook (JSON)</option>
          </select>
        </Field>
        {ch.type !== "none" && <>
          <Field label="Channel URL" hint={f.notify_token_configured ? "Access token configured on the server" : "Set SYNERGIA_NOTIFY_TOKEN on the server if the channel needs one"}>
            <input className="input" value={ch.url} onChange={(e) => setCh("url", e.target.value)} placeholder="https://ntfy.internal/synergia-alerts" />
          </Field>
          <Field label="Message detail">
            <select className="input" value={ch.detail} onChange={(e) => setCh("detail", e.target.value)}>
              <option value="aggregate">Aggregate counts only (no names)</option><option value="named">Employee names</option>
            </select>
          </Field>
          {ch.detail === "named" && (
            <label className="flex items-start gap-2 text-sm md:col-span-2">
              <input type="checkbox" className="mt-0.5 h-4 w-4 accent-[rgb(var(--c-accent))]" checked={!!ch.private_channel_confirmed} onChange={(e) => setCh("private_channel_confirmed", e.target.checked)} />
              <span>This channel is access-controlled and only authorized administrators can read it.</span>
            </label>
          )}
        </>}
      </fieldset>
      {msg && <div className="mt-5"><Banner tone={msg.tone}>{msg.text}</Banner></div>}
      <div className="mt-6 flex flex-wrap gap-2 border-t border-line pt-5">
        {can ? <>
          <Button variant="primary" loading={busy === "save"} onClick={save}>Save alert settings</Button>
          <Button icon={Send} loading={busy === "test"} onClick={test} disabled={ch.type === "none"}>Send test</Button>
        </> : <p className="text-sm text-muted">{live ? "Administrator key required to change alerts." : "Disabled in demo mode."}</p>}
      </div>
    </Card>
  );
}

export default function Settings(props) {
  const { demo, setDemo, reload, themePref, setThemePref, privateOrigin, data, live } = props;
  const [base, setBase] = useState(config.base);
  const [key, setKey] = useState(config.key);
  const [grafana, setGrafana] = useState(config.grafana);
  const [saved, setSaved] = useState(false);

  function save(e) {
    e.preventDefault();
    config.base = base; config.key = key; config.grafana = grafana;
    setBase(config.base);
    if (key && privateOrigin) setDemo(false);
    setSaved(true); setTimeout(() => setSaved(false), 2000);
    reload();
  }

  return (
    <>
      <PageHeader eyebrow="Preferences" title="Settings" description="Connection, employee onboarding network, appearance and alerting." />
      <div className="space-y-6">
        <Card>
          <CardHeader icon={PlugZap} title="Connection" description="Stored only in this browser."
            actions={live && data.whoami && <Badge tone="accent">Role: {data.whoami.role}</Badge>} />
          {!privateOrigin && <div className="mb-5"><Banner tone="warn">This address is not private, so live settings are disabled and Synergia stays in demo mode.</Banner></div>}
          <form onSubmit={save} className="grid gap-5 md:grid-cols-2">
            <Field label="API server URL" hint="e.g. http://127.0.0.1:8000 (with or without /api)">
              <input className="input" value={base} onChange={(e) => setBase(e.target.value)} disabled={!privateOrigin} />
            </Field>
            <Field label="API key" hint="Admin or viewer key. Never a reporter credential.">
              <input className="input" type="password" value={key} onChange={(e) => setKey(e.target.value)} disabled={!privateOrigin} autoComplete="off" />
            </Field>
            <Field label="Grafana URL"><input className="input" value={grafana} onChange={(e) => setGrafana(e.target.value)} /></Field>
            <div className="flex items-end">
              <label className="flex items-center gap-2 text-sm">
                <input type="checkbox" className="h-4 w-4 accent-[rgb(var(--c-accent))]" checked={demo} onChange={(e) => setDemo(e.target.checked)} disabled={!privateOrigin} />
                Demo mode (synthetic data)
              </label>
            </div>
            <div className="flex items-center gap-3 md:col-span-2">
              <Button variant="primary" disabled={!privateOrigin}>Save connection</Button>
              {saved && <span className="text-sm text-ok-ink">Saved</span>}
            </div>
          </form>
        </Card>

        <OnboardingReadiness live={live} demo={data?.source === "demo"} isAdmin={props.isAdmin} />

        <Card>
          <CardHeader icon={Palette} title="Appearance" description="Light is the default. The choice is remembered in this browser." />
          <Segmented value={themePref} onChange={setThemePref} ariaLabel="Theme" options={[
            { value: "light", label: "Light", icon: Sun }, { value: "dark", label: "Dark", icon: Moon }, { value: "system", label: "System", icon: Monitor },
          ]} />
          <p className="mt-3 text-xs text-muted">Grafana opens in the matching light or dark theme.</p>
        </Card>

        <AlertSettings {...props} />

        <Card>
          <CardHeader icon={ShieldCheck} title="Privacy and security" />
          <ul className="list-disc space-y-1.5 pl-5 text-sm text-muted">
            <li>Employees authorize monitoring on their own computer; each gets a credential bound to their own Claude account.</li>
            <li>Reports whose email, organization or account UUID do not match the enrollment are rejected and audited.</li>
            <li>No prompts, responses, code, Claude passwords, OAuth tokens, cookies or SSH passwords are collected.</li>
            <li>Live data is available only on a private origin (SSH tunnel or authenticated HTTPS).</li>
          </ul>
        </Card>
      </div>
    </>
  );
}
