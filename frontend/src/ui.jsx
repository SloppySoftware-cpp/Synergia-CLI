// Synergia UI kit: small, reusable, token-driven components.
import React, { useEffect, useId, useRef, useState } from "react";
import { AlertTriangle, Check, Copy, Info, Loader2, X, XCircle } from "lucide-react";
import { fmt } from "./api.js";

export const cx = (...c) => c.filter(Boolean).join(" ");
export const asArray = (v) => (Array.isArray(v) ? v : []);

// ---------------------------------------------------------------- layout
export function PageHeader({ title, description, actions, eyebrow }) {
  return (
    <div className="mb-8 flex flex-wrap items-end justify-between gap-4">
      <div className="max-w-2xl">
        {eyebrow && <div className="mb-1 text-xs font-medium uppercase tracking-[0.12em] text-muted">{eyebrow}</div>}
        <h1 className="font-serif text-[32px] font-medium leading-tight tracking-[-0.01em]">{title}</h1>
        {description && <p className="mt-2 text-[15px] leading-relaxed text-muted">{description}</p>}
      </div>
      {actions && <div className="flex items-center gap-2">{actions}</div>}
    </div>
  );
}

export function Card({ children, className, padded = true, ...rest }) {
  return (
    <section className={cx("rounded-card border border-line bg-card shadow-card", padded && "p-6", className)} {...rest}>
      {children}
    </section>
  );
}

export function CardHeader({ title, description, icon: Icon, actions, className }) {
  return (
    <div className={cx("mb-5 flex items-start justify-between gap-4", className)}>
      <div className="flex items-start gap-3">
        {Icon && (
          <span className="mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-control bg-subtle text-muted">
            <Icon size={16} strokeWidth={1.75} />
          </span>
        )}
        <div>
          <h2 className="text-[15px] font-semibold">{title}</h2>
          {description && <p className="mt-0.5 text-[13px] text-muted">{description}</p>}
        </div>
      </div>
      {actions && <div className="flex shrink-0 items-center gap-2">{actions}</div>}
    </div>
  );
}

// ---------------------------------------------------------------- controls
const BTN = {
  primary: "bg-accent text-white hover:bg-accent-hover font-semibold shadow-sm",
  secondary: "border border-line bg-card text-ink hover:bg-subtle",
  ghost: "text-muted hover:bg-subtle hover:text-ink",
  danger: "border border-crit/30 bg-card text-crit-ink hover:bg-crit/10",
  dark: "bg-ink text-canvas hover:opacity-90",
};

export function Button({ variant = "secondary", size = "md", icon: Icon, loading, className, children, ...rest }) {
  const sz = size === "sm" ? "h-8 px-3 text-[13px] gap-1.5" : "h-10 px-4 text-sm gap-2";
  return (
    <button
      className={cx("inline-flex items-center justify-center rounded-control transition-colors",
        "disabled:cursor-not-allowed disabled:opacity-50", sz, BTN[variant], className)}
      disabled={loading || rest.disabled} {...rest}>
      {loading ? <Loader2 size={15} className="animate-spin" /> : Icon && <Icon size={15} strokeWidth={1.9} />}
      {children}
    </button>
  );
}

export function Field({ label, hint, error, children, required, className }) {
  const id = useId();
  const child = React.isValidElement(children) ? React.cloneElement(children, { id, "aria-invalid": !!error }) : children;
  return (
    <div className={className}>
      {label && <label htmlFor={id} className="label">{label}{required && <span className="text-accent-ink"> *</span>}</label>}
      {child}
      {error ? <p className="mt-1 text-xs text-crit-ink">{error}</p> : hint && <p className="hint">{hint}</p>}
    </div>
  );
}

export function Segmented({ value, onChange, options, size = "md", ariaLabel }) {
  return (
    <div role="radiogroup" aria-label={ariaLabel}
      className={cx("inline-flex rounded-control border border-line bg-subtle p-0.5", size === "sm" && "text-xs")}>
      {options.map((o) => (
        <button key={o.value} role="radio" aria-checked={value === o.value} type="button"
          onClick={() => onChange(o.value)} title={o.title || o.label}
          className={cx("inline-flex items-center gap-1.5 rounded-[6px] px-3 transition-colors",
            size === "sm" ? "h-7" : "h-8 text-[13px]",
            value === o.value ? "bg-card text-ink shadow-card font-medium" : "text-muted hover:text-ink")}>
          {o.icon && <o.icon size={14} strokeWidth={1.8} />}
          {o.label && <span>{o.label}</span>}
        </button>
      ))}
    </div>
  );
}

// ---------------------------------------------------------------- status
const TONE = {
  neutral: "bg-subtle text-muted border-line",
  ok: "bg-ok/10 text-ok-ink border-ok/25",
  warn: "bg-warn/15 text-warn-ink border-warn/30",
  crit: "bg-crit/10 text-crit-ink border-crit/25",
  accent: "bg-accent/10 text-accent-ink border-accent/25",
};
const DOT = { neutral: "bg-muted/60", ok: "bg-ok", warn: "bg-warn", crit: "bg-crit", accent: "bg-accent" };

export function Badge({ tone = "neutral", dot, children, className, title }) {
  return (
    <span title={title} className={cx("inline-flex items-center gap-1.5 whitespace-nowrap rounded-full border px-2 py-0.5 text-xs font-medium", TONE[tone], className)}>
      {dot && <span className={cx("h-1.5 w-1.5 rounded-full", DOT[tone])} />}
      {children}
    </span>
  );
}

export function StatusDot({ tone = "neutral", pulse, label }) {
  return (
    <span className="relative inline-flex h-2 w-2" aria-label={label} title={label}>
      {pulse && <span className={cx("absolute inline-flex h-full w-full animate-ping rounded-full opacity-40", DOT[tone])} />}
      <span className={cx("relative inline-flex h-2 w-2 rounded-full", DOT[tone])} />
    </span>
  );
}

export const usageTone = (p) => (p === null || p === undefined ? "neutral" : p >= 90 ? "crit" : p >= 75 ? "warn" : "ok");

// Subscription usage bar. Unknown (null) renders as an empty, labeled track: never as 0%.
export function UsageBar({ percent, label, sublabel, resetsAt, state, compact }) {
  const known = percent !== null && percent !== undefined;
  const tone = usageTone(percent);
  const fill = { ok: "bg-ok", warn: "bg-warn", crit: "bg-crit", neutral: "bg-transparent" }[tone];
  return (
    <div>
      {!compact && (
        <div className="mb-1.5 flex items-baseline justify-between gap-3">
          <span className="text-[13px] font-medium">{label}</span>
          <span className="tabular text-[13px]">
            {known ? <><span className="font-semibold">{Math.round(percent)}%</span><span className="text-muted"> used · {Math.round(100 - percent)}% left</span></>
              : <span className="text-muted">Unknown</span>}
          </span>
        </div>
      )}
      <div className={cx("relative overflow-hidden rounded-full bg-subtle", compact ? "h-1.5" : "h-2")}
        role="meter" aria-valuemin={0} aria-valuemax={100} aria-valuenow={known ? percent : undefined}
        aria-label={label}>
        <div className={cx("h-full rounded-full transition-[width] duration-500", fill, state && state !== "current" && "opacity-50")}
          style={{ width: known ? `${Math.min(100, Math.max(0, percent))}%` : "0%" }} />
      </div>
      {!compact && (resetsAt || sublabel) && (
        <div className="mt-1.5 flex flex-wrap items-center gap-x-2 text-xs text-muted">
          {resetsAt && <span>Resets {fmt.until(resetsAt)} <span className="text-muted/80">({fmt.short(resetsAt)})</span></span>}
          {sublabel}
        </div>
      )}
    </div>
  );
}

export function Stat({ label, value, hint, icon: Icon, tone, loading }) {
  return (
    <Card className="flex flex-col justify-between">
      <div className="flex items-center justify-between">
        <span className="text-[13px] font-medium text-muted">{label}</span>
        {Icon && <Icon size={16} strokeWidth={1.75} className={cx("text-muted", tone === "ok" && "text-ok", tone === "warn" && "text-warn-ink", tone === "crit" && "text-crit")} />}
      </div>
      {loading ? <div className="skeleton mt-4 h-8 w-20" /> : (
        <div className="tabular mt-3 font-serif text-[32px] font-medium leading-none tracking-tight">{value}</div>
      )}
      {hint && <div className="mt-2 text-xs text-muted">{hint}</div>}
    </Card>
  );
}

// ---------------------------------------------------------------- feedback
export function Banner({ tone = "accent", title, children, icon, action }) {
  const Icon = icon || (tone === "crit" ? XCircle : tone === "warn" ? AlertTriangle : Info);
  const styles = {
    accent: "border-accent/30 bg-accent/[0.06]", warn: "border-warn/40 bg-warn/[0.08]",
    crit: "border-crit/30 bg-crit/[0.06]", ok: "border-ok/30 bg-ok/[0.06]", neutral: "border-line bg-subtle",
  };
  const ic = { accent: "text-accent-ink", warn: "text-warn-ink", crit: "text-crit-ink", ok: "text-ok-ink", neutral: "text-muted" };
  return (
    <div role={tone === "crit" ? "alert" : "status"} className={cx("flex items-start gap-3 rounded-card border px-4 py-3 text-sm", styles[tone])}>
      <Icon size={17} strokeWidth={1.8} className={cx("mt-0.5 shrink-0", ic[tone])} />
      <div className="min-w-0 flex-1">
        {title && <div className="font-medium">{title}</div>}
        {children && <div className={cx("text-muted", title && "mt-0.5")}>{children}</div>}
      </div>
      {action}
    </div>
  );
}

export function EmptyState({ icon: Icon, title, children, action }) {
  return (
    <div className="flex flex-col items-center justify-center px-6 py-12 text-center">
      {Icon && <span className="mb-3 flex h-11 w-11 items-center justify-center rounded-full bg-subtle text-muted"><Icon size={20} strokeWidth={1.6} /></span>}
      <div className="text-[15px] font-medium">{title}</div>
      {children && <p className="mt-1 max-w-md text-sm text-muted">{children}</p>}
      {action && <div className="mt-4">{action}</div>}
    </div>
  );
}

export function Loading({ rows = 3 }) {
  return (
    <div className="space-y-3" aria-busy="true" aria-label="Loading">
      {Array.from({ length: rows }).map((_, i) => <div key={i} className="skeleton h-10 w-full" />)}
    </div>
  );
}

// ---------------------------------------------------------------- tables
export function Table({ children, className }) {
  return (
    <div className={cx("overflow-x-auto", className)}>
      <table className="w-full border-collapse text-sm">{children}</table>
    </div>
  );
}
export function Th({ children, className, align, ...rest }) {
  return <th className={cx("whitespace-nowrap border-b border-line bg-subtle/60 px-4 py-2.5 text-left text-xs font-medium text-muted first:rounded-tl-control last:rounded-tr-control",
    align === "right" && "text-right", className)} {...rest}>{children}</th>;
}
export function Td({ children, className, align, ...rest }) {
  return <td className={cx("border-b border-line/70 px-4 py-3 align-middle", align === "right" && "text-right tabular", className)} {...rest}>{children}</td>;
}

// ---------------------------------------------------------------- dialog
export function Dialog({ open, onClose, title, description, children, footer, wide }) {
  const ref = useRef(null);
  useEffect(() => {
    if (!open) return undefined;
    const prev = document.activeElement;
    ref.current?.focus();
    const onKey = (e) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => { window.removeEventListener("keydown", onKey); prev?.focus?.(); };
  }, [open, onClose]);
  if (!open) return null;
  return (
    <div className="fixed inset-0 z-50 flex items-start justify-center overflow-y-auto bg-ink/25 p-4 pt-[8vh] backdrop-blur-[1px]"
      onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div ref={ref} tabIndex={-1} role="dialog" aria-modal="true" aria-label={title}
        className={cx("w-full rounded-card border border-line bg-card shadow-pop outline-none", wide ? "max-w-3xl" : "max-w-lg")}>
        <div className="flex items-start justify-between gap-4 border-b border-line px-6 py-4">
          <div>
            <h2 className="font-serif text-xl font-medium">{title}</h2>
            {description && <p className="mt-1 text-sm text-muted">{description}</p>}
          </div>
          <button onClick={onClose} className="rounded-control p-1.5 text-muted hover:bg-subtle hover:text-ink" aria-label="Close">
            <X size={18} />
          </button>
        </div>
        <div className="px-6 py-5">{children}</div>
        {footer && <div className="flex justify-end gap-2 border-t border-line bg-subtle/40 px-6 py-3">{footer}</div>}
      </div>
    </div>
  );
}

export function ConfirmDialog({ open, onClose, onConfirm, title, children, confirmLabel = "Confirm", danger, busy }) {
  return (
    <Dialog open={open} onClose={onClose} title={title}
      footer={<>
        <Button onClick={onClose}>Cancel</Button>
        <Button variant={danger ? "danger" : "primary"} loading={busy} onClick={onConfirm}>{confirmLabel}</Button>
      </>}>
      <div className="text-sm text-muted">{children}</div>
    </Dialog>
  );
}

// ---------------------------------------------------------------- misc
export function CopyField({ value, label, secret, multiline }) {
  const [copied, setCopied] = useState(false);
  async function copy() {
    try { await navigator.clipboard.writeText(value); } catch { /* clipboard blocked: user can select manually */ }
    setCopied(true);
    setTimeout(() => setCopied(false), 1600);
  }
  return (
    <div>
      {label && <div className="label">{label}</div>}
      <div className="group relative rounded-control border border-line bg-subtle/60">
        <pre className={cx("overflow-x-auto px-3 py-2.5 pr-12 font-mono text-[12.5px] leading-relaxed text-ink",
          multiline ? "whitespace-pre-wrap break-all" : "whitespace-pre", secret && "select-all")}>{value}</pre>
        <button onClick={copy} aria-label="Copy to clipboard"
          className="absolute right-1.5 top-1.5 rounded-[6px] border border-line bg-card p-1.5 text-muted transition-colors hover:text-ink">
          {copied ? <Check size={14} className="text-ok" /> : <Copy size={14} />}
        </button>
      </div>
    </div>
  );
}

// Minimal SVG line chart (0-100 percent scale). series: [{label, color, points:[{t, v}]}]
export function LineChart({ series, height = 160, yMax = 100, threshold }) {
  const pts = series.flatMap((s) => s.points);
  if (!pts.length) return <div className="flex h-24 items-center justify-center text-sm text-muted">No history yet</div>;
  const t0 = Math.min(...pts.map((p) => p.t)), t1 = Math.max(...pts.map((p) => p.t));
  const W = 600, H = height, pad = 6;
  const x = (t) => pad + ((t - t0) / Math.max(1, t1 - t0)) * (W - pad * 2);
  const y = (v) => H - pad - (Math.min(yMax, v) / yMax) * (H - pad * 2);
  return (
    <div>
      <svg viewBox={`0 0 ${W} ${H}`} className="h-auto w-full" role="img"
        aria-label={series.map((s) => s.label).join(", ")} preserveAspectRatio="none">
        {[0, 25, 50, 75, 100].map((g) => (
          <line key={g} x1={pad} x2={W - pad} y1={y(g)} y2={y(g)} stroke="rgb(var(--c-line))" strokeWidth="1" />
        ))}
        {threshold && <line x1={pad} x2={W - pad} y1={y(threshold)} y2={y(threshold)} stroke="rgb(var(--c-crit))"
          strokeDasharray="4 4" strokeWidth="1" opacity="0.6" />}
        {series.map((s) => {
          const ps = s.points.filter((p) => p.v !== null && p.v !== undefined);
          if (!ps.length) return null;
          const d = ps.map((p, i) => `${i ? "L" : "M"}${x(p.t).toFixed(1)},${y(p.v).toFixed(1)}`).join(" ");
          return <path key={s.label} d={d} fill="none" stroke={s.color} strokeWidth="2" strokeLinejoin="round"
            vectorEffect="non-scaling-stroke" />;
        })}
      </svg>
      <div className="mt-2 flex flex-wrap items-center justify-between gap-3 text-xs text-muted">
        <div className="flex flex-wrap gap-4">
          {series.map((s) => (
            <span key={s.label} className="inline-flex items-center gap-1.5">
              <span className="h-0.5 w-4 rounded" style={{ background: s.color }} />{s.label}
            </span>
          ))}
        </div>
        <span>{fmt.short(t0)} – {fmt.short(t1)}</span>
      </div>
    </div>
  );
}

// Error boundary: one failing view never blanks the app.
export class ErrorBoundary extends React.Component {
  constructor(props) { super(props); this.state = { error: null }; }
  static getDerivedStateFromError(error) { return { error }; }
  componentDidCatch(error, info) { console.error("Synergia view error:", error, info); }
  render() {
    if (this.state.error) {
      return (
        <Card>
          <EmptyState icon={AlertTriangle} title="This view hit an error"
            action={<Button onClick={() => this.setState({ error: null })}>Try again</Button>}>
            {String(this.state.error?.message || this.state.error)}
          </EmptyState>
        </Card>
      );
    }
    return this.props.children;
  }
}
