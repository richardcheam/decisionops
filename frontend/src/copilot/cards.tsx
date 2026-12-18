import { useEffect, useState } from "react";
import { MODE_SHORT, agreementSentence } from "./policy-words";
import { productName } from "../customer-account-data";
import {
  euros, shortDate, RequestError,
  type AttentionCard, type BatchCard, type CapabilitiesCard, type HelpCard, type BatchRow, type Card, type Citation, type ConflictCard, type DraftCard, type SendAllCard,
  type EvidenceCard, type InvestigationCard, type PolicyCard, type ProposalCard, type Request,
} from "./api";

type Props = {
  request: Request;
  ask: (text: string) => void;
  refresh: (caseId: string) => Promise<Card[]>;
  openPolicy: (preset?: "off" | "shadow" | "on") => void;
  openScreen: (screen: "integrations" | "policy") => void;
  role: "staff" | "approver";
};

export const itemName = (variant: string) => productName(variant.replace(/-(xs|s|m|l|xl)$/, "")) ?? variant.replaceAll("-", " ");

// A short, honest name for the model that read a photo ("eu.amazon.nova-lite-v1:0" -> "Nova Lite").
export function modelName(id?: string): string {
  if (!id) return "another model";
  const known: [string, string][] = [["pixtral", "Pixtral"], ["nova-lite", "Nova Lite"], ["nova-2-lite", "Nova 2 Lite"], ["nova-micro", "Nova Micro"], ["devstral", "Devstral"]];
  return known.find(([key]) => id.includes(key))?.[1] ?? id;
}

export function Tag({ tone, children }: { tone?: "green" | "amber" | "red" | "blue"; children: React.ReactNode }) {
  return <span className={"cp-tag" + (tone ? " " + tone : "")}>{children}</span>;
}

export function Cite({ citation }: { citation: Citation }) {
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
    <h3>Evidence {card.recorded_at_creation
      ? <Tag tone="blue">as checked before it was created</Tag>
      : !card.evidence_current && <Tag tone="amber">refresh before relying on it</Tag>}</h3>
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

export function Proposal({ card, request, refresh }: { card: ProposalCard } & Pick<Props, "request" | "refresh">) {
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
    {card.notice && !card.created && <p className="cp-hint cp-after" role="note">{card.notice}</p>}
    {card.policy_note && !card.created && <p className="cp-hint cp-after" role="note">{card.policy_note}</p>}
    {!card.can_approve && !card.created && <p className="cp-hint cp-after">An approver must approve and confirm this proposal.</p>}
    <p className="cp-hint cp-after">{card.created
      ? "Created. The conditions above are the ones checked before it was created; later records do not change them."
      : approved
        ? "Approved, not created yet. Nothing is created until you confirm."
        : "Nothing is created until you approve and then confirm. The agent cannot change this proposal after approval."}</p>
    {error && <p className="cp-error" role="alert">{error}</p>}
  </section>;
}

const UNDO_REASONS: [string, string][] = [["wrong_evidence", "The evidence is wrong"], ["policy_too_lenient", "The policy was too lenient"],
  ["customer_context", "Customer context"], ["other", "Other"]];

function countdown(due: string, now: number) {
  const left = Math.max(0, Math.round((Date.parse(due) - now) / 1000));
  return `${Math.floor(left / 60)}:${String(left % 60).padStart(2, "0")}`;
}

function Batch({ card: initial, request, ask, openPolicy, role }: { card: BatchCard } & Omit<Props, "refresh">) {
  const [card, setCard] = useState(initial);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [checkId] = useState(() => crypto.randomUUID());
  const [undoing, setUndoing] = useState<{ case_id: string; reason: string } | null>(null);
  const [now, setNow] = useState(() => Date.now());
  const approver = role === "approver";
  const reload = () => card.batch_id
    ? request<BatchCard>(`/api/copilot/batches/${card.batch_id}`).then(next => setCard({ ...next, candidates: card.candidates }))
    : Promise.resolve();
  useEffect(() => {
    if (!card.batch_id || card.finished) return;
    const timer = window.setTimeout(() => void reload().catch(() => {}), 1500);
    return () => window.clearTimeout(timer);
  }, [card]);
  const counting = card.batch_id && card.approved?.some(row => row.undo_due_at);
  useEffect(() => {
    if (!counting) return;
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [counting]);

  // Each case is its own request: approval binds to that exact proposal.
  async function each(label: string, rows: BatchRow[], path: (row: BatchRow) => string, body: (row: BatchRow) => unknown) {
    setBusy(label); setError("");
    const failed: string[] = [];
    for (const row of rows) {
      try { await request(path(row), body(row)); }
      catch (failure) { failed.push(`${row.order}: ${(failure as Error).message}`); }
    }
    await reload().catch(() => {});
    if (failed.length) setError(failed.join(" "));
    setBusy("");
  }
  const approveAll = (rows: BatchRow[]) => each("approve", rows, row => `/api/cases/${row.case_id}/review`,
    row => ({ generation: row.generation, proposal_id: row.proposal_id, content_hash: row.content_hash, decision: "approve" }));
  const confirmAll = (rows: BatchRow[]) => each("confirm", rows, row => `/api/cases/${row.case_id}/execute`, row => ({ operation_id: row.operation_id }));
  const checkAll = (rows: BatchRow[]) => each("check", rows, row => `/api/copilot/cases/${row.case_id}/check-missing`,
    row => ({ request_id: `${checkId}-${row.case_id}` }));

  const mode = card.policy.mode;
  if (!card.batch_id) {
    return <section className="cp-card" aria-label="Batch">
      <h3>{card.candidates.length} lost parcels <PolicyTag mode={mode} /></h3>
      <ul className="cp-list">{card.candidates.map(row => <li key={row.case_id}>{row.order} · {row.status.replace("_", " ")}</li>)}</ul>
      <div className="cp-actions">
        <button className="cp-btn primary" disabled={!!busy} onClick={() => {
          setBusy("start"); setError("");
          request<{ batch_id: string }>("/api/cases/investigate-batch", { case_ids: card.candidates.map(row => row.case_id) })
            .then(started => request<BatchCard>(`/api/copilot/batches/${started.batch_id}`)).then(next => setCard({ ...next, candidates: card.candidates }))
            .catch((failure: Error) => setError(failure.message)).finally(() => setBusy(""));
        }}>Check these {card.candidates.length} cases</button>
        <span className="cp-hint">Checks only read records.</span>
      </div>
      {error && <p className="cp-error" role="alert">{error}</p>}
    </section>;
  }

  const total = card.ready.length + card.approved.length + card.created.length + card.incomplete.length + card.needs_you.length + card.in_progress.length;
  const policyWill = mode === "on" ? card.ready.filter(row => row.forecast) : [];
  const forYou = mode === "on" ? card.ready.filter(row => !row.forecast) : card.ready;
  const mine = card.approved.filter(row => row.by === "you" && !row.creating);
  const creating = card.approved.filter(row => row.creating);
  const byPolicy = card.approved.filter(row => row.by === "policy" && !row.creating);
  const done = card.finished && !forYou.length && !mine.length && !card.incomplete.length;
  const action = (row: BatchRow) => row.action === "refund" ? "refund" : "replacement";
  const agreement = card.agreement.text ?? agreementSentence(card.agreement);

  return <section className="cp-card cp-batch-card" aria-label="Batch">
    <h3>{total} lost parcels <PolicyTag mode={mode} /></h3>
    {card.in_progress.length > 0 && <p className="cp-hint" role="status">Checking {card.in_progress.length} {card.in_progress.length === 1 ? "case" : "cases"}…</p>}

    {forYou.length > 0 && (mode === "shadow" ? <>
      <div className="cp-batch">
        <div className="cp-col"><h4>Policy would resolve ({forYou.filter(r => r.forecast).length})</h4>
          <Rows rows={forYou.filter(r => r.forecast)} text={row => `${row.order} · ${action(row)}`} empty="None." /></div>
        <div className="cp-col"><h4>Policy would leave to you ({forYou.filter(r => !r.forecast).length})</h4>
          <Rows rows={forYou.filter(r => !r.forecast)} text={row => `${row.order} · ${row.note}`} empty="None." /></div>
      </div>
      <p className="cp-hint cp-after">{agreement} In the test run the policy takes no action. Every proposal still needs you.</p>
    </> : <div className="cp-group-block">
      <h4>{mode === "on" ? `Left with you (${forYou.length})` : `${forYou.length} ${forYou.length === 1 ? "proposal is" : "proposals are"} ready`}</h4>
      <Rows rows={forYou} text={row => `${row.order} · ${action(row)}${mode === "on" ? " · " + row.note : ""}`} />
    </div>)}
    {forYou.length > 0 && <div className="cp-actions" data-layout-group="batch-ready">
      <button className="cp-btn primary" disabled={!!busy || !approver} onClick={() => void approveAll(forYou)}>
        {busy === "approve" ? "Approving…" : forYou.length === 1 ? `Approve ${forYou[0].order}` : `Approve all ${forYou.length}`}</button>
      <button className="cp-btn" disabled={!!busy} onClick={() => ask(`Investigate ${forYou[0].order}`)}>Review one by one</button>
      {approver && mode === "off" && <button className="cp-btn" onClick={() => openPolicy("shadow")}>Start a test run of the approval policy</button>}
      {approver && mode === "shadow" && <button className="cp-btn" onClick={() => openPolicy("on")}>Switch to Automatic for these…</button>}
    </div>}
    {forYou.length > 0 && <p className="cp-hint">{approver ? "Approving binds to each exact proposal. Nothing is created until you confirm." : "Only an approver can approve. You can review each case."}</p>}

    {policyWill.length > 0 && <div className="cp-group-block">
      <h4>The policy is approving ({policyWill.length})</h4>
      <Rows rows={policyWill} text={row => `${row.order} · ${action(row)} · within its limits`} />
    </div>}

    {byPolicy.length > 0 && <div className="cp-group-block">
      <h4>Approved by the policy ({byPolicy.length})</h4>
      <ul className="cp-rows">{byPolicy.map(row => <li key={row.case_id}>
        <span>{row.order} · {action(row)}{row.undo_due_at ? ` · created in ${countdown(row.undo_due_at, now)} unless undone` : ""}</span>
        {row.undo_due_at && (undoing?.case_id === row.case_id
          ? <span className="cp-undo" data-layout-group={"undo-" + row.case_id}>
            <select aria-label={"Why undo " + row.order} value={undoing.reason} onChange={event => setUndoing({ ...undoing, reason: event.target.value })}>
              {UNDO_REASONS.map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select>
            <button className="cp-btn small" disabled={!!busy} onClick={() => void each("undo", [row], r => `/api/cases/${r.case_id}/policy-undo`, () => ({ override_code: undoing.reason }))
              .then(() => setUndoing(null))}>Undo</button>
          </span>
          : <button className="cp-btn small" onClick={() => setUndoing({ case_id: row.case_id, reason: UNDO_REASONS[0][0] })}>Undo…</button>)}
      </li>)}</ul>
    </div>}

    {mine.length > 0 && <div className="cp-group-block">
      <h4>Approved, waiting for your confirmation ({mine.length})</h4>
      <Rows rows={mine} text={row => `${row.order} · ${action(row)}`} />
      <div className="cp-actions" data-layout-group="batch-confirm">
        <button className="cp-btn primary" disabled={!!busy || !approver} onClick={() => void confirmAll(mine)}>
          {busy === "confirm" ? "Confirming…" : mine.length === 1 ? `Confirm and create ${mine[0].order}` : `Confirm and create all ${mine.length}`}</button>
        <span className="cp-hint">A separate step from approval.</span>
      </div>
    </div>}
    {creating.length > 0 && <p className="cp-hint" role="status">Creating {creating.length}…</p>}

    {card.incomplete.length > 0 && <div className="cp-group-block">
      <h4>Investigation incomplete: {card.incomplete.length}</h4>
      <Rows rows={card.incomplete} text={row => row.changed?.length
        ? `${row.order} · records changed since approval: ${row.changed.join(", ")}`
        : `${row.order} · not yet verified: ${(row.unverified ?? []).join(", ")}`} />
      <div className="cp-actions" data-layout-group="batch-check">
        <button className="cp-btn primary" disabled={!!busy} onClick={() => void checkAll(card.incomplete)}>
          {busy === "check" ? "Checking…" : "Check the missing conditions"}</button>
        <span className="cp-hint">Read-only checks without a model. A changed case needs a fresh approval.</span>
      </div>
    </div>}

    {card.needs_you.length > 0 && <div className="cp-group-block">
      <h4>Needs you ({card.needs_you.length})</h4>
      <Rows rows={card.needs_you} text={row => `${row.order} · ${row.note}`} />
      <div className="cp-actions"><button className="cp-btn" onClick={() => ask(`Investigate ${card.needs_you[0].order}`)}>Open {card.needs_you[0].order}</button></div>
    </div>}

    {card.created.length > 0 && <div className="cp-group-block">
      <h4>Created ({card.created.length})</h4>
      <Rows rows={card.created} text={row => `${row.order} · ${row.by === "policy" ? "by the policy" : "confirmed by you"}`} />
    </div>}

    {done && <div className="cp-actions">
      <button className="cp-btn primary" onClick={() => ask("Reply to the customers and file the carrier claim")}>Draft customer replies and carrier claims</button>
    </div>}
    {error && <p className="cp-error" role="alert">{error}</p>}
  </section>;
}

function PolicyTag({ mode }: { mode: "off" | "shadow" | "on" }) {
  return <Tag tone={mode === "on" ? "green" : mode === "shadow" ? "amber" : undefined}>policy: {MODE_SHORT[mode]}</Tag>;
}

function Rows({ rows, text, empty }: { rows: BatchRow[]; text: (row: BatchRow) => string; empty?: string }) {
  return rows.length ? <ul className="cp-rows">{rows.map(row => <li key={row.case_id}><span>{text(row)}</span></li>)}</ul>
    : <p className="cp-muted">{empty}</p>;
}

export function Conflict({ card, request }: { card: ConflictCard } & Pick<Props, "request">) {
  const [asked, setAsked] = useState<"idle" | "busy" | "done">("idle");
  const [error, setError] = useState("");
  const sources = Array.from(new Set(card.findings.map(f => f.source)));
  async function askForPhoto() {
    setAsked("busy"); setError("");
    try { await request(`/api/cases/${card.case_id}/ask-customer-photo`, {}); setAsked("done"); }
    catch (failure) { setError((failure as Error).message); setAsked("idle"); }
  }
  return <section className="cp-card cp-conflict" aria-label={"Conflict " + card.order}>
    <h3>Why {card.order} is different <Tag tone="red">records disagree</Tag></h3>
    <p className="cp-plain">{card.unresolved}</p>
    <dl className="cp-facts">{card.sources.map(row => <FactRow key={row.source + row.says} label={row.source} value={row.says} />)}</dl>
    {card.findings.length > 0 && <>
      <h4>Findings by source</h4>
      {sources.map(source => <div key={source} className="cp-source-group" aria-label={source}>
        <h5>{source}</h5>
        <ul className="cp-findings">{card.findings.filter(f => f.source === source).map((f, index) => <li key={f.field + index}>
          <span>{f.field} · <b>{String(f.value)}</b></span>
          <span className="cp-chips-inline">
            {f.label === "model-read" && f.confidence !== null && <Tag tone="blue">model-read · {Math.round(f.confidence * 100)}%</Tag>}
            {f.label === "carrier record" && <Tag tone="green">carrier record</Tag>}
            {f.label === "code-verified" && <Tag tone={f.needs_staff_review ? "red" : "green"}>code-verified</Tag>}
            {f.label === "model-read" && f.fell_back_from?.length ? <Tag tone="amber">read by {modelName(f.model_id)}, {modelName(f.fell_back_from[0])} could not</Tag> : null}
            {f.label === "unread" && <Tag tone="amber">not read yet</Tag>}
            {f.label === "retrying" && <Tag tone="amber">retrying</Tag>}
            {f.needs_staff_review && f.label !== "code-verified" && <Tag tone="red">check this</Tag>}
          </span>
          {f.quote && <q className="cp-photo-text" aria-label="Text in the photo">{f.quote}</q>}
        </li>)}</ul>
      </div>)}
    </>}
    <h4>What you need to verify</h4>
    <ul className="cp-checklist">{card.verify.map(item => <li key={item}>{item}</li>)}</ul>
    <p className="cp-hint cp-after">{card.suggestion}</p>
    <div className="cp-actions">
      <button className="cp-btn" disabled={asked !== "idle"} onClick={() => void askForPhoto()}>
        {asked === "done" ? "Photo requested" : asked === "busy" ? "Asking…" : "Ask the customer for a photo"}</button>
      <span className="cp-hint">Sends one fixed message. The customer adds the photo to their own case.</span>
    </div>
    {error && <p className="cp-error" role="alert">{error}</p>}
  </section>;
}

export function Draft({ card, request }: { card: DraftCard } & Pick<Props, "request">) {
  const [text, setText] = useState(card.text);
  const [state, setState] = useState<"draft" | "busy" | "done">(card.filed ? "done" : "draft");
  const [error, setError] = useState("");
  const [randomId] = useState(() => crypto.randomUUID());
  const claim = card.kind === "carrier_claim";
  // The draft as shown is sent under an identity made from its hash, the same one "Send all" uses, so pressing
  // both is one send. A draft the person edited is a different message and gets its own identity.
  const requestId = !claim && card.content_hash && text.trim() === card.text.trim() ? "draft-" + card.content_hash.slice(0, 48) : randomId;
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

export function SendAll({ card, request }: { card: SendAllCard } & Pick<Props, "request">) {
  const [state, setState] = useState<"idle" | "busy" | "done">("idle");
  const [results, setResults] = useState<{ case_id: string; status: "sent" | "changed" | "failed" }[]>([]);
  const [error, setError] = useState("");
  const orders = Object.fromEntries(card.items.map(item => [item.case_id, item.order]));
  async function sendAll() {
    setState("busy"); setError("");
    try {
      const reply = await request<{ results: { case_id: string; status: "sent" | "changed" | "failed" }[] }>("/api/copilot/send-drafts",
        { drafts: card.items.map(({ case_id, content_hash }) => ({ case_id, content_hash })) });
      setResults(reply.results); setState("done");
    } catch (failure) { setError((failure as Error).message); setState("idle"); }
  }
  const sent = results.filter(result => result.status === "sent").length;
  return <section className="cp-card" aria-label="Send all replies">
    <h3>Send all replies <Tag tone={state === "done" ? "green" : undefined}>{state === "done" ? `${sent} of ${card.count} sent` : "waiting for you"}</Tag></h3>
    <div className="cp-actions">
      {state === "done" ? <span className="cp-btn done" role="status">✓ {sent} of {card.count} sent</span>
        : <button className="cp-btn primary" disabled={state === "busy"} onClick={() => void sendAll()}>{state === "busy" ? "Sending…" : `Send all (${card.count})`}</button>}
      <span className="cp-hint">Sends each reply exactly as shown above. A reply that changed since is not sent; send it from its own card.</span>
    </div>
    {results.filter(result => result.status !== "sent").map(result => <p key={result.case_id} className="cp-error" role="alert">
      {orders[result.case_id]}: {result.status === "changed" ? "this reply changed, so it was not sent. Check it and send it from its own card." : "this reply could not be sent. Send it from its own card."}</p>)}
    {error && <p className="cp-error" role="alert">{error}</p>}
  </section>;
}

function Policy({ card }: { card: PolicyCard }) {
  return <section className="cp-card" aria-label="Store policy">
    <h3>Store policy</h3>
    {card.citations.map(citation => <Cite key={citation.clause_id} citation={citation} />)}
  </section>;
}

function Capabilities({ card, ask }: { card: CapabilitiesCard } & Pick<Props, "ask">) {
  return <section className="cp-card" aria-label={card.title}>
    <h3>{card.title}</h3>
    <ul className="cp-rows">{card.lines.map(line => <li key={line}><span>{line}</span></li>)}</ul>
    <div className="cp-chips cp-examples" aria-label="Examples">{card.examples.map(example =>
      <button key={example.message} className="cp-chip" onClick={() => ask(example.message)}>{example.label}</button>)}</div>
    <p className="cp-muted cp-note">{card.note}</p>
  </section>;
}

function Help({ card, openScreen }: { card: HelpCard } & Pick<Props, "openScreen">) {
  return <section className="cp-card" aria-label={card.title}>
    <h3>{card.title} <Tag tone="blue">written by us</Tag></h3>
    {card.paragraphs.map(text => <p key={text} className="cp-plain cp-help-p">{text}</p>)}
    {card.notice && <p className="cp-muted cp-note" role="note">{card.notice}</p>}
    <div className="cp-actions">{card.links.map(link => link.kind === "screen"
      ? <button key={link.label} className="cp-btn primary" onClick={() => openScreen(link.action)}>{link.label}</button>
      : <a key={link.label} className="cp-btn" href={link.href} target="_blank" rel="noreferrer">{link.label} ↗</a>)}</div>
  </section>;
}

export function CardView({ card, ...props }: { card: Card } & Props) {
  switch (card.type) {
    case "capabilities": return <Capabilities card={card} ask={props.ask} />;
    case "help": return <Help card={card} openScreen={props.openScreen} />;
    case "attention": return <Attention card={card} />;
    case "investigation": return <Investigation card={card} request={props.request} refresh={props.refresh} />;
    case "evidence": return <Evidence card={card} />;
    case "proposal": return <Proposal card={card} request={props.request} refresh={props.refresh} />;
    case "batch": return <Batch card={card} {...props} />;
    case "conflict": return <Conflict card={card} request={props.request} />;
    case "draft": return <Draft card={card} request={props.request} />;
    case "send_all": return <SendAll card={card} request={props.request} />;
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
