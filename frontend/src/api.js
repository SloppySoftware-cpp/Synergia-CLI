// Minimal API client. The API base, Grafana URL, and API key are stored in
// localStorage (entered on the Settings page). The key is sent as X-API-Key.
// This is an internal, tunnelled tool; do not expose it on an untrusted LAN.

const LS = {
  base: "synergia.apiBase",
  key: "synergia.apiKey",
  grafana: "synergia.grafanaUrl",
};

// The base is the API *server* origin; request paths already start with /api.
// Accept "http://host:8000", "http://host:8000/" or "http://host:8000/api" alike,
// so a value typed either way cannot produce /api/api/... (404).
export function normalizeBase(v) {
  let b = String(v || "").trim().replace(/\/+$/, "");
  if (b.toLowerCase().endsWith("/api")) b = b.slice(0, -4);
  return b;
}

// Default: the API on the same host, port 8000 (matches the SSH-tunnel layout
// 127.0.0.1:5186 -> 127.0.0.1:8000). Override in Settings for HTTPS proxies.
function defaultBase() {
  return `${location.protocol}//${location.hostname}:8000`;
}

export const config = {
  get base() {
    // Ignore anything that is not an absolute http(s) URL (empty, "null",
    // a typo) and fall back to the default rather than requesting junk paths.
    const stored = normalizeBase(localStorage.getItem(LS.base));
    return /^https?:\/\/[^/]+/i.test(stored) ? stored : defaultBase();
  },
  set base(v) {
    localStorage.setItem(LS.base, normalizeBase(v));
  },
  get key() {
    return localStorage.getItem(LS.key) || "";
  },
  set key(v) {
    localStorage.setItem(LS.key, v);
  },
  get grafana() {
    return localStorage.getItem(LS.grafana) || "http://127.0.0.1:5190";
  },
  set grafana(v) {
    localStorage.setItem(LS.grafana, v);
  },
};

async function request(path, { method = "GET", body } = {}) {
  const headers = { "X-API-Key": config.key };
  if (body) headers["Content-Type"] = "application/json";
  const res = await fetch(config.base + path, {
    method,
    headers,
    body: body ? JSON.stringify(body) : undefined,
  });
  const text = await res.text();
  let data = null;
  let json = true;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    json = false;
  }
  if (!res.ok || !json) {
    const detail = !json
      ? "non-JSON response; check the API server URL in Settings"
      : data && typeof data.detail === "string" ? data.detail : res.statusText;
    const err = new Error(`HTTP ${res.status} on ${path}: ${detail}`);
    err.status = res.status;
    throw err;
  }
  return data;
}

export const api = {
  health: () => request("/api/health"),
  summary: (q = "") => request(`/api/usage/summary${q}`),
  usageUsers: (q = "") => request(`/api/usage/users${q}`),
  models: (q = "") => request(`/api/usage/models${q}`),
  history: (q = "") => request(`/api/usage/history${q}`),
  quota: () => request("/api/usage/quota"),
  // ACTUAL subscription limits reported by each user's Claude Code (/usage).
  quotaActual: () => request("/api/quota"),
  // OBSERVED OpenTelemetry consumption in rolling 5h / 7d windows (not quota).
  windows: () => request("/api/usage/windows"),
  users: () => request("/api/users"),
  enroll: (b) => request("/api/users", { method: "POST", body: b }),
  unenroll: (uuid) =>
    request(`/api/users/${encodeURIComponent(uuid)}`, { method: "DELETE" }),
  resources: () => request("/api/resources"),
  addResource: (b) => request("/api/resources", { method: "POST", body: b }),
};

// Formatting that never turns Unknown (null) into a misleading zero.
export const fmt = {
  num(v) {
    return v === null || v === undefined ? "Unknown" : Math.round(v).toLocaleString();
  },
  usd(v) {
    return v === null || v === undefined
      ? "Unknown"
      : "$" + Number(v).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  },
  dur(sec) {
    if (sec === null || sec === undefined) return "Unknown";
    const m = Math.floor(sec / 60);
    if (m < 60) return `${m}m`;
    const h = Math.floor(m / 60);
    return `${h}h ${m % 60}m`;
  },
  pct(v) {
    return v === null || v === undefined ? "Unknown" : `${Number(v).toFixed(0)}%`;
  },
  ago(sec) {
    if (sec === null || sec === undefined) return "Unknown";
    if (sec < 90) return `${Math.max(0, Math.round(sec))}s ago`;
    if (sec < 5400) return `${Math.round(sec / 60)}m ago`;
    return `${Math.round(sec / 3600)}h ago`;
  },
  time(ts) {
    return ts ? new Date(ts * 1000).toLocaleString() : "Unknown";
  },
};
