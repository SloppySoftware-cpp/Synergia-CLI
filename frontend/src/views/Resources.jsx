import React, { useState } from "react";
import { Plus, Server, Terminal } from "lucide-react";
import { api } from "../api.js";
import { Banner, Button, Card, CardHeader, CopyField, Dialog, EmptyState, Field, PageHeader, asArray } from "../ui.jsx";

const EMPTY = { name: "", ssh_alias: "", owner: "", team: "", notes: "" };

export default function Resources({ data, live, isAdmin, reload }) {
  const [form, setForm] = useState(EMPTY);
  const [connect, setConnect] = useState(null);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const list = asArray(data.resources);

  async function add(e) {
    e.preventDefault();
    setBusy(true); setErr("");
    try { await api.addResource(form); setForm(EMPTY); reload(); }
    catch (x) { setErr(x.message); } finally { setBusy(false); }
  }

  return (
    <>
      <PageHeader eyebrow="Infrastructure" title="Resources"
        description="Registered compute hosts. Connect with your own SSH identity; Synergia never shares Claude sessions or credentials between employees." />
      {list.length === 0 ? (
        <Card><EmptyState icon={Server} title="No resources registered">Add a host below to make it available here.</EmptyState></Card>
      ) : (
        <div className="grid gap-5 md:grid-cols-2 xl:grid-cols-3">
          {list.map((r) => (
            <Card key={r.name} className="flex flex-col">
              <div className="flex items-start justify-between gap-3">
                <div className="flex items-center gap-3">
                  <span className="flex h-9 w-9 items-center justify-center rounded-control bg-subtle text-muted"><Server size={17} strokeWidth={1.75} /></span>
                  <div>
                    <div className="font-medium">{r.name}</div>
                    <div className="text-xs text-muted">{r.team || "No team"} · {r.owner || "Unowned"}</div>
                  </div>
                </div>
              </div>
              <div className="mt-4 text-sm text-muted">SSH alias <code className="font-mono text-[13px] text-ink">{r.ssh_alias || r.name}</code></div>
              {r.notes && <p className="mt-1 text-sm text-muted">{r.notes}</p>}
              <div className="mt-auto pt-5"><Button size="sm" icon={Terminal} onClick={() => setConnect(r)}>Connect</Button></div>
            </Card>
          ))}
        </div>
      )}

      <Card className="mt-8">
        <CardHeader icon={Plus} title="Register a resource" description="Inventory only: no passwords or keys are stored." />
        {!(live && isAdmin) && <div className="mb-4"><Banner tone="neutral">{live ? "Administrator key required." : "Disabled in demo mode."}</Banner></div>}
        <form onSubmit={add} className="grid gap-4 md:grid-cols-3">
          {[["name", "Name or host label", true], ["ssh_alias", "SSH alias"], ["owner", "Owner"], ["team", "Team"], ["notes", "Notes (no secrets)"]].map(([k, label, req]) => (
            <Field key={k} label={label} required={req}>
              <input className="input" disabled={!(live && isAdmin)} required={req} value={form[k]} onChange={(e) => setForm({ ...form, [k]: e.target.value })} />
            </Field>
          ))}
          <div className="flex items-end"><Button variant="primary" icon={Plus} loading={busy} disabled={!(live && isAdmin)}>Add resource</Button></div>
        </form>
        {err && <p className="mt-3 text-sm text-crit-ink">{err}</p>}
      </Card>

      <Dialog open={!!connect} onClose={() => setConnect(null)} title={`Connect to ${connect?.name}`}
        description="Uses the SSH alias from your own ~/.ssh/config and your own key."
        footer={<Button onClick={() => setConnect(null)}>Done</Button>}>
        {connect && (
          <div className="space-y-4">
            <CopyField label="Command" value={`ssh ${connect.ssh_alias || connect.name}`} />
            <Banner tone="neutral">
              Connect with your individual SSH identity. Each person runs Claude Code under their own Claude login on the host;
              Synergia never connects you to another employee's Claude session.
            </Banner>
          </div>
        )}
      </Dialog>
    </>
  );
}
