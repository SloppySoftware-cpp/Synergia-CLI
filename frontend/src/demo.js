// Synthetic demo data. Every value here is fictional and shown only in demo mode,
// which the UI labels on every page. Shapes match the live API responses.
export function demoData() {
  const now = Math.floor(Date.now() / 1000);
  const q = (fh, wk, fhReset, wkReset, state = "current") => ({
    observed_at: now - 240, freshness: state === "current" ? "fresh" : "stale",
    five_hour: fh === undefined ? null : { percent_used: fh, percent_remaining: fh === null ? null : 100 - fh, resets_at: now + fhReset, state },
    weekly: wk === undefined ? null : { percent_used: wk, percent_remaining: wk === null ? null : 100 - wk, resets_at: now + wkReset, state },
  });
  const emp = (id, full_name, team, os, status, reporting, quota, extra = {}) => ({
    id, full_name, team, os, status, reporting, quota, email: `${full_name.toLowerCase().replace(/[^a-z]/g, "").slice(0, 2)}***@example.com`,
    subscription_type: "team", consent_status: status === "active" ? "granted" : "pending", employee_code: "",
    account_uuid: status === "active" ? `demo-${id.slice(-4)}` : null, created_at: now - 20 * 86400,
    last_quota_at: reporting === "reporting" ? now - 240 : reporting === "stale" ? now - 9000 : null,
    last_otel_at: status === "active" ? now - 1800 : null,
    last_report_at: reporting === "reporting" ? now - 240 : reporting === "stale" ? now - 9000 : null,
    quota_state: reporting === "reporting" ? "fresh" : reporting === "stale" ? "stale" : "never",
    telemetry_state: status === "active" ? "recent" : "never",
    credential: status === "active" ? { expires_at: now + 150 * 86400, last_used_at: now - 240 } : null,
    invitation: status === "invited" ? { state: "pending", created_at: now - 3600, expires_at: now + 20 * 3600 } : null,
    ...extra,
  });
  const employees = [
    emp("emp_demo0001", "Anika Rao", "DigitalX", "windows", "active", "reporting", q(92, 64, 5400, 3 * 86400)),
    emp("emp_demo0002", "Marcus Khan", "Industrial Webs", "macos", "active", "reporting", q(48, 81, 9000, 2 * 86400)),
    emp("emp_demo0003", "Lena Fischer", "INGSOL Labs", "linux", "active", "stale", q(null, 37, -600, 4 * 86400, "stale"),
      { quota: { observed_at: now - 9000, freshness: "stale", five_hour: { percent_used: null, percent_remaining: null, last_reported_percent: 71, resets_at: now - 600, state: "reset_since_observation" }, weekly: { percent_used: 37, percent_remaining: 63, resets_at: now + 4 * 86400, state: "stale" } } }),
    emp("emp_demo0004", "Daniel Okafor", "EnergyX", "windows", "active", "reporting", q(12, 23, 14000, 5 * 86400)),
    emp("emp_demo0005", "Priya Menon", "DigitalX", "macos", "invited", "not_enrolled", q()),
  ];
  employees[4].quota = { observed_at: null, freshness: "none", five_hour: null, weekly: null };
  const trend = Array.from({ length: 48 }, (_, i) => {
    const t = (Math.floor(now / 3600) - 47 + i) * 3600;
    const wave = (i % 10) * 7;
    return { t, five_hour: { accounts: 4, avg: 25 + wave * 0.6, max: Math.min(100, 40 + wave) }, weekly: { accounts: 4, avg: 40 + i * 0.45, max: 55 + i * 0.55 } };
  });
  return {
    source: "demo",
    whoami: { role: "admin", env: "demo" },
    summary: {
      basis: "cumulative_observed_to_date",
      tokens: { input: 820000, output: 410000, cacheRead: 9100000, cacheCreation: 2300000 },
      total_tokens: 12630000, estimated_cost_usd: 184.52, sessions: 143,
      active_time_seconds: 61400, active_users: 4, last_activity: now - 3600,
    },
    models: [
      { model: "claude-opus-5-5", total_tokens: 9100000, estimated_cost_usd: 142.1 },
      { model: "claude-sonnet-5-5", total_tokens: 2800000, estimated_cost_usd: 34.2 },
      { model: "claude-haiku-5-5", total_tokens: 730000, estimated_cost_usd: 8.2 },
    ],
    usageUsers: [
      { account_uuid: "demo-0001", label: "Anika Rao", team: "DigitalX", enrolled: true, total_tokens: 5160000, estimated_cost_usd: 78.3, sessions: 54, tokens: {} },
      { account_uuid: "demo-0002", label: "Marcus Khan", team: "Industrial Webs", enrolled: true, total_tokens: 3630000, estimated_cost_usd: 55.1, sessions: 41, tokens: {} },
      { account_uuid: "demo-0003", label: "Lena Fischer", team: "INGSOL Labs", enrolled: true, total_tokens: 2390000, estimated_cost_usd: 36.4, sessions: 29, tokens: {} },
      { account_uuid: "demo-0004", label: "Daniel Okafor", team: "EnergyX", enrolled: true, total_tokens: 1000000, estimated_cost_usd: 14.7, sessions: 19, tokens: {} },
      { account_uuid: "demo-9f3a", label: "", team: "", enrolled: false, total_tokens: 450000, estimated_cost_usd: 6.8, sessions: 7, tokens: {} },
    ],
    users: [{ account_uuid: "demo-9f3a", label: "", team: "", enrolled: false, has_telemetry: true }],
    windows: {
      basis: "observed_consumption_not_quota",
      org: { tokens_5h: 610000, cost_usd_5h: 9.4, tokens_7d: 8790000, cost_usd_7d: 133.4 },
      users: [
        { account_uuid: "demo-0001", label: "Anika Rao", team: "DigitalX", tokens_5h: 420000, cost_usd_5h: 6.3, tokens_7d: 5160000, cost_usd_7d: 78.3 },
        { account_uuid: "demo-0002", label: "Marcus Khan", team: "Industrial Webs", tokens_5h: 190000, cost_usd_5h: 3.1, tokens_7d: 3630000, cost_usd_7d: 55.1 },
      ],
    },
    employees,
    fleet: { registered: 5, connected: 4, recently_reporting: 3, stale_or_offline: 1, pending_enrollment: 1, revoked: 0, approaching_limits: 2, as_of: now },
    telemetryHealth: { database: true, database_kind: "postgres", prometheus: true, collector_scrape_up: true, gateway: true, gateway_url_for_clients: "http://127.0.0.1:8787" },
    trend: { series: trend, note: "Per-account limits. Unused quota is not transferable between accounts." },
    alerts: { events: [
      { id: "al_d1", at: now - 1200, rule: "quota.five_hour", severity: "high", message: "Anika Rao (DigitalX): five-hour limit at 92% (threshold 90%), resets soon." },
      { id: "al_d2", at: now - 5400, rule: "quota.weekly", severity: "warning", message: "Marcus Khan (Industrial Webs): weekly limit at 81% (threshold 80%)." },
      { id: "al_d3", at: now - 8000, rule: "quota.stale", severity: "warning", message: "Lena Fischer (INGSOL Labs): no quota report (last 150 min ago). Check the agent and network path." },
    ] },
    alertConfig: { enabled: true, five_hour_thresholds: [80, 90, 100], weekly_thresholds: [80, 90, 100], stale_minutes: 60,
      telemetry_grace_hours: 48, cooldown_minutes: 360, channel: { type: "none", url: "", detail: "aggregate", private_channel_confirmed: false },
      notify_token_configured: false, evaluator_enabled: true },
    resources: [
      { name: "dev-pool-01", ssh_alias: "dev-pool", owner: "Shared", team: "DigitalX", notes: "Shared build host" },
      { name: "gpu-lab-02", ssh_alias: "gpu-lab", owner: "INGSOL Labs", team: "INGSOL Labs", notes: "" },
    ],
    quotaActual: { accounts: [] },
  };
}
