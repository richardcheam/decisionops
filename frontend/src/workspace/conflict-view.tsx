import { useState } from "react";
import type { ConflictCard, Request } from "../copilot/api";
import { Tag, modelName } from "../copilot/cards";
import { Icon } from "./icons";

type Finding = ConflictCard["findings"][number];

function FindingRow({ finding }: { finding: Finding }) {
  return <div className={"ws-finding" + (finding.needs_staff_review ? " flagged" : "")}>
    <dt>{finding.field}</dt>
    <dd>
      <span>{String(finding.value)}</span>
      <span className="ws-tags">
        {finding.label === "model-read" && finding.confidence !== null && <Tag tone="blue">model-read · {Math.round(finding.confidence * 100)}%</Tag>}
        {finding.label === "carrier record" && <Tag tone="green">carrier record</Tag>}
        {finding.label === "code-verified" && <Tag tone={finding.needs_staff_review ? "red" : "green"}>code-verified</Tag>}
        {finding.label === "model-read" && finding.fell_back_from?.length ? <Tag tone="amber">read by {modelName(finding.model_id)}, {modelName(finding.fell_back_from[0])} could not</Tag> : null}
        {finding.label === "unread" && <Tag tone="amber">not read yet</Tag>}
        {finding.label === "retrying" && <Tag tone="amber">retrying</Tag>}
        {finding.needs_staff_review && finding.label !== "code-verified" && <Tag tone="red">check this</Tag>}
      </span>
      {finding.quote && <q className="cp-photo-text" aria-label="Text in the photo">{finding.quote}</q>}
    </dd>
  </div>;
}

function Side({ title, icon, sources, card }: { title: string; icon: string; sources: string[]; card: ConflictCard }) {
  const empty = !sources.length;
  return <section className="ws-tile ws-side" aria-label={title}>
    <h3><Icon name={icon} />{title}</h3>
    {sources.map(source => <div key={source} className="ws-source" role="group" aria-label={source}>
      <h4>{source}</h4>
      <dl>
        {card.sources.filter(row => row.source === source).map(row => <div key={row.says} className="ws-finding"><dt>Record</dt><dd><span>{row.says}</span></dd></div>)}
        {card.findings.filter(f => f.source === source).map((f, index) => <FindingRow key={f.field + index} finding={f} />)}
      </dl>
    </div>)}
    {empty && <p className="ws-sub">Nothing recorded from this side yet.</p>}
  </section>;
}

// A decision the person makes. Each button asks for its own confirmation before anything is sent.
function Outcome({ title, detail, confirmLabel, run, field }: { title: string; detail: string; confirmLabel: string; run: (reason: string) => Promise<void>; field?: string }) {
  const [state, setState] = useState<"idle" | "confirm" | "busy" | "done">("idle");
  const [reason, setReason] = useState("");
  const [error, setError] = useState("");
  async function confirm() {
    setState("busy"); setError("");
    try { await run(reason); setState("done"); } catch (failure) { setError((failure as Error).message); setState("confirm"); }
  }
  return <div className="ws-outcome">
    <div><b>{title}</b><small>{detail}</small></div>
    {state === "idle" && <button className="cp-btn" onClick={() => setState("confirm")}>{title}</button>}
    {state === "done" && <span className="ws-done"><Icon name="check" size={15} />Done</span>}
    {(state === "confirm" || state === "busy") && <div className="ws-confirm" role="group" aria-label={"Confirm: " + title}>
      {field && <label>{field}<textarea rows={2} maxLength={500} value={reason} onChange={event => setReason(event.target.value)} /></label>}
      <div className="ws-confirm-buttons">
        <button className="cp-btn primary" disabled={state === "busy" || (!!field && !reason.trim())} onClick={() => void confirm()}>{state === "busy" ? "Working…" : confirmLabel}</button>
        <button className="cp-btn" disabled={state === "busy"} onClick={() => setState("idle")}>Cancel</button>
      </div>
    </div>}
    {error && <p className="cp-error" role="alert">{error}</p>}
  </div>;
}

export function ConflictView({ card, request, refreshCase }: { card: ConflictCard; request: Request; refreshCase: () => void }) {
  const allSources = Array.from(new Set([...card.sources.map(row => row.source), ...card.findings.map(f => f.source)]));
  // The customer's side is what the customer sent; every other source (scans, notes, proof of delivery, carrier photos) is the carrier's.
  const customerSide = allSources.filter(source => /^customer/i.test(source));
  const carrierSide = allSources.filter(source => !/^customer/i.test(source));
  const [ticked, setTicked] = useState<Record<string, boolean>>({});
  const mismatch = card.findings.some(f => f.label === "code-verified" && f.needs_staff_review && /address/i.test(f.field));
  return <div role="region" aria-label={"Conflict " + card.order}>
    <section className="ws-card ws-why" aria-label={"Why " + card.order + " is different"}>
      <h3><Icon name="alert" />Why {card.order} is different {mismatch && <span className="ws-mismatch"><Icon name="x" size={13} />Addresses differ</span>}</h3>
      <p>{card.unresolved}</p>
    </section>
    <div className="ws-sides">
      <Side title="Carrier says" icon="carrier" sources={carrierSide} card={card} />
      <Side title="Customer says" icon="photo" sources={customerSide} card={card} />
    </div>
    <div className="ws-main ws-decide">
      <section className="ws-card" aria-label="What to verify">
        <h3><Icon name="eye" />What to verify</h3>
        <ul className="ws-verify">{card.verify.map(item => <li key={item}><label><input type="checkbox" checked={!!ticked[item]} onChange={event => setTicked({ ...ticked, [item]: event.target.checked })} />{item}</label></li>)}</ul>
        <p className="ws-sub">{card.suggestion}</p>
      </section>
      <section className="ws-card" aria-label="Your decision">
        <h3><Icon name="user" />Your decision</h3>
        <p className="ws-sub">Nothing happens until you confirm. The Copilot cannot do any of these.</p>
        <Outcome title="Ask the customer for a photo" detail="Sends one fixed message. The customer adds the photo to their own case."
          confirmLabel="Send the request" run={async () => { await request(`/api/cases/${card.case_id}/ask-customer-photo`, {}); refreshCase(); }} />
        <Outcome title="Escalate this case" detail="Moves it out of this queue to a person who handles carrier disputes. Say why."
          confirmLabel="Confirm escalation" field="Reason" run={async reason => { await request(`/api/cases/${card.case_id}/escalate`, { reason }); refreshCase(); }} />
      </section>
    </div>
  </div>;
}
