import React, { useCallback, useEffect, useMemo, useState } from "react";
import {
  ExternalLink, Gauge, LayoutDashboard, Menu, Monitor, Moon, PanelLeftClose, PanelLeftOpen,
  Server, Settings as SettingsIcon, Sun, UserPlus, Users as UsersIcon,
} from "lucide-react";
import { api, config, fmt } from "./api.js";
import { demoData } from "./demo.js";
import { useTheme } from "./theme.js";
import { Banner, ErrorBoundary, Segmented, StatusDot, asArray, cx } from "./ui.jsx";
import Overview from "./views/Overview.jsx";
import Users from "./views/Users.jsx";
import Limits from "./views/Limits.jsx";
import Enrollment from "./views/Enrollment.jsx";
import Resources from "./views/Resources.jsx";
import Settings from "./views/Settings.jsx";

// The unauthenticated LAN frontend must stay demo-only; live data requires a
// private origin (loopback via the SSH tunnel, or HTTPS behind an authenticated proxy).
export const PRIVATE_ORIGIN =
  location.protocol === "https:" || ["127.0.0.1", "localhost"].includes(location.hostname);

const REFRESH_MS = 20000;
const NAV = [
  { id: "overview", label: "Overview", icon: LayoutDashboard, view: Overview },
  { id: "users", label: "Users", icon: UsersIcon, view: Users },
  { id: "limits", label: "Limits", icon: Gauge, view: Limits },
  { id: "enrollment", label: "Enrollment", icon: UserPlus, view: Enrollment },
  { id: "resources", label: "Resources", icon: Server, view: Resources },
  { id: "settings", label: "Settings", icon: SettingsIcon, view: Settings },
];

const routeFromHash = () => {
  const id = location.hash.replace(/^#\/?/, "").split("?")[0];
  return NAV.some((n) => n.id === id) ? id : "overview";
};

// Live responses are envelopes; unwrap them and record (never hide) bad shapes.
const SHAPES = {
  summary: ["obj"], models: ["arr", "models"], usageUsers: ["arr", "users"], users: ["arr", "users"],
  resources: ["arr", "resources"], windows: ["objWith", "users"], quotaActual: ["objWith", "accounts"],
  employees: ["arr", "employees"], fleet: ["obj"], telemetryHealth: ["obj"], trend: ["objWith", "series"],
  alerts: ["objWith", "events"], alertConfig: ["obj"], whoami: ["obj"],
};
const LOADERS = {
  summary: () => api.summary(), models: () => api.models(), usageUsers: () => api.usageUsers(),
  users: () => api.users(), resources: () => api.resources(), windows: () => api.windows(),
  quotaActual: () => api.quotaActual(), employees: () => api.employees(), fleet: () => api.fleet(),
  telemetryHealth: () => api.telemetryHealth(), trend: () => api.quotaTrend(168), alerts: () => api.alerts(168),
  alertConfig: () => api.alertConfig(), whoami: () => api.whoami(),
};

function unwrap(key, resp) {
  const [kind, field] = SHAPES[key];
  const isObj = resp && typeof resp === "object" && !Array.isArray(resp);
  if (kind === "arr") return isObj && Array.isArray(resp[field]) ? resp[field] : undefined;
  if (kind === "objWith") return isObj && Array.isArray(resp[field]) ? resp : undefined;
  return isObj ? resp : undefined;
}

export default function App() {
  const [route, setRoute] = useState(routeFromHash);
  const [demo, setDemo] = useState(!PRIVATE_ORIGIN || !config.key);
  const [conn, setConn] = useState({ ok: null, at: null, msg: "" });
  const [data, setData] = useState({});
  const [problems, setProblems] = useState([]);
  const [loading, setLoading] = useState(false);
  const [collapsed, setCollapsed] = useState(() => localStorage.getItem("synergia.sidebar") === "collapsed");
  const [mobileOpen, setMobileOpen] = useState(false);
  const [themePref, setThemePref, theme] = useTheme();
  const live = PRIVATE_ORIGIN && !demo;

  useEffect(() => {
    const on = () => { setRoute(routeFromHash()); setMobileOpen(false); };
    window.addEventListener("hashchange", on);
    return () => window.removeEventListener("hashchange", on);
  }, []);
  useEffect(() => { localStorage.setItem("synergia.sidebar", collapsed ? "collapsed" : "expanded"); }, [collapsed]);

  const load = useCallback(async () => {
    if (!live) {
      setProblems([]);
      setData(demoData());
      setConn({ ok: null, at: Date.now(), msg: "Demo mode" });
      return;
    }
    setLoading(true);
    setData((d) => (d.source === "demo" ? {} : d)); // never show synthetic data as live
    try {
      const health = await api.health();
      const keys = Object.keys(LOADERS);
      const results = await Promise.allSettled(keys.map((k) => LOADERS[k]()));
      const next = { source: "live" };
      const bad = [];
      results.forEach((r, i) => {
        const k = keys[i];
        if (r.status === "fulfilled") {
          const v = unwrap(k, r.value);
          if (v === undefined) bad.push(`${k} (unexpected response)`);
          next[k] = v ?? null;
        } else {
          if (r.reason?.status === 401) throw r.reason;
          bad.push(`${k} (${r.reason?.message || "failed"})`);
          next[k] = null;
        }
      });
      setData(next);
      setProblems(bad);
      setConn({ ok: true, at: Date.now(), msg: health.prometheus_reachable ? "Connected" : "API up, Prometheus unreachable" });
    } catch (e) {
      setProblems([]);
      setConn({ ok: false, at: Date.now(), msg: e.status === 401 ? "API key rejected" : e.message });
    } finally {
      setLoading(false);
    }
  }, [live]);

  useEffect(() => {
    load();
    const t = setInterval(load, REFRESH_MS);
    return () => clearInterval(t);
  }, [load]);

  const current = NAV.find((n) => n.id === route) || NAV[0];
  const View = current.view;
  const ctx = useMemo(() => ({
    data, live, demo, reload: load, isAdmin: live ? data.whoami?.role === "admin" : false,
    setDemo, conn, problems, themePref, setThemePref, theme, privateOrigin: PRIVATE_ORIGIN,
  }), [data, live, demo, load, conn, problems, themePref, setThemePref, theme]);

  const grafanaUrl = `${config.grafana}${config.grafana.includes("?") ? "&" : "?"}theme=${theme}`;

  const sidebar = (
    <aside className={cx("flex h-full flex-col border-r border-line bg-sidebar transition-[width] duration-200",
      collapsed ? "w-[68px]" : "w-[244px]")} aria-label="Primary">
      <div className={cx("flex h-16 items-center gap-2.5 px-4", collapsed && "justify-center px-0")}>
        <BrandMark />
        {!collapsed && (
          <div className="leading-tight">
            <div className="font-serif text-[17px] font-semibold tracking-tight">Synergia</div>
            <div className="text-[11px] uppercase tracking-[0.14em] text-muted">CLI monitoring</div>
          </div>
        )}
      </div>
      <nav className="mt-2 flex-1 space-y-0.5 px-3">
        {NAV.map((n) => {
          const active = n.id === route;
          return (
            <a key={n.id} href={`#/${n.id}`} title={collapsed ? n.label : undefined} aria-current={active ? "page" : undefined}
              className={cx("group relative flex h-9 items-center gap-3 rounded-control px-3 text-sm transition-colors",
                collapsed && "justify-center px-0",
                active ? "bg-card font-medium text-ink shadow-card" : "text-muted hover:bg-card/60 hover:text-ink")}>
              {active && <span className="absolute left-0 top-2 h-5 w-[3px] rounded-r bg-accent" />}
              <n.icon size={17} strokeWidth={active ? 2 : 1.75} className={active ? "text-accent-ink" : ""} />
              {!collapsed && n.label}
            </a>
          );
        })}
      </nav>
      <div className={cx("space-y-3 border-t border-line p-3", collapsed && "flex flex-col items-center")}>
        <div className={cx("flex items-center gap-2 rounded-control px-2 py-1.5 text-xs", collapsed && "justify-center px-0")}
          title={conn.msg}>
          <StatusDot tone={!live ? "neutral" : conn.ok ? "ok" : conn.ok === false ? "crit" : "neutral"} pulse={loading}
            label={conn.msg || "Connection status"} />
          {!collapsed && (
            <div className="min-w-0">
              <div className="truncate font-medium text-ink">{live ? conn.msg || "Connecting…" : "Demo mode"}</div>
              <div className="text-muted">{conn.at ? `Updated ${new Date(conn.at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}` : "—"}</div>
            </div>
          )}
        </div>
        {!collapsed ? (
          <Segmented size="sm" value={themePref} onChange={setThemePref} ariaLabel="Theme" options={[
            { value: "light", icon: Sun, title: "Light theme" },
            { value: "dark", icon: Moon, title: "Dark theme" },
            { value: "system", icon: Monitor, title: "Match system" },
          ]} />
        ) : (
          <button className="rounded-control p-2 text-muted hover:bg-card hover:text-ink" title="Toggle theme"
            onClick={() => setThemePref(theme === "dark" ? "light" : "dark")}>
            {theme === "dark" ? <Moon size={16} /> : <Sun size={16} />}
          </button>
        )}
        <a href={grafanaUrl} target="_blank" rel="noreferrer" title="Open Grafana"
          className={cx("flex h-8 items-center gap-2 rounded-control px-2 text-[13px] text-muted transition-colors hover:bg-card hover:text-ink",
            collapsed && "justify-center px-0")}>
          <ExternalLink size={15} strokeWidth={1.8} />{!collapsed && "Open Grafana"}
        </a>
        <button onClick={() => setCollapsed((c) => !c)}
          className={cx("hidden h-8 w-full items-center gap-2 rounded-control px-2 text-[13px] text-muted hover:bg-card hover:text-ink lg:flex",
            collapsed && "justify-center px-0")}
          aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}>
          {collapsed ? <PanelLeftOpen size={15} /> : <><PanelLeftClose size={15} /> Collapse</>}
        </button>
      </div>
    </aside>
  );

  return (
    <div className="flex h-full">
      <div className="sticky top-0 hidden h-screen shrink-0 lg:block">{sidebar}</div>
      {mobileOpen && (
        <div className="fixed inset-0 z-40 lg:hidden" onClick={() => setMobileOpen(false)}>
          <div className="absolute inset-0 bg-ink/25" />
          <div className="relative h-full w-fit" onClick={(e) => e.stopPropagation()}>{sidebar}</div>
        </div>
      )}
      <div className="min-w-0 flex-1">
        <div className="sticky top-0 z-30 flex h-14 items-center gap-3 border-b border-line bg-canvas/95 px-4 backdrop-blur lg:hidden">
          <button onClick={() => { setCollapsed(false); setMobileOpen(true); }} className="rounded-control p-2 text-muted hover:bg-subtle" aria-label="Open menu">
            <Menu size={18} />
          </button>
          <BrandMark small /><span className="font-serif font-semibold">Synergia</span>
          <span className="ml-auto"><StatusDot tone={!live ? "neutral" : conn.ok ? "ok" : "crit"} label={conn.msg} /></span>
        </div>
        <main className="mx-auto w-full max-w-[1180px] px-5 py-8 sm:px-8 lg:py-10">
          <div className="mb-6 space-y-3 empty:hidden">
            {!PRIVATE_ORIGIN && (
              <Banner tone="warn" title="LAN preview: demo data only">
                This address is not private, so live employee data is disabled. Open Synergia through the SSH tunnel
                (http://127.0.0.1:5186) or the authenticated HTTPS proxy.
              </Banner>
            )}
            {demo && PRIVATE_ORIGIN && (
              <Banner tone="accent" title="Demo mode: synthetic data">
                Nothing on these pages is real usage. Add an API key in <a className="link" href="#/settings">Settings</a> to see live data.
              </Banner>
            )}
            {live && conn.ok === false && (
              <Banner tone="crit" title="Cannot reach the Synergia API">
                {conn.msg}. Check the API server URL and key in <a className="link" href="#/settings">Settings</a>.
              </Banner>
            )}
            {live && problems.length > 0 && (
              <Banner tone="warn" title="Some data could not be loaded">
                {problems.join("; ")}. Affected panels show Unknown, not zero.
              </Banner>
            )}
          </div>
          <ErrorBoundary key={route}>
            <View {...ctx} />
          </ErrorBoundary>
          <footer className="mt-16 border-t border-line pt-5 text-xs leading-relaxed text-muted">
            Subscription limits are actual values reported by each employee's own Claude Code. Token counts and costs are
            observed consumption and list-price estimates, shown separately. No prompts, responses or credentials are collected.
            {data.source === "demo" && " · Demo data"}
            {asArray(data.employees).length > 0 && live && ` · ${asArray(data.employees).length} registered · updated ${fmt.rel(Math.floor((conn.at || 0) / 1000))}`}
          </footer>
        </main>
      </div>
    </div>
  );
}

function BrandMark({ small }) {
  // Original Synergia mark: two interlocking arcs in a rounded square.
  const s = small ? 24 : 30;
  return (
    <svg width={s} height={s} viewBox="0 0 32 32" aria-hidden="true" className="shrink-0">
      <rect width="32" height="32" rx="8" fill="rgb(var(--c-accent))" />
      <path d="M11 11.5a5 5 0 0 1 9.4-2.4M21 20.5a5 5 0 0 1-9.4 2.4" stroke="#fff" strokeWidth="2.4" fill="none" strokeLinecap="round" />
      <circle cx="11" cy="16" r="2.2" fill="#fff" />
      <circle cx="21" cy="16" r="2.2" fill="#fff" />
    </svg>
  );
}
