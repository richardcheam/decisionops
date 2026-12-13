import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import type { Request } from "./api";
import { shortDate } from "./api";

type AgentKey = { id: string; label: string; scopes: string[]; daily_investigations: number; calls_per_minute: number; created_at: string; revoked_at: string | null };
type IntakeKey = { id: string; label: string; created_at: string; revoked_at: string | null };
type Settings = { webhook_url: string | null; auto_investigate: boolean; auto_daily_cap: number; webhook_secret: string | null };
type Delivery = { id: string; event: string; status: "pending" | "delivered" | "failed"; attempts: number; max_attempts: number; last_error: string | null; created_at: string; delivered_at: string | null };
type Shown = { kind: "agent" | "intake"; id: string; label: string; secret: string };

const SECRET_NOTE = "Shown once. Only a fingerprint is stored, so it cannot be shown again.";
const defaultMcp = () => {
  const { protocol, hostname, origin } = window.location;
  return protocol === "https:" ? `${origin}/mcp` : `http://${hostname}:8766/mcp`;
};

export function ClientConfig({ address, secret }: { address: string; secret: string }) {
  const key = secret || "dok_PASTE_THE_KEY_HERE";
  const http = address.startsWith("http://");
  const code = `claude mcp add --transport http decisionops ${address} \\\n  --header "Authorization: Bearer ${key}"`;
  const desktop = JSON.stringify({
    mcpServers: { decisionops: {
      command: "npx",
      args: ["-y", "mcp-remote", address, ...(http ? ["--allow-http"] : []), "--header", "Authorization:${DECISIONOPS_AUTH}"],
      env: { DECISIONOPS_AUTH: `Bearer ${key}` },
    } },
  }, null, 2);
  return <div className="cp-config">
    <Snippet title="Claude Code" hint="Run it from a separate folder, with the default local scope. Never add --scope project: that writes the key into .mcp.json." text={code} />
    <Snippet title="Claude Desktop" hint="Add it to claude_desktop_config.json, then restart the app. Needs Node 20 or later." text={desktop} />
  </div>;
}

function Snippet({ title, hint, text }: { title: string; hint: string; text: string }) {
  const [copied, setCopied] = useState(false);
  return <div className="cp-snippet">
    <div className="cp-snippet-head"><b>{title}</b>
      <button type="button" className="cp-btn" aria-label={`Copy the ${title} configuration`}
        onClick={() => { void navigator.clipboard?.writeText(text); setCopied(true); window.setTimeout(() => setCopied(false), 1500); }}>{copied ? "Copied" : "Copy"}</button></div>
    <pre className="cp-code" tabIndex={0}>{text}</pre>
    <small className="cp-muted">{hint}</small>
  </div>;
}

function SecretBox({ shown, onDone }: { shown: Shown; onDone: () => void }) {
  const [copied, setCopied] = useState(false);
  return <div className="cp-secret" role="status">
    <b>{shown.kind === "agent" ? "Agent key" : "Signing secret"} for “{shown.label}”</b>
    <code data-testid="secret">{shown.secret}</code>
    <div className="cp-actions">
      <button type="button" className="cp-btn primary" onClick={() => { void navigator.clipboard?.writeText(shown.secret); setCopied(true); }}>{copied ? "Copied" : "Copy"}</button>
      <button type="button" className="cp-btn" onClick={onDone}>I have saved it</button>
    </div>
    <small className="cp-muted">{SECRET_NOTE}</small>
  </div>;
}

export function IntegrationsPanel({ request, onClose }: { request: Request; onClose: () => void }) {
  const ref = useRef<HTMLDialogElement>(null);
  const [agents, setAgents] = useState<AgentKey[]>([]);
  const [intake, setIntake] = useState<IntakeKey[]>([]);
  const [settings, setSettings] = useState<Settings>();
  const [deliveries, setDeliveries] = useState<Delivery[]>([]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [shown, setShown] = useState<Shown | null>(null);
  const [label, setLabel] = useState("");
  const [investigate, setInvestigate] = useState(false);
  const [daily, setDaily] = useState("10");
  const [intakeLabel, setIntakeLabel] = useState("");
  const [url, setUrl] = useState("");
  const [auto, setAuto] = useState(false);
  const [cap, setCap] = useState("10");
  const [saved, setSaved] = useState(false);
  const [address, setAddress] = useState(defaultMcp());

  useLayoutEffect(() => { const node = ref.current!; node.showModal(); return () => node.close(); }, []);
  async function load() {
    try {
      const [a, i, s, d] = await Promise.all([
        request<{ keys: AgentKey[] }>("/api/agent-keys"), request<{ keys: IntakeKey[] }>("/api/integrations/keys"),
        request<Settings>("/api/integrations/settings"), request<{ deliveries: Delivery[] }>("/api/integrations/deliveries"),
      ]);
      setAgents(a.keys); setIntake(i.keys); setSettings(s); setDeliveries(d.deliveries);
      setUrl(s.webhook_url ?? ""); setAuto(s.auto_investigate); setCap(String(s.auto_daily_cap));
    } catch (failure) { setError((failure as Error).message); }
  }
  useEffect(() => { void load(); }, []);

  async function act(work: () => Promise<void>) {
    setBusy(true); setError(""); setSaved(false);
    try { await work(); await load(); } catch (failure) { setError((failure as Error).message); } finally { setBusy(false); }
  }
  const dailyNumber = Number(daily);
  const dailyOk = Number.isInteger(dailyNumber) && dailyNumber >= 0 && dailyNumber <= 1000;
  const capNumber = Number(cap);
  const capOk = Number.isInteger(capNumber) && capNumber >= 0 && capNumber <= 1000;
  const active = <T extends { revoked_at: string | null }>(rows: T[]) => rows.filter(row => !row.revoked_at);

  return createPortal(<dialog ref={ref} id="cp-dialog" className="cp-dialog cp-wide" aria-labelledby="cp-int-title"
    onCancel={event => { event.preventDefault(); if (!busy) onClose(); }}>
    <div className="cp-panel">
      <header className="cp-dialog-head">
        <h2 id="cp-int-title">Integrations</h2>
        <button type="button" className="cp-icon" aria-label="Close" disabled={busy} onClick={onClose}>×</button>
      </header>
      <div className="cp-panel-body" tabIndex={0} aria-label="Integrations settings">
      <p className="cp-muted">Connect assistants and systems you already use. No key or signature can approve, confirm, create or send anything: those stay with a person.</p>
      {error && <p className="cp-error" role="alert">{error}</p>}
      {shown && <SecretBox shown={shown} onDone={() => setShown(null)} />}

      <section className="cp-section" aria-labelledby="cp-int-agents">
        <h3 id="cp-int-agents">Agent keys (MCP)</h3>
        <p className="cp-muted">Read-only unless you enable <i>investigate</i>, which lets an assistant start an investigation or prepare a batch, up to the daily cap.</p>
        <form className="cp-inline" onSubmit={event => {
          event.preventDefault();
          void act(async () => {
            const made = await request<{ id: string; secret: string }>("/api/agent-keys",
              { label: label.trim(), can_investigate: investigate, daily_investigations: dailyNumber });
            setShown({ kind: "agent", id: made.id, label: label.trim(), secret: made.secret });
            setLabel(""); setInvestigate(false);
          });
        }}>
          <label className="cp-field">Label<input aria-label="Agent key label" value={label} maxLength={80} placeholder="Claude Code on my laptop" onChange={event => setLabel(event.target.value)} /></label>
          <label className="cp-check"><input type="checkbox" checked={investigate} onChange={event => setInvestigate(event.target.checked)} />Allow investigate</label>
          <label className="cp-field">Daily investigations<input aria-label="Daily investigations" inputMode="numeric" value={daily} onChange={event => setDaily(event.target.value)} /></label>
          <button className="cp-btn primary" type="submit" disabled={busy || !label.trim() || !dailyOk}>Issue key</button>
        </form>
        <ul className="cp-keylist" aria-label="Agent keys">{agents.length ? agents.map(key => <li key={key.id} className={key.revoked_at ? "gone" : ""}>
          <span><b>{key.label}</b> <small className="cp-muted">{key.id} · {key.scopes.join(" + ")} · {key.daily_investigations}/day · {key.calls_per_minute}/min</small></span>
          {key.revoked_at ? <span className="cp-tag red">revoked</span> : <span className="cp-key-actions">
            <button className="cp-btn" disabled={busy} onClick={() => void act(async () => { await request(`/api/agent-keys/${key.id}/scope`, { can_investigate: !key.scopes.includes("investigate") }); })}>
              {key.scopes.includes("investigate") ? "Make read-only" : "Allow investigate"}</button>
            <button className="cp-btn" disabled={busy} onClick={() => void act(async () => { await request(`/api/agent-keys/${key.id}/revoke`, {}); })}>Revoke</button></span>}
        </li>) : <li className="cp-muted">No agent keys yet.</li>}</ul>
      </section>

      <section className="cp-section" aria-labelledby="cp-int-intake">
        <h3 id="cp-int-intake">Intake keys (helpdesk and carrier)</h3>
        <p className="cp-muted">Signed requests to <code>/api/v1</code>. The signing secret is how your system proves a message is yours.</p>
        <form className="cp-inline" onSubmit={event => {
          event.preventDefault();
          void act(async () => {
            const made = await request<{ id: string; signing_secret: string }>("/api/integrations/keys", { label: intakeLabel.trim() });
            setShown({ kind: "intake", id: made.id, label: intakeLabel.trim(), secret: made.signing_secret });
            setIntakeLabel("");
          });
        }}>
          <label className="cp-field">Label<input aria-label="Intake key label" value={intakeLabel} maxLength={80} placeholder="Helpdesk" onChange={event => setIntakeLabel(event.target.value)} /></label>
          <button className="cp-btn primary" type="submit" disabled={busy || !intakeLabel.trim()}>Issue intake key</button>
        </form>
        <ul className="cp-keylist" aria-label="Intake keys">{intake.length ? intake.map(key => <li key={key.id} className={key.revoked_at ? "gone" : ""}>
          <span><b>{key.label}</b> <small className="cp-muted">{key.id} · {shortDate(key.created_at)}</small></span>
          {key.revoked_at ? <span className="cp-tag red">revoked</span>
            : <button className="cp-btn" disabled={busy} onClick={() => void act(async () => { await request(`/api/integrations/keys/${key.id}/revoke`, {}); })}>Revoke</button>}
        </li>) : <li className="cp-muted">No intake keys yet.</li>}</ul>
      </section>

      <section className="cp-section" aria-labelledby="cp-int-hook">
        <h3 id="cp-int-hook">Webhook</h3>
        <p className="cp-muted">Events are signed and sent to one https address, with retries. Opening an approval link in one never approves anything.</p>
        <form className="cp-inline" onSubmit={event => {
          event.preventDefault();
          void act(async () => {
            await request("/api/integrations/settings", { webhook_url: url.trim() || null, auto_investigate: auto, auto_daily_cap: capNumber }, undefined, "PUT");
            setSaved(true);
          });
        }}>
          <label className="cp-field cp-grow">Webhook address<input aria-label="Webhook address" value={url} maxLength={500} placeholder="https://helpdesk.example.com/hooks/decisionops" onChange={event => setUrl(event.target.value)} /></label>
          <label className="cp-check"><input type="checkbox" checked={auto} onChange={event => setAuto(event.target.checked)} />Start investigations from incoming reports</label>
          <label className="cp-field">Daily cap<input aria-label="Daily cap for automatic investigations" inputMode="numeric" value={cap} onChange={event => setCap(event.target.value)} /></label>
          <button className="cp-btn primary" type="submit" disabled={busy || !capOk}>Save</button>
        </form>
        {auto && <p className="cp-muted">Off by default. When on, a clear missing-parcel report starts an investigation, up to the daily cap; a claim of any other kind still waits for a person.</p>}
        {saved && <p className="cp-saved" role="status">Saved.</p>}
        {settings?.webhook_secret && <p className="cp-muted">Signing secret for this address: <code>{settings.webhook_secret}</code></p>}
        <h4>Recent deliveries</h4>
        <ul className="cp-keylist" aria-label="Recent webhook deliveries">{deliveries.length ? deliveries.map(row => <li key={row.id}>
          <span><b>{row.event}</b> <small className="cp-muted">{shortDate(row.created_at)}{row.attempts ? ` · attempt ${row.attempts} of ${row.max_attempts}` : ""}{row.last_error ? ` · ${row.last_error}` : ""}</small></span>
          <span className={"cp-tag " + (row.status === "delivered" ? "green" : row.status === "failed" ? "red" : "amber")}>{row.status}</span>
        </li>) : <li className="cp-muted">Nothing has been sent yet.</li>}</ul>
      </section>

      <section className="cp-section" aria-labelledby="cp-int-config">
        <h3 id="cp-int-config">Connect an assistant</h3>
        <label className="cp-field">MCP address<input aria-label="MCP address" value={address} onChange={event => setAddress(event.target.value)} /></label>
        <ClientConfig address={address} secret={shown?.kind === "agent" ? shown.secret : ""} />
      </section>
      </div>
      <footer className="cp-panel-foot"><button type="button" className="cp-btn" disabled={busy} onClick={onClose}>Close</button></footer>
    </div>
  </dialog>, document.body);
}
