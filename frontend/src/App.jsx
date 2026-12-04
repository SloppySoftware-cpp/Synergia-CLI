import React, { useCallback, useEffect, useMemo, useState } from "react";
import { api, config, fmt } from "./api.js";

// The unauthenticated LAN frontend must stay demo-only; live data requires a
// private origin (loopback or HTTPS behind the authenticated proxy / SSH tunnel).
const PRIVATE_ORIGIN =
  location.protocol === "https:" ||
  ["127.0.0.1", "localhost"].includes(location.hostname);

const REFRESH_MS = 20000;
const TABS = ["Overview", "Limits", "Users", "Enrollment", "Resources", "Settings"];

const DEMO = {
  banner: true,
  summary: {
    basis: "cumulative_observed_to_date",
    tokens: { input: 820000, output: 410000, cacheRead: 9100000, cacheCreation: 2300000 },
    total_tokens: 12630000, estimated_cost_usd: 184.52, sessions: 143,
    active_time_seconds: 61400, active_users: 6, last_activity: Math.floor(Date.now() / 1000) - 3600,
  },
  models: [
    { model: "claude-opus-4-8", total_tokens: 9100000, estimated_cost_usd: 142.1 },
    { model: "claude-sonnet-5-5", total_tokens: 2800000, estimated_cost_usd: 34.2 },
    { model: "claude-haiku-5-5", total_tokens: 730000, estimated_cost_usd: 8.2 },
  ],
  usageUsers: [
    { account_uuid: "demo-aef0", label: "A. Rao", team: "DigitalX", enrolled: true, tokens: { input: 300000, output: 160000, cacheRead: 3800000, cacheCreation: 900000 }, total_tokens: 5160000, estimated_cost_usd: 78.3, sessions: 54 },
    { account_uuid: "demo-1b2c", label: "M. Khan", team: "Industrial Webs", enrolled: true, tokens: { input: 210000, output: 120000, cacheRead: 2600000, cacheCreation: 700000 }, total_tokens: 3630000, estimated_cost_usd: 55.1, sessions: 41 },
    { account_uuid: "demo-9f3a", label: "", team: "", enrolled: false, tokens: { input: 40000, output: 20000, cacheRead: 300000, cacheCreation: 90000 }, total_tokens: 450000, estimated_cost_usd: 6.8, sessions: 7 },
  ],
  users: [
    { account_uuid: "demo-aef0", label: "A. Rao", team: "DigitalX", enrolled: true, has_telemetry: true },
    { account_uuid: "demo-9f3a", label: "", team: "", enrolled: false, has_telemetry: true },
  ],
  // Synthetic. Shapes match /api/quota and /api/usage/windows.
  quotaActual: {
    basis: "actual_subscription_quota", stale_after_seconds: 1800,
    accounts: [
      { label: "A. Rao", team: "DigitalX", email_masked: "ar***@example.com", subscription_type: "team",
        observed_at: Math.floor(Date.now() / 1000) - 240, age_seconds: 240, freshness: "fresh",
        extra_usage: { is_enabled: false },
        limits: [
          { kind: "session", label: "5-hour session", percent_used: 64, percent_remaining: 36, resets_at: Math.floor(Date.now() / 1000) + 7200, state: "current", severity: "normal" },
          { kind: "weekly_all", label: "Weekly (all models)", percent_used: 38, percent_remaining: 62, resets_at: Math.floor(Date.now() / 1000) + 3 * 86400, state: "current", severity: "normal" },
        ] },
      { label: "M. Khan", team: "Industrial Webs", email_masked: "mk***@example.com", subscription_type: "team",
        observed_at: Math.floor(Date.now() / 1000) - 9000, age_seconds: 9000, freshness: "stale",
        extra_usage: { is_enabled: false },
        limits: [
          { kind: "session", label: "5-hour session", percent_used: null, percent_remaining: null, last_reported_percent: 88, resets_at: Math.floor(Date.now() / 1000) - 600, state: "reset_since_observation" },
          { kind: "weekly_all", label: "Weekly (all models)", percent_used: 71, percent_remaining: 29, resets_at: Math.floor(Date.now() / 1000) + 2 * 86400, state: "stale" },
        ] },
    ],
  },
  windows: {
    basis: "observed_consumption_not_quota",
    org: { tokens_5h: 610000, cost_usd_5h: 9.4, tokens_7d: 8790000, cost_usd_7d: 133.4 },
    users: [
      { account_uuid: "demo-aef0", label: "A. Rao", team: "DigitalX", tokens_5h: 420000, cost_usd_5h: 6.3, tokens_7d: 5160000, cost_usd_7d: 78.3 },
      { account_uuid: "demo-1b2c", label: "M. Khan", team: "Industrial Webs", tokens_5h: 190000, cost_usd_5h: 3.1, tokens_7d: 3630000, cost_usd_7d: 55.1 },
    ],
  },
  resources: [{ name: "dev-pool-01", ssh_alias: "dev-pool", owner: "Shared", team: "DigitalX", notes: "demo" }],
};

function classNames(...c) {
  return c.filter(Boolean).join(" ");
}

// Always hand array operations a real array. A non-array (object, null, an
// error payload) becomes [] so .map/.filter/.sort never throw; callers still
// tell Unknown (null fields) from zero via fmt.*.
function asArray(v) {
  return Array.isArray(v) ? v : [];
}

// A single panel failing must not blank the whole dashboard.
class ErrorBoundary extends React.Component {
  constructor(props) {
    super(props);
    this.state = { error: null };
  }
  static getDerivedStateFromError(error) {
    return { error };
  }
  componentDidCatch(error, info) {
    console.error("Synergia panel error:", error, info);
  }
  render() {
    if (this.state.error) {
      return (
        <div className="bg-panel border border-[#e5868a] rounded-xl p-5 text-sm">
          <div className="text-[#e5868a] font-semibold mb-1">This panel hit an error</div>
          <div className="text-muted break-words">{String(this.state.error?.message || this.state.error)}</div>
          <button onClick={() => this.setState({ error: null })}
            className="mt-3 border border-line rounded px-3 py-1 text-xs">Retry</button>
        </div>
      );
    }
    return this.props.children;
  }
}

function Tile({ label, value, sub }) {
  return (
    <div className="bg-panel border border-line rounded-xl p-5">
      <div className="text-muted text-xs uppercase tracking-wider">{label}</div>
      <div className="text-3xl font-semibold tabular-nums mt-2">{value}</div>
      {sub && <div className="text-muted text-xs mt-1">{sub}</div>}
    </div>
  );
}

function Bars({ rows, max, color = "bg-accent" }) {
  return (
    <div className="space-y-2">
      {rows.map((r) => (
        <div key={r.label}>
          <div className="flex justify-between text-sm">
            <span className="text-muted">{r.label}</span>
            <span className="tabular-nums">{r.display}</span>
          </div>
          <div className="h-2 bg-line rounded mt-1 overflow-hidden">
            <div
              className={classNames("h-full", color)}
              style={{ width: max > 0 ? `${Math.min(100, (r.value / max) * 100)}%` : "0%" }}
            />
          </div>
        </div>
      ))}
    </div>
  );
}

function Panel({ title, children, right }) {
  return (
    <section className="bg-panel border border-line rounded-xl p-5">
      <div className="flex items-center justify-between mb-4">
        <h2 className="text-base font-semibold">{title}</h2>
        {right}
      </div>
      {children}
    </section>
  );
}

export default function App() {
  const [tab, setTab] = useState("Overview");
  const [demo, setDemo] = useState(!PRIVATE_ORIGIN || !config.key);
  const [conn, setConn] = useState({ ok: null, at: null, msg: "" });
  const [data, setData] = useState({});
  const [loading, setLoading] = useState(false);
  const [problems, setProblems] = useState([]);

  const live = PRIVATE_ORIGIN && !demo;

  const load = useCallback(async () => {
    if (!live) {
      setProblems([]);
      setData({
        source: "demo",
        summary: DEMO.summary,
        models: asArray(DEMO.models),
        usageUsers: asArray(DEMO.usageUsers),
        users: asArray(DEMO.users),
        resources: asArray(DEMO.resources),
        quota: { available: false, windows: { five_hour: null, seven_day: null } },
        quotaActual: DEMO.quotaActual,
        windows: DEMO.windows,
      });
      setConn({ ok: null, at: Date.now(), msg: "Demo mode" });
      return;
    }
    setLoading(true);
    try {
      // Never let synthetic demo data linger on screen once live mode is on.
      setData((d) => (d.source === "demo" ? {} : d));
      const health = await api.health();
      const [summary, models, usageUsers, users, resources, quota, quotaActual, windows] = await Promise.all([
        api.summary(), api.models(), api.usageUsers(), api.users(), api.resources(), api.quota(),
        api.quotaActual(), api.windows(),
      ]);
      // Unwrap each envelope ({models:[...]}, {users:[...]}, ...) to what the
      // views expect. A malformed envelope is recorded and shown, not hidden;
      // its view degrades to empty instead of crashing the dashboard.
      const bad = [];
      const arr = (resp, key, name) => {
        if (resp && Array.isArray(resp[key])) return resp[key];
        bad.push(name);
        return [];
      };
      const obj = (resp, name) => {
        if (resp && typeof resp === "object" && !Array.isArray(resp)) return resp;
        bad.push(name);
        return null;
      };
      setData({
        source: "live",
        summary: obj(summary, "usage/summary"),
        models: arr(models, "models", "usage/models"),
        usageUsers: arr(usageUsers, "users", "usage/users"),
        users: arr(users, "users", "users"),
        resources: arr(resources, "resources", "resources"),
        quota: obj(quota, "usage/quota"),
        quotaActual: obj(quotaActual, "quota") && Array.isArray(quotaActual.accounts) ? quotaActual : (bad.push("quota"), null),
        windows: obj(windows, "usage/windows") && Array.isArray(windows.users) ? windows : (bad.includes("usage/windows") || bad.push("usage/windows"), null),
      });
      setProblems(bad);
      setConn({ ok: true, at: Date.now(), msg: health.prometheus_reachable ? "Live" : "API up, Prometheus unreachable" });
    } catch (e) {
      setProblems([]);
      setConn({ ok: false, at: Date.now(), msg: e.message });
    } finally {
      setLoading(false);
    }
  }, [live]);

  useEffect(() => {
    load();
    const t = setInterval(load, REFRESH_MS);
    return () => clearInterval(t);
  }, [load]);

  return (
    <div className="min-h-full max-w-6xl mx-auto px-5 pb-16">
      <header className="flex items-center justify-between py-5 border-b border-line">
        <div>
          <div className="font-bold tracking-[0.14em]">SYNERGIA CLI</div>
          <div className="text-muted text-xs">Claude Code usage monitoring</div>
        </div>
        <div className="flex items-center gap-3">
          <ConnBadge conn={conn} loading={loading} live={live} />
          <a className="text-xs px-3 py-1.5 rounded border border-line text-accent hover:bg-line"
             href={config.grafana} target="_blank" rel="noreferrer">Open Grafana</a>
        </div>
      </header>

      {!PRIVATE_ORIGIN && (
        <Banner tone="warn">
          LAN preview — demo only. Open via the SSH tunnel or authenticated HTTPS for live employee data.
        </Banner>
      )}
      {demo && PRIVATE_ORIGIN && (
        <Banner tone="info">
          Demo mode — synthetic data, not live usage. Add an API key in Settings to go live.
        </Banner>
      )}
      {live && problems.length > 0 && (
        <Banner tone="warn">
          Unexpected API response shape from: {problems.join(", ")}. Those panels show no data
          (not zero) until the API response is fixed.
        </Banner>
      )}

      <nav className="flex gap-1 mt-4 flex-wrap">
        {TABS.map((t) => (
          <button key={t} onClick={() => setTab(t)}
            className={classNames(
              "px-3 py-1.5 rounded text-sm",
              tab === t ? "bg-accent text-[#082118] font-semibold" : "text-muted hover:bg-line"
            )}>{t}</button>
        ))}
      </nav>

      <main className="mt-5 space-y-5">
        <ErrorBoundary key={tab}>
          {tab === "Overview" && <Overview data={data} />}
          {tab === "Limits" && <Limits data={data} />}
          {tab === "Users" && <Users data={data} live={live} onChange={load} />}
          {tab === "Enrollment" && <Enrollment data={data} live={live} onChange={load} />}
          {tab === "Resources" && <Resources data={data} live={live} onChange={load} />}
          {tab === "Settings" && <Settings demo={demo} setDemo={setDemo} reload={load} />}
        </ErrorBoundary>
      </main>

      <footer className="text-muted text-xs mt-10 border-t border-line pt-4">
        Token counts and cost are observed consumption and list-price estimates. Subscription limits on the
        Limits tab are actual values reported by each user's Claude Code, shown separately. No prompts, responses,
        or credentials are collected.
      </footer>
    </div>
  );
}

function ConnBadge({ conn, loading, live }) {
  const color = !live ? "text-muted" : conn.ok === true ? "text-accent" : conn.ok === false ? "text-[#e5868a]" : "text-muted";
  const dot = !live ? "bg-muted" : conn.ok ? "bg-accent" : conn.ok === false ? "bg-[#e5868a]" : "bg-muted";
  return (
    <div className={classNames("flex items-center gap-2 text-xs", color)} title={conn.msg}>
      <span className={classNames("w-2 h-2 rounded-full", dot, loading && "animate-pulse")} />
      <span>{conn.msg || "…"}</span>
      {conn.at && <span className="text-muted">· {new Date(conn.at).toLocaleTimeString()}</span>}
    </div>
  );
}

function Banner({ tone, children }) {
  const cls = tone === "warn"
    ? "border-[#e5b76d] bg-[#241f1a] text-[#f2d9ac]"
    : "border-accent bg-[#102520] text-accent";
  return <div className={classNames("mt-4 border-l-2 rounded px-4 py-2 text-sm", cls)}>{children}</div>;
}

function Overview({ data }) {
  const s = data.summary;
  if (!s) return <Empty>Waiting for data…</Empty>;
  const tokenRows = ["input", "output", "cacheRead", "cacheCreation"].map((k) => ({
    label: k, value: s.tokens?.[k] ?? 0, display: fmt.num(s.tokens?.[k]),
  }));
  const tokenMax = Math.max(...tokenRows.map((r) => r.value), 1);
  const modelMax = Math.max(...asArray(data.models).map((m) => m.total_tokens || 0), 1);
  return (
    <>
      <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
        <Tile label="Total tokens" value={fmt.num(s.total_tokens)} sub="observed to date" />
        <Tile label="Est. cost (USD)" value={fmt.usd(s.estimated_cost_usd)} sub="list price, excl. tax" />
        <Tile label="Sessions" value={s.sessions ?? "Unknown"} />
        <Tile label="Active users" value={s.active_users ?? "Unknown"} sub={`last activity ${fmt.time(s.last_activity)}`} />
      </div>
      <div className="grid md:grid-cols-2 gap-5">
        <Panel title="Tokens by type"><Bars rows={tokenRows} max={tokenMax} /></Panel>
        <Panel title="Tokens by model" right={<span className="text-muted text-xs">deep charts in Grafana</span>}>
          <Bars color="bg-[#8ab4f8]" rows={asArray(data.models).map((m) => ({
            label: m.model, value: m.total_tokens || 0, display: `${fmt.num(m.total_tokens)} · ${fmt.usd(m.estimated_cost_usd)}`,
          }))} max={modelMax} />
        </Panel>
      </div>
    </>
  );
}

function Users({ data, live, onChange }) {
  const [sort, setSort] = useState("total_tokens");
  const [search, setSearch] = useState("");
  const rows = useMemo(() => {
    let r = [...asArray(data.usageUsers)];
    if (search) {
      const q = search.toLowerCase();
      r = r.filter((u) => (u.label || "").toLowerCase().includes(q) || (u.account_uuid || "").toLowerCase().includes(q) || (u.team || "").toLowerCase().includes(q));
    }
    r.sort((a, b) => (b[sort] || 0) - (a[sort] || 0));
    return r;
  }, [data.usageUsers, sort, search]);

  async function enroll(u) {
    const label = prompt("Label / name for " + u.account_uuid, u.label || "");
    if (label === null) return;
    try { await api.enroll({ account_uuid: u.account_uuid, label, team: u.team || "" }); onChange(); }
    catch (e) { alert("Enroll failed: " + e.message); }
  }

  if (!data.usageUsers) return <Empty>Waiting for data…</Empty>;
  return (
    <Panel title="Per-user utilization" right={
      <div className="flex gap-2">
        <input className="bg-[#0d1726] border border-line rounded px-2 py-1 text-sm" placeholder="Search"
          value={search} onChange={(e) => setSearch(e.target.value)} />
        <select className="bg-[#0d1726] border border-line rounded px-2 py-1 text-sm"
          value={sort} onChange={(e) => setSort(e.target.value)}>
          <option value="total_tokens">Sort: tokens</option>
          <option value="estimated_cost_usd">Sort: cost</option>
          <option value="sessions">Sort: sessions</option>
        </select>
      </div>}>
      <div className="overflow-x-auto">
        <table className="w-full text-sm tabular-nums">
          <thead className="text-muted text-left">
            <tr className="border-b border-line">
              <th className="py-2 pr-3">User</th><th className="pr-3">Team</th>
              <th className="pr-3 text-right">Tokens</th><th className="pr-3 text-right">In/Out/Cache</th>
              <th className="pr-3 text-right">Est. cost</th><th className="pr-3 text-right">Sessions</th><th></th>
            </tr>
          </thead>
          <tbody>
            {rows.map((u) => (
              <tr key={u.account_uuid} className="border-b border-line/50">
                <td className="py-2 pr-3">{u.label || <span className="text-muted">{(u.account_uuid || "").slice(0, 12)}…</span>}</td>
                <td className="pr-3 text-muted">{u.team || "—"}</td>
                <td className="pr-3 text-right">{fmt.num(u.total_tokens)}</td>
                <td className="pr-3 text-right text-muted text-xs">
                  {fmt.num(u.tokens?.input)} / {fmt.num(u.tokens?.output)} / {fmt.num((u.tokens?.cacheRead || 0) + (u.tokens?.cacheCreation || 0))}
                </td>
                <td className="pr-3 text-right">{fmt.usd(u.estimated_cost_usd)}</td>
                <td className="pr-3 text-right">{u.sessions ?? "Unknown"}</td>
                <td className="text-right">
                  {!u.enrolled && live && (
                    <button onClick={() => enroll(u)} className="text-accent text-xs hover:underline">Enroll</button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="text-muted text-xs mt-3">Low usage is observed consumption, not available quota. Missing telemetry shows as Unknown.</p>
    </Panel>
  );
}

function Enrollment({ data, live, onChange }) {
  const [form, setForm] = useState({ account_uuid: "", label: "", team: "", email: "" });
  const [msg, setMsg] = useState("");
  const enrolled = asArray(data.users).filter((u) => u.enrolled);

  async function submit(e) {
    e.preventDefault();
    try { await api.enroll(form); setForm({ account_uuid: "", label: "", team: "", email: "" }); setMsg("Enrolled."); onChange(); }
    catch (err) { setMsg("Failed: " + err.message); }
  }
  async function remove(uuid) {
    if (!confirm("Remove enrollment for " + uuid + "?")) return;
    try { await api.unenroll(uuid); onChange(); } catch (e) { alert(e.message); }
  }

  return (
    <div className="space-y-5">
      <Panel title="Enroll a Claude account">
        {!live && <p className="text-muted text-sm mb-3">Enrollment is disabled in demo mode.</p>}
        <form onSubmit={submit} className="grid md:grid-cols-2 gap-3">
          {[["account_uuid", "Account UUID (from telemetry)"], ["label", "Label / name"], ["team", "Team / vertical"], ["email", "Email (optional, not exported)"]].map(([k, ph]) => (
            <label key={k} className="text-sm">
              <span className="text-muted text-xs">{ph}</span>
              <input disabled={!live} required={k === "account_uuid"} value={form[k]}
                onChange={(e) => setForm({ ...form, [k]: e.target.value })}
                className="w-full bg-[#0d1726] border border-line rounded px-3 py-2 mt-1 disabled:opacity-50" />
            </label>
          ))}
          <div className="md:col-span-2 flex items-center gap-3">
            <button disabled={!live} className="bg-accent text-[#082118] font-semibold rounded px-4 py-2 disabled:opacity-50">Enroll</button>
            <span className="text-muted text-sm">{msg}</span>
          </div>
        </form>
      </Panel>
      <Panel title={`Enrolled users (${enrolled.length})`}>
        {enrolled.length === 0 ? <Empty>None enrolled yet.</Empty> : (
          <ul className="divide-y divide-line">
            {enrolled.map((u) => (
              <li key={u.account_uuid} className="py-2 flex items-center justify-between text-sm">
                <span>{u.label || u.account_uuid} <span className="text-muted">· {u.team || "no team"} · {u.has_telemetry ? "telemetry seen" : "no telemetry yet"}</span></span>
                {live && <button onClick={() => remove(u.account_uuid)} className="text-[#e5868a] text-xs hover:underline">Remove</button>}
              </li>
            ))}
          </ul>
        )}
      </Panel>
    </div>
  );
}

function Resources({ data, live, onChange }) {
  const [form, setForm] = useState({ name: "", ssh_alias: "", owner: "", team: "", notes: "" });
  async function add(e) {
    e.preventDefault();
    try { await api.addResource(form); setForm({ name: "", ssh_alias: "", owner: "", team: "", notes: "" }); onChange(); }
    catch (err) { alert(err.message); }
  }
  function copyConnect(r) {
    const cmd = `ssh ${r.ssh_alias || r.name}`;
    navigator.clipboard?.writeText(cmd);
    alert("Copied: " + cmd + "\n\nConnect with your own authorized SSH identity. No shared Claude session or credential is used.");
  }
  return (
    <div className="space-y-5">
      <Panel title="Registered compute">
        {asArray(data.resources).length === 0 ? <Empty>No resources registered.</Empty> : (
          <div className="grid md:grid-cols-2 gap-3">
            {asArray(data.resources).map((r) => (
              <div key={r.name} className="border border-line rounded-lg p-4">
                <div className="flex items-center justify-between">
                  <div className="font-semibold">{r.name}</div>
                  <button onClick={() => copyConnect(r)} className="text-accent text-xs border border-line rounded px-2 py-1 hover:bg-line">Connect</button>
                </div>
                <div className="text-muted text-xs mt-1">{r.team || "—"} · alias {r.ssh_alias || "—"} · {r.owner || "unowned"}</div>
                {r.notes && <div className="text-muted text-xs mt-1">{r.notes}</div>}
              </div>
            ))}
          </div>
        )}
      </Panel>
      <Panel title="Register a resource">
        {!live && <p className="text-muted text-sm mb-3">Disabled in demo mode.</p>}
        <form onSubmit={add} className="grid md:grid-cols-2 gap-3">
          {[["name", "Name / host label"], ["ssh_alias", "SSH alias"], ["owner", "Owner"], ["team", "Team"], ["notes", "Notes"]].map(([k, ph]) => (
            <label key={k} className="text-sm">
              <span className="text-muted text-xs">{ph}</span>
              <input disabled={!live} required={k === "name"} value={form[k]}
                onChange={(e) => setForm({ ...form, [k]: e.target.value })}
                className="w-full bg-[#0d1726] border border-line rounded px-3 py-2 mt-1 disabled:opacity-50" />
            </label>
          ))}
          <div className="md:col-span-2"><button disabled={!live} className="bg-accent text-[#082118] font-semibold rounded px-4 py-2 disabled:opacity-50">Add</button></div>
        </form>
      </Panel>
    </div>
  );
}

function Settings({ demo, setDemo, reload }) {
  const [base, setBase] = useState(config.base);
  const [key, setKey] = useState(config.key);
  const [grafana, setGrafana] = useState(config.grafana);
  const [msg, setMsg] = useState("");

  function save() {
    config.base = base; config.key = key; config.grafana = grafana;
    setMsg("Saved."); reload();
  }
  async function test() {
    config.base = base; config.key = key;
    try { const h = await api.health(); setMsg("Connected. Prometheus reachable: " + h.prometheus_reachable); }
    catch (e) { setMsg("Failed: " + e.message); }
  }

  return (
    <Panel title="Settings & monitoring configuration">
      {!PRIVATE_ORIGIN && <Banner tone="warn">This origin is LAN preview: live settings are disabled and the app stays in demo mode.</Banner>}
      <div className="grid md:grid-cols-2 gap-4 mt-2">
        <label className="text-sm"><span className="text-muted text-xs">API server URL (e.g. http://127.0.0.1:8000; with or without /api)</span>
          <input value={base} onChange={(e) => setBase(e.target.value)} disabled={!PRIVATE_ORIGIN}
            className="w-full bg-[#0d1726] border border-line rounded px-3 py-2 mt-1 disabled:opacity-50" /></label>
        <label className="text-sm"><span className="text-muted text-xs">API key (X-API-Key)</span>
          <input type="password" value={key} onChange={(e) => setKey(e.target.value)} disabled={!PRIVATE_ORIGIN}
            className="w-full bg-[#0d1726] border border-line rounded px-3 py-2 mt-1 disabled:opacity-50" /></label>
        <label className="text-sm"><span className="text-muted text-xs">Grafana URL</span>
          <input value={grafana} onChange={(e) => setGrafana(e.target.value)}
            className="w-full bg-[#0d1726] border border-line rounded px-3 py-2 mt-1" /></label>
        <label className="text-sm flex items-end gap-2 pb-1">
          <input type="checkbox" checked={demo} onChange={(e) => setDemo(e.target.checked)} disabled={!PRIVATE_ORIGIN} />
          <span>Demo mode (synthetic data)</span></label>
      </div>
      <div className="flex items-center gap-3 mt-4">
        <button onClick={save} disabled={!PRIVATE_ORIGIN} className="bg-accent text-[#082118] font-semibold rounded px-4 py-2 disabled:opacity-50">Save</button>
        <button onClick={test} disabled={!PRIVATE_ORIGIN} className="border border-line rounded px-4 py-2 disabled:opacity-50">Test connection</button>
        <span className="text-muted text-sm">{msg}</span>
      </div>
      <p className="text-muted text-xs mt-4">
        The API key is stored in this browser only and sent as X-API-Key. Keys never grant access to another person's
        Claude session. For employees' live data, reach this page over the SSH tunnel or authenticated HTTPS.
      </p>
    </Panel>
  );
}

const STATE_NOTE = {
  current: null,
  stale: "stale report",
  reset_since_observation: "reset since last report",
};

function LimitBar({ lim }) {
  const used = lim.percent_used;
  const tone = used === null || used === undefined ? "bg-line"
    : used >= 90 ? "bg-[#f28b82]" : used >= 75 ? "bg-[#e5b76d]" : "bg-accent";
  return (
    <div className="mb-3">
      <div className="flex justify-between text-sm">
        <span>{lim.label}</span>
        <span className="text-muted">
          {used === null || used === undefined
            ? "Unknown"
            : `${fmt.pct(used)} used · ${fmt.pct(lim.percent_remaining)} left`}
        </span>
      </div>
      <div className="h-2 rounded bg-[#1c2a26] mt-1 overflow-hidden">
        <div className={classNames("h-full", tone, lim.state !== "current" && "opacity-50")}
             style={{ width: `${Math.min(100, Math.max(0, used ?? 0))}%` }} />
      </div>
      <div className="text-muted text-xs mt-1">
        Resets {fmt.time(lim.resets_at)}
        {STATE_NOTE[lim.state] && <span className="text-[#e5b76d]"> · {STATE_NOTE[lim.state]}</span>}
        {lim.state === "reset_since_observation" && lim.last_reported_percent != null &&
          <span> (was {fmt.pct(lim.last_reported_percent)})</span>}
      </div>
    </div>
  );
}

function Limits({ data }) {
  const qa = data.quotaActual;
  const w = data.windows;
  const accounts = asArray(qa?.accounts);
  return (
    <>
      <Panel title={data.source === "demo" ? "Subscription limits (DEMO: synthetic values)" : "Subscription limits (actual)"}
             right={<span className="text-muted text-xs">source: Claude Code /usage (experimental)</span>}>
        {!qa ? <Empty>Waiting for data…</Empty> : accounts.length === 0 ? (
          <Empty>No reports yet. Install the quota agent on each workstation (see MONITORING.md).</Empty>
        ) : (
          <div className="grid md:grid-cols-2 gap-4">
            {accounts.map((a, i) => (
              <div key={a.email_masked + i} className="border border-line rounded p-4">
                <div className="flex justify-between items-start mb-3">
                  <div>
                    <div className="font-semibold">{a.label || a.email_masked}</div>
                    <div className="text-muted text-xs">
                      {[a.team, a.label ? a.email_masked : null, a.subscription_type].filter(Boolean).join(" · ")}
                    </div>
                  </div>
                  <span className={classNames("text-xs px-2 py-0.5 rounded border",
                    a.freshness === "fresh" ? "border-accent text-accent" : "border-[#e5b76d] text-[#e5b76d]")}>
                    {a.freshness === "fresh" ? "fresh" : "stale"} · {fmt.ago(a.age_seconds)}
                  </span>
                </div>
                {asArray(a.limits).map((l) => <LimitBar key={l.kind} lim={l} />)}
                {a.extra_usage?.is_enabled && (
                  <div className="text-muted text-xs">Extra usage enabled · utilization {fmt.pct(a.extra_usage.utilization)}</div>
                )}
              </div>
            ))}
          </div>
        )}
        <p className="text-muted text-xs mt-3">
          Actual per-account values as last reported by the user's own Claude Code. A report older than
          {" "}{Math.round((qa?.stale_after_seconds ?? 1800) / 60)} minutes is marked stale; a limit whose reset time
          has passed shows Unknown until the next report.
        </p>
      </Panel>

      <Panel title={data.source === "demo" ? "Observed consumption (DEMO: synthetic, not quota)" : "Observed consumption (OpenTelemetry, not quota)"}
             right={<span className="text-muted text-xs">rolling windows</span>}>
        {!w ? <Empty>Waiting for data…</Empty> : (
          <>
            <table className="w-full text-sm">
              <thead className="text-muted text-xs text-left">
                <tr><th className="py-1">User</th><th>Tokens 5h</th><th>Est. cost 5h</th><th>Tokens 7d</th><th>Est. cost 7d</th></tr>
              </thead>
              <tbody>
                {asArray(w.users).map((u) => (
                  <tr key={u.account_uuid} className="border-t border-line">
                    <td className="py-1.5">{u.label || (typeof u.account_uuid === "string" ? u.account_uuid.slice(0, 8) + "…" : "Unknown")}</td>
                    <td>{fmt.num(u.tokens_5h)}</td><td>{fmt.usd(u.cost_usd_5h)}</td>
                    <td>{fmt.num(u.tokens_7d)}</td><td>{fmt.usd(u.cost_usd_7d)}</td>
                  </tr>
                ))}
                <tr className="border-t border-line font-semibold">
                  <td className="py-1.5">All users</td>
                  <td>{fmt.num(w.org?.tokens_5h)}</td><td>{fmt.usd(w.org?.cost_usd_5h)}</td>
                  <td>{fmt.num(w.org?.tokens_7d)}</td><td>{fmt.usd(w.org?.cost_usd_7d)}</td>
                </tr>
              </tbody>
            </table>
            <p className="text-muted text-xs mt-3">
              Token consumption counted from telemetry over the last 5 hours and 7 days. Anthropic does not publish
              token budgets for subscription limits, so these numbers cannot be converted into quota percentages.
              Cost is a list-price estimate, excl. tax.
            </p>
          </>
        )}
      </Panel>
    </>
  );
}

function Empty({ children }) {
  return <div className="text-muted text-sm py-6 text-center">{children}</div>;
}
