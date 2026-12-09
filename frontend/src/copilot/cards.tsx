import { useEffect, useState } from "react";
import { productName } from "../customer-account-data";
import {
  euros, shortDate, RequestError,
  type AttentionCard, type BatchCard, type Card, type Citation, type ConflictCard, type DraftCard,
  type EvidenceCard, type InvestigationCard, type PolicyCard, type ProposalCard, type Request,
} from "./api";

type Props = {
  request: Request;
  ask: (text: string) => void;
  refresh: (caseId: string) => Promise<Card[]>;
  openPolicy: () => void;
  role: "staff" | "approver";
};

const itemName = (variant: string) => productName(variant.replace(/-(xs|s|m|l|xl)$/, "")) ?? variant.replaceAll("-", " ");

function Tag({ tone, children }: { tone?: "green" | "amber" | "red" | "blue"; children: React.ReactNode }) {
  return <span className={"cp-tag" + (tone ? " " + tone : "")}>{children}</span>;
}

function Cite({ citation }: { citation: Citation }) {
  const quote = citation.text.length > 240 ? citation.text.slice(0, 237).trimEnd() + "…" : citation.text;
  return <div className="cp-cite" data-testid="policy-citation">
    <span aria-hidden="true">§</span>
    <div><b>{citation.document_title ? citation.document_title + " " : ""}§{citation.section} · {citation.title}</b>
      <span className="cp-muted"> · policy v{citation.version}, in force since {citation.effective_from}</span>
      <br /><span className="cp-muted">“{quote}”</span></div>
  </div>;
}

function Attention({ card }: { card: AttentionCard }) {
  return <section className="cp-card" aria-label="Open exceptions">
    <h3>Open exceptions <Tag>from carrier data and customer reports</Tag></h3>
    <div className="cp-groups">
      {card.groups.map(group => <div className="cp-group" key={group.label}><b>{group.count}</b><span>{group.label}</span></div>)}
    </div>
    {card.oldest && <p className="cp-muted cp-after">Oldest: {card.oldest.order} ({card.oldest.city}), opened {shortDate(card.oldest.opened_at)}.</p>}
  </section>;
}

function Investigation({ card, request, refresh }: { card: InvestigationCard } & Pick<Props, "request" | "refresh">) {
  const [busy, setBusy] = useState(false);
  const [checkId] = useState(() => crypto.randomUUID());
  const [error, setError] = useState("");
  const tag = card.state === "finished"
    ? <Tag tone={card.met === card.conditions ? "green" : "amber"}>{card.met} / {card.conditions} conditions met</Tag>
    : card.state === "running" ? <Tag tone="blue">running</Tag> : <Tag>not started</Tag>;
  return <section className="cp-card" aria-label={"Investigation " + card.order}>
    <h3>Investigation · {card.order} {tag}</h3>
    {card.steps.length > 0 && <ul className="cp-steps">{card.steps.map(step =>
      <li key={step.text}><span className={step.state === "done" ? "cp-ok" : "cp-wait"} aria-hidden="true">{step.state === "done" ? "✓" : "…"}</span>
        {step.text}{step.parallel && <span className="cp-par">in parallel</span>}</li>)}</ul>}
    {card.state === "not_started" && <div className="cp-actions">
      <button className="cp-btn primary" disabled={busy} onClick={() => {
        setBusy(true); setError("");
        request(`/api/cases/${card.case_id}/investigate`, {}).then(() => refresh(card.case_id))
          .catch((failure: Error) => setError(failure.message)).finally(() => setBusy(false));
      }}>Start investigation</button>
      <span className="cp-hint">The agent only reads records. Nothing changes.</span>
    </div>}
    {card.state === "finished" && (card.unverified ?? []).length > 0 && <>
      <p className="cp-plain cp-unverified">Still unverified: {card.unverified!.join(", ")}. No proposal is made until every condition is checked.</p>
      {card.can_check_missing && <div className="cp-actions">
        <button className="cp-btn primary" disabled={busy} onClick={() => {
          setBusy(true); setError("");
          request(`/api/copilot/cases/${card.case_id}/check-missing`, { request_id: checkId })
            .then(() => refresh(card.case_id))
            .catch((failure: Error) => setError(failure.message)).finally(() => setBusy(false));
        }}>Check the missing conditions</button>
        <span className="cp-hint">Runs the read-only checks again without a model. Nothing changes.</span>
      </div>}
    </>}
    {error && <p className="cp-error" role="alert">{error}</p>}
  </section>;
}

function Evidence({ card }: { card: EvidenceCard }) {
  const carrier = card.carrier && !Array.isArray(card.carrier) ? card.carrier : null;
  return <section className="cp-card" aria-label={"Evidence " + card.order}>
    <h3>Evidence {!card.evidence_current && <Tag tone="amber">refresh before relying on it</Tag>}</h3>
    <dl className="cp-facts">
      {card.customer && <><dt>Customer</dt><dd>{card.customer}{card.city && " · " + card.city}</dd></>}
      {card.items.map(item => <FactRow key={item.variant} label="Item"
        value={`${itemName(item.variant)}${item.quantity > 1 ? " × " + item.quantity : ""} · ${euros(item.unit_price_minor, card.currency)}`} />)}
      {carrier && <><dt>Carrier</dt><dd>Marked {carrier.status} on {shortDate(carrier.at)} (verified carrier event)</dd></>}
      {card.carrier_checked === false && <FactRow label="Carrier" value="Not checked yet" />}
      {card.items.map(item => item.available !== null
        ? <FactRow key={"stock-" + item.variant} label="Stock" value={item.available > 0 ? `${item.available} available` : "Out of stock"} />
        : card.stock_checked === false && <FactRow key={"stock-" + item.variant} label="Stock" value="Not checked yet" />)}
    </dl>
    {card.facts.length > 0 && <ul className="cp-conditions" aria-label="Conditions">
      {card.facts.map(fact => <li key={fact.name} className={fact.value === true ? "ok" : fact.value === false ? "no" : "unknown"}>
        <span aria-hidden="true">{fact.value === true ? "✓" : fact.value === false ? "✕" : "?"}</span>{fact.name}</li>)}
    </ul>}
    {card.citation && <Cite citation={card.citation} />}
  </section>;
}

function FactRow({ label, value }: { label: string; value: string }) {
  return <><dt>{label}</dt><dd>{value}</dd></>;
}

function Proposal({ card, request, refresh }: { card: ProposalCard } & Pick<Props, "request" | "refresh">) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const items = Object.entries(card.items).map(([variant, qty]) => `${itemName(variant)}${qty > 1 ? " × " + qty : ""}`).join(", ");
  const what = card.action === "refund" ? `Refund ${items}` : `Send a replacement ${items}`;
  const approved = card.status === "approved" || card.status === "executed" || card.approved_by;
  async function act(path: string, body: unknown, until?: (next: ProposalCard) => boolean) {
    setBusy(true); setError("");
    try { await request(path, body); }
    catch (failure) { setError((failure as Error).message); if (failure instanceof RequestError && failure.status !== 409) { setBusy(false); return; } }
    // Creation runs in the execution worker. Follow the exact case until it is recorded.
    for (let attempt = 0; attempt < 25; attempt++) {
      const cards = await refresh(card.case_id).catch(() => [] as Card[]);
      const next = cards.find(item => item.type === "proposal") as ProposalCard | undefined;
      if (!until || (next && until(next))) break;
      await new Promise(resolve => window.setTimeout(resolve, 1200));
    }
    setBusy(false);
  }
  return <section className="cp-card cp-proposal" aria-label={"Proposal " + card.order}>
    <h3>Proposal · {card.order} {card.created ? <Tag tone="green">created</Tag> : approved ? <Tag tone="amber">waiting for confirmation</Tag> : <Tag tone="blue">waiting for you</Tag>}</h3>
    <div className="cp-what">{what}</div>
    <div className="cp-hint">Proposal reference {card.content_hash.slice(0, 12)} · generation {card.generation}</div>
    <div className="cp-actions">
      {card.created ? <span className="cp-btn done" role="status">✓ Replacement created</span> : <>
        {approved
          ? <span className="cp-btn done" role="status">✓ Approved by {card.approved_by ?? "you"}{card.approved_at ? " · " + shortDate(card.approved_at) : ""}</span>
          : <button className="cp-btn primary" disabled={busy || !card.can_approve} onClick={() => void act(`/api/cases/${card.case_id}/review`,
            { generation: card.generation, proposal_id: card.proposal_id, content_hash: card.content_hash, decision: "approve" })}>Approve this exact proposal</button>}
        <button className={"cp-btn" + (approved ? " primary" : "")} disabled={busy || !approved || !card.operation_id || !card.can_approve || !!card.undo_due_at}
          onClick={() => void act(`/api/cases/${card.case_id}/execute`, { operation_id: card.operation_id }, next => next.created)}>
          Confirm and create {card.action === "refund" ? "refund" : "replacement"}</button>
      </>}
    </div>
    {card.undo_due_at && <p className="cp-hint cp-after">The approval policy confirms at {shortDate(card.undo_due_at)} unless someone undoes it.</p>}
    {!card.can_approve && !card.created && <p className="cp-hint cp-after">An approver must approve and confirm this proposal.</p>}
    <p className="cp-hint cp-after">Nothing is created until you confirm. The agent cannot change this proposal after approval.</p>
    {error && <p className="cp-error" role="alert">{error}</p>}
  </section>;
}

function Batch({ card: initial, request, ask, openPolicy, role }: { card: BatchCard } & Omit<Props, "refresh">) {
  const [card, setCard] = useState(initial);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => {
    if (!card.batch_id || card.finished) return;
    const timer = window.setTimeout(() => {
      request<BatchCard>(`/api/copilot/batches/${card.batch_id}`).then(setCard).catch(() => {});
    }, 1500);
    return () => window.clearTimeout(timer);
  }, [card]);
  const mode = card.policy.mode;
  const resolveTitle = mode === "on" ? "Policy resolved" : mode === "shadow" ? "Policy would resolve" : "Policy is Off";
  const count = card.batch_id ? card.resolve.length + card.needs_you.length + card.in_progress.length : card.candidates.length;
  return <section className="cp-card" aria-label="Batch">
    <h3>{count} lost parcels <Tag tone={mode === "on" ? "green" : mode === "shadow" ? "amber" : undefined}>policy {mode === "on" ? "On" : mode === "shadow" ? "in Shadow" : "Off"}</Tag></h3>
    {!card.batch_id ? <>
      <ul className="cp-list">{card.candidates.map(row => <li key={row.case_id}>{row.order} · {row.status.replace("_", " ")}</li>)}</ul>
      <div className="cp-actions">
        <button className="cp-btn primary" disabled={busy} onClick={() => {
          setBusy(true); setError("");
          request<{ batch_id: string }>("/api/cases/investigate-batch", { case_ids: card.candidates.map(row => row.case_id) })
            .then(started => request<BatchCard>(`/api/copilot/batches/${started.batch_id}`)).then(next => setCard({ ...next, candidates: card.candidates }))
            .catch((failure: Error) => setError(failure.message)).finally(() => setBusy(false));
        }}>Check these {card.candidates.length} cases</button>
        <span className="cp-hint">Checks only read records.</span>
      </div>
    </> : <>
      <div className="cp-batch">
        <div className="cp-col"><h4>{resolveTitle} ({card.resolve.length})</h4>
          {card.resolve.length ? <ul>{card.resolve.map(row => <li key={row.case_id}>{row.order} · {row.action ?? row.note}</li>)}</ul>
            : <p className="cp-muted">{mode === "off" ? "Every proposal needs a person." : "None yet."}</p>}</div>
        <div className="cp-col"><h4>Needs you ({card.needs_you.length})</h4>
          {card.needs_you.length ? <ul>{card.needs_you.map(row => <li key={row.case_id}>{row.order} · {row.note}</li>)}</ul> : <p className="cp-muted">None.</p>}</div>
      </div>
      {card.in_progress.length > 0 && <p className="cp-hint cp-after" role="status">Checking {card.in_progress.length} more…</p>}
      {card.agreement.reviewed > 0 && <p className="cp-hint cp-after">So far the policy agreed with staff on {card.agreement.agreed} of {card.agreement.reviewed} reviewed cases.</p>}
      <div className="cp-actions">
        <button className="cp-btn" disabled={!card.needs_you.length && !card.resolve.length}
          onClick={() => ask(`Investigate ${(card.needs_you[0] ?? card.resolve[0]).order}`)}>Review one by one</button>
        {mode !== "on" && role === "approver" && <button className="cp-btn primary" onClick={openPolicy}>Turn policy On…</button>}
      </div>
    </>}
    {error && <p className="cp-error" role="alert">{error}</p>}
  </section>;
}

function Conflict({ card }: { card: ConflictCard }) {
  return <section className="cp-card cp-conflict" aria-label={"Conflict " + card.order}>
    <h3>Why {card.order} is different <Tag tone="red">records disagree</Tag></h3>
    <p className="cp-plain">{card.unresolved}</p>
    <dl className="cp-facts">{card.sources.map(row => <FactRow key={row.source + row.says} label={row.source} value={row.says} />)}</dl>
    {card.findings.length > 0 && <>
      <h4>Model-read findings</h4>
      <ul className="cp-findings">{card.findings.map(f => <li key={f.source + f.field}>
        <span>{f.source}: {f.field} · <b>{String(f.value)}</b></span>
        <span className="cp-chips-inline">
          <Tag tone="blue">model-read · {Math.round(f.confidence * 100)}%</Tag>
          {f.needs_staff_review && <Tag tone="red">check this</Tag>}
        </span>
      </li>)}</ul>
    </>}
    <h4>What you need to verify</h4>
    <ul className="cp-checklist">{card.verify.map(item => <li key={item}>{item}</li>)}</ul>
    <p className="cp-hint cp-after">{card.suggestion}</p>
  </section>;
}

function Draft({ card, request }: { card: DraftCard } & Pick<Props, "request">) {
  const [text, setText] = useState(card.text);
  const [state, setState] = useState<"draft" | "busy" | "done">(card.filed ? "done" : "draft");
  const [error, setError] = useState("");
  const [requestId] = useState(() => crypto.randomUUID());
  const claim = card.kind === "carrier_claim";
  async function submit() {
    setState("busy"); setError("");
    try {
      if (claim) await request(`/api/cases/${card.case_id}/carrier-claim`, { content_hash: card.content_hash });
      else await request(`/api/cases/${card.case_id}/customer-replies`, { message: text.trim(), request_id: requestId, conflict_question: !!card.conflict_question });
      setState("done");
    } catch (failure) { setError((failure as Error).message); setState("draft"); }
  }
  return <section className="cp-card" aria-label={(claim ? "Carrier claim " : "Reply ") + card.order}>
    <h3>{claim ? "Carrier claim" : "Reply to " + (card.customer ?? "the customer")} · {card.order}
      <Tag tone={state === "done" ? "green" : undefined}>{state === "done" ? (claim ? "filed" : "sent") : "draft"}</Tag></h3>
    {claim ? <p className="cp-plain">{card.text}{card.amount_minor !== undefined && ` Claim amount ${euros(card.amount_minor, card.currency)}.`}</p>
      : <textarea className="cp-draft" aria-label={"Reply to " + (card.customer ?? "the customer")} value={text} maxLength={1000}
        disabled={state !== "draft"} onChange={event => setText(event.target.value)} />}
    <div className="cp-actions">
      {state === "done" ? <span className="cp-btn done" role="status">✓ {claim ? "Filed with the fictional carrier" : "Sent"}</span>
        : <button className="cp-btn primary" disabled={state === "busy" || (!claim && (!card.can_send || !text.trim()))} onClick={() => void submit()}>
          {claim ? "File claim" : "Send reply"}</button>}
      <span className="cp-hint">{claim ? "Nothing is filed until you press File." : card.can_send ? "Nothing is sent until you press Send." : "No customer conversation is attached to this case."}</span>
    </div>
    {error && <p className="cp-error" role="alert">{error}</p>}
  </section>;
}

function Policy({ card }: { card: PolicyCard }) {
  return <section className="cp-card" aria-label="Store policy">
    <h3>Store policy</h3>
    {card.citations.map(citation => <Cite key={citation.clause_id} citation={citation} />)}
  </section>;
}

export function CardView({ card, ...props }: { card: Card } & Props) {
  switch (card.type) {
    case "attention": return <Attention card={card} />;
    case "investigation": return <Investigation card={card} request={props.request} refresh={props.refresh} />;
    case "evidence": return <Evidence card={card} />;
    case "proposal": return <Proposal card={card} request={props.request} refresh={props.refresh} />;
    case "batch": return <Batch card={card} {...props} />;
    case "conflict": return <Conflict card={card} />;
    case "draft": return <Draft card={card} request={props.request} />;
    case "policy": return <Policy card={card} />;
  }
}

export function ErrorCard({ message, retry }: { message: string; retry?: () => void }) {
  return <section className="cp-card cp-error-card" role="alert">
    <h3>Something went wrong <Tag tone="red">nothing changed</Tag></h3>
    <p className="cp-plain">{message}</p>
    {retry && <div className="cp-actions"><button className="cp-btn" onClick={retry}>Retry</button></div>}
  </section>;
}
