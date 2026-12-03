// Minimal API client. The API base, Grafana URL, and API key are stored in
// localStorage (entered on the Settings page). The key is sent as X-API-Key.
// This is an internal, tunnelled tool; do not expose it on an untrusted LAN.

const LS = {
  base: "synergia.apiBase",
  key: "synergia.apiKey",
  grafana: "synergia.grafanaUrl",
};

export const config = {
  get base() {
    return localStorage.getItem(LS.base) || "/api";
  },
  set base(v) {
    localStorage.setItem(LS.base, v);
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
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = { detail: text };
  }
  if (!res.ok) {
    const err = new Error((data && data.detail) || `HTTP ${res.status}`);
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
  time(ts) {
    return ts ? new Date(ts * 1000).toLocaleString() : "Unknown";
  },
};
