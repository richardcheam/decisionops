import {OverrideReason, type OverrideCode} from "./override-reason";
import { Dialog } from "./dialog";
import { PolicyCitationLink } from "./policy-citation";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { CaseStatusTag, caseStatusLabels, formatCaseItems, formatCaseTime, resolutionLabels, resolutionSummary, type Resolution, type ResolutionAction, type Case } from "./case-data";
import { ParcelTracker } from "../parcel-tracker";

const requirements: Record<string, string> = {
  paid: "Payment confirmed",
  shipped: "Full order shipped",
  loss_confirmed: "Carrier confirms loss",
  quantities_valid: "Items and quantities match",
  no_previous_compensation: "Not already refunded or replaced",
  no_repeat_claimer: "Customer is not a repeat claimer",
  stock_available: "Replacement stock available",
  policy_permits: "Store policy permits replacement",
};
const events: Record<string, string> = {
  opened: "Case opened",
  customer_report_received: "Customer reported a missing parcel",
  customer_intake_needs_reading: "Read the customer’s report before deciding",
  adaptive_started: "Shipment investigation started",
  staff_investigation_requested: "Shipment report received",
  adaptive_proposed: "Evidence checked — proposal prepared",
  adaptive_finished: "Shipment investigation finished",
  carrier_conflict_reviewed: "Carrier conflict reviewed",
  carrier_note_read: "Carrier note read by model",
  investigated: "Order checked",
  reviewed: "Review decision saved",
  approval_invalidated: "Information changed — approval needed again",
  proposal_stale: "Information changed — check again",
  executed: "Replacement created and items set aside",
  escalated: "Marked for manager review",
  staff_replied_to_customer: "Staff replied to the customer",
};
const missingInformation: Record<string, string> = {
  paid: "We need confirmation that this order was paid.",
  shipped: "We need confirmation that all these items were shipped.",
  loss_confirmed: "We need an up-to-date confirmation from the carrier that the parcel is lost.",
  quantities_valid: "We need to confirm these items and quantities match the order.",
  no_previous_compensation: "We need the full refund and replacement history before continuing.",
  no_repeat_claimer: "We cannot tell which earlier refunds and replacements belong to this customer (no account, and no usable email or address). A person decides.",
  stock_available: "We need current stock information before promising a replacement.",
  policy_permits: "We need to confirm which store rule applies to this order.",
};
const failedChecks: Record<string, string> = {
  paid: "Payment is not confirmed for this order.",
  shipped: "These items have not all been shipped.",
  loss_confirmed: "The carrier reports a status other than lost. Ask your manager to review the delivery issue.",
  quantities_valid: "These items or quantities do not match the original order.",
  no_previous_compensation: "These items have already been refunded or replaced.",
  no_repeat_claimer: "This customer has had several refunds or replacements recently. A person decides.",
  stock_available: "There are not enough items available for this replacement.",
  policy_permits: "The store's rule does not allow replacement for this order.",
};
function nextStep(value: Case) {
  if (value.operation && value.operation.status !== "verified")
    return "We could not confirm the replacement. Ask your manager to check this case before trying again.";
  if (value.assessment?.scope_reasons?.length)
    return "This order needs a manager's review. It may include split shipments, only some items, or a previous partial refund or replacement.";
  const guidance: Record<string, string> = {
    open: value.delivery ? "Investigate the parcel to see if it can be replaced." : "Check the order to see if it can be replaced.",
    awaiting_review: "The checks passed. Review the replacement and approve or decline it.",
    needs_review: "Some information is missing or has changed. Check again or ask your manager for help before promising a replacement.",
    blocked: "A replacement is not available for this request. See the reasons below or ask your manager for help.",
    approved: "Approved. Choose Create replacement to set these items aside. They will not be shipped yet.",
    rejected: "The replacement was declined. You can check again or ask for help.",
    escalated: "This case is marked for help. Share it with your manager; no replacement has been created.",
    executed: "This replacement has been created. It has not been shipped yet.",
  };
  return guidance[value.status] || "Ask your manager to review this case.";
}

type Props = {
  orderDisplayNumber?: string | null;
  onReply?: (conflictQuestion?: string) => void;
  requestEscalation?: boolean;
  onCloseEscalation?: () => void;
  active: Case | null;
  customerName?: string | null;
  caseTag?: { label: string; tone: string };
  onAsk: () => void;
  hasSelection: boolean;
  busy: boolean;
  mayApprove: boolean;
  evidenceNeedsRefresh: boolean;
  report: string;
  reason: string;
  onStartInvestigation: () => void;
  onCheckOrder: (caseId: string) => void;
  onApprove: () => void;
  onDecline: () => void;
  onCreateReplacement: () => void;
  onClaim?: () => void;
  onUndoPolicyApproval?: () => void;
  onReadCarrierNote: (sourceId: string) => Promise<void>;
  publicDemo?: boolean;
  onListImages: () => Promise<{images: EvidenceImage[]}>;
  onImagePreview: (imageId: string) => Promise<{encoded: string; media_type: string}>;
  onAskPhoto: () => Promise<void>;
  onLoadResolutions: () => Promise<ResolutionRoster>;
  onSelectResolution: (generation: number, action: ResolutionAction, code?: OverrideCode, note?: string) => Promise<void>;
  onVerifyIssue: (claim: "damaged" | "wrong_item" | "missing_item", photo: string) => Promise<void>;
  onReportChange: (value: string) => void;
  onSubmitReport: (event: FormEvent) => Promise<void>;
  onReasonChange: (value: string) => void;
  onEscalate: (caseId: string, reason: string, code?: OverrideCode) => void;
};

function terminalConflict(active: Case) {
  const records = (active.delivery?.carrier_events ?? []).filter(event => event.verified)
    .sort((a, b) => Date.parse(b.event_at) - Date.parse(a.event_at));
  const lost = records.find(event => event.status === "lost");
  const delivered = records.find(event => event.status === "delivered");
  return lost && delivered ? { lost, delivered } : null;
}

const checkTools: Record<string, string> = {
  paid: "payment",
  shipped: "fulfilment",
  loss_confirmed: "carrier_loss",
  quantities_valid: "order_manifest",
  no_previous_compensation: "compensation_history",
  no_repeat_claimer: "claimant_history",
  stock_available: "inventory",
  policy_permits: "replacement_policy",
};

const checkReasons: Record<string, string> = {
  carrier_event_stale_or_future: "The carrier update is more than 24 hours old or has an invalid date.",
  loss_not_confirmed: "The carrier hasn't confirmed a loss.",
  carrier_record_missing: "The carrier hasn't provided an update for this parcel.",
  carrier_unavailable: "The carrier couldn't be reached.",
  shipment_lines_missing: "The shipment record doesn't list all the items.",
  history_incomplete: "We need the full refund and replacement history before continuing.",
  refresh_required: "These records changed. Check them again.",
};

function conditionReason(active: Case, key: string, value: boolean | null | undefined, stale: boolean) {
  if (value === true) return "Met";
  if (value === false) return "Not met · " + failedChecks[key];
  if (value === undefined) return "Not checked yet";

  const investigation = active.shipment_investigation;
  const evidence = investigation?.evidence.slice().reverse().find(row =>
    row.tool === checkTools[key] && row.applicability !== "superseded" && row.applicability !== "discarded");
  const saved = active.assessment?.read_tools.find(row => row.requirement === key)?.details.reason;
  const code = evidence?.reason ?? (typeof saved === "string" ? saved : undefined);
  if (code === "conflicting_records" && key === "loss_confirmed") {
    return "Missing information · The carrier reports conflicting updates.";
  }
  if (code && checkReasons[code]) return "Missing information · " + checkReasons[code];
  if (key === "loss_confirmed" && !evidence && investigation?.facts.shipped == null) {
    return "Not checked yet · The shipment record wasn't confirmed.";
  }
  return stale ? "Check again · The saved checks couldn’t confirm this." : "Missing information · " + missingInformation[key];
}

function Conditions({ active, stale }: { active: Case; stale: boolean }) {
  const checked = Boolean(active.assessment) && (active.shipment_investigation?.state !== "active" ||
    Object.values(active.assessment?.facts ?? {}).some(value => typeof value === "boolean"));
  const currentFacts = stale
    ? active.shipment_investigation?.evidence_current === false && !active.shipment_investigation.historical
      ? active.shipment_investigation.facts : undefined
    : active.assessment?.facts;
  const rows = Object.entries(requirements).map(([key, label]) => ({
    key, label, value: checked ? currentFacts?.[key] ?? null : undefined,
  }));
  const met = rows.filter(row => row.value === true);
  const remaining = rows.filter(row => row.value !== true);
  const renderRow = ({ key, label, value }: typeof rows[number]) =>
    <li key={key} className="staff-condition">
      <span className="staff-condition-icon" data-value={String(value)} aria-hidden="true">
        {value === true ? "✓" : value === false ? "×" : value === null ? "?" : "·"}
      </span>
      <strong>{label}</strong>
      <span>{conditionReason(active, key, value, stale)}
        {key === "policy_permits" && typeof value === "boolean" && active.policy_check &&
          <><br /><PolicyCitationLink citation={active.policy_check.citation} showInDialog={value === false} /></>}
      </span>
    </li>;
  return <section className="card staff-conditions" aria-labelledby="staff-conditions-title">
    <div className="sectionhead"><h2 id="staff-conditions-title">Conditions</h2>
      <span className="muted">{checked ? met.length + " of " + Object.keys(requirements).length + " met" : "Not checked yet"}</span>
    </div>
    <div className="meter staff-condition-meter" aria-hidden="true">
      {rows.map(row => <span key={row.key} className={row.value === true ? "met" :
        row.value === false ? "unmet" : row.value === null ? "unknown" : "unchecked"} />)}
    </div>
    {active.shipment_investigation?.historical && checked && <p className="muted">Use these order checks for the current proposal. Earlier investigation results are no longer current.</p>}
    {!checked ? <p>{Object.keys(requirements).length} conditions will be checked: payment, shipment, carrier loss, items, refund history, repeat claims, stock, store policy.</p> : <>
      {remaining.length > 0 && <><h3>Needs attention</h3><ul>{remaining.map(renderRow)}</ul></>}
      {met.length > 0 && <details><summary>{met.length} met · show</summary><ul>{met.map(renderRow)}</ul></details>}
    </>}
  </section>;
}

const carrierLabels: Record<string, string> = {
  in_transit: "In transit", lost: "Marked lost by carrier", delivered: "Delivered",
  shipped: "Shipped", dispatched: "Dispatched", unknown: "Tracking status unknown",
};

function CaseTimeline({ active, conflict, busy, onReadCarrierNote }: {
  active: Case; conflict: boolean; busy: boolean; onReadCarrierNote: Props["onReadCarrierNote"];
}) {
  const [expanded, setExpanded] = useState(false);
  const pair = terminalConflict(active);
  const conflicts = new Set(pair ? [pair.lost.id, pair.delivered.id] : []);
  const rows = [
    ...(active.policy_check ? [{
      id: "policy-check", at: active.policy_check.observed_at, source: "Coordinator",
      label: "Store policy checked", note: "", quote: "", conflict: false,
      citation: active.policy_check.citation,
    }] : []),
    ...(active.delivery?.carrier_events ?? []).map(event => ({
      id: event.id, at: event.event_at, source: "Carrier", label: carrierLabels[event.status] ?? "Tracking updated",
      note: event.verified ? "Verified record" : "Unverified record", quote: "", conflict: conflicts.has(event.id),
    })),
    ...(active.events ?? []).filter(event => events[event.kind]).map(event => ({
      id: event.id, at: event.created_at,
      source: event.kind === "customer_report_received" ? "Customer" :
        ["reviewed", "escalated", "staff_investigation_requested", "staff_replied_to_customer"].includes(event.kind) ? "Staff" : "Coordinator",
      label: events[event.kind], note: "", conflict: false,
      quote: ["customer_report_received", "staff_replied_to_customer"].includes(event.kind) && typeof event.details.message === "string" ? event.details.message : "",
    })),
  ].sort((a, b) => Date.parse(b.at) - Date.parse(a.at));

  return <section className="card staff-case-timeline" aria-labelledby="staff-timeline-title">
    <h2 id="staff-timeline-title">Timeline</h2>
    {active.delivery && <ParcelTracker parcel={{
      shipment_id: active.request.shipment_id, promised_at: active.delivery.promised_at,
      carrier_events: active.delivery.feed_available === false ? [] : active.delivery.carrier_events,
      conflict,
    }} size="compact" />}
    {rows.length === 0 && <p className="muted">No updates yet.</p>}
    <ol aria-label="Case events">{rows.slice(0, expanded ? undefined : 3).map(row => <li key={row.source + row.id}>
      <time dateTime={row.at}>{formatCaseTime(row.at)}</time>
      <div><span className="staff-timeline-source">{row.source}</span> <strong>{row.label}</strong>
        {row.conflict && <span className="staff-conflict-tag">Conflict</span>}
        {row.note && <small>{row.note}</small>}
        {"citation" in row && row.citation && <small><PolicyCitationLink citation={row.citation} /></small>}
        {row.quote && <blockquote>{row.quote}</blockquote>}
        {row.source === "Carrier" && active.delivery?.carrier_events.some(
          entry => entry.id === row.id && typeof entry.original.note === "string" && entry.original.note.trim()
        ) && <button className="quiet" type="button" disabled={busy} onClick={() => void onReadCarrierNote(row.id)}>Read carrier note</button>}
        {active.events?.find(event => event.id === row.id && event.kind === "carrier_note_read")?.details.findings instanceof Array &&
          (active.events.find(event => event.id === row.id)?.details.findings as {
            field: string; value: string | boolean; quote?: string; needs_staff_review: boolean;
          }[]).map(finding => <div key={finding.field}>
            <span>{finding.field.replaceAll("_", " ")} · {String(finding.value)}</span>
            {finding.needs_staff_review && <small>Needs staff verification</small>}
            {finding.quote && <blockquote>{finding.quote}</blockquote>}
          </div>)}
      </div>
    </li>)}</ol>
    {rows.length > 3 && <button className="quiet" type="button" aria-expanded={expanded} onClick={() => setExpanded(value => !value)}>
      {expanded ? "Show latest three" : "Show all events"}
    </button>}
  </section>;
}

export type EvidenceImage = {id: string; source: "customer_photo" | "carrier"; kind: string; read: boolean; created_at: string};
const sourceTitles: Record<string, string> = {customer_photo: "Customer photos", carrier: "Carrier photos"};
const kindTitles: Record<string, string> = {damage: "Damage", wrong_item: "Wrong item", label: "Parcel label", proof_of_delivery: "Proof of delivery", signature: "Signature"};

function VisualEvidence({active, busy, onListImages, onImagePreview, onAskPhoto}: Pick<Props, "busy" | "onListImages" | "onImagePreview" | "onAskPhoto"> & {active: Case}) {
  type Region = {left: number; top: number; right: number; bottom: number};
  const [images, setImages] = useState<EvidenceImage[]>([]);
  const [preview, setPreview] = useState<{id: string; encoded: string; media_type: string}>();
  const [failure, setFailure] = useState("");
  const [asked, setAsked] = useState(false);
  const records = (active.events ?? []).filter(event => event.kind === "visual_evidence_read");
  const reads = (active.events ?? []).length;
  useEffect(() => {
    let current = true;
    void onListImages().then(result => { if (current) setImages(result.images); }).catch(() => undefined);
    return () => { current = false; };
  }, [active.id, reads]);
  const groups = (["customer_photo", "carrier"] as const).map(source => ({source, items: images.filter(image => image.source === source)}));
  return <section className="card">
    <h2>Visual evidence</h2>
    <p className="muted">Photos come from the customer and the carrier. Staff do not upload evidence.</p>
    {groups.map(({source, items}) => <div key={source} aria-label={sourceTitles[source]}>
      <h3>{sourceTitles[source]}</h3>
      {!items.length && <p className="muted">{source === "carrier" ? "No proof of delivery from the carrier yet." : "No customer photos yet."}</p>}
      {items.map(image => {
        const record = records.find(event => event.details.image_id === image.id);
        const findings = Array.isArray(record?.details.findings) ? record!.details.findings as {
          field: string; value: string | boolean; region?: Region; needs_staff_review: boolean;
        }[] : [];
        return <article key={image.id}>
          <h4>{kindTitles[image.kind] ?? image.kind}</h4>
          {image.read ? <>
            <p>Model-read findings</p>
            <ul>{findings.map(finding => <li key={finding.field}>
              {finding.field.replaceAll("_", " ")} · {String(finding.value)}
              {finding.needs_staff_review && " · needs staff verification"}
            </li>)}</ul>
          </> : <p>Not read yet. Please look at the photo yourself.</p>}
          <button type="button" className="quiet" onClick={() => {
            setFailure("");
            void onImagePreview(image.id).then(result => setPreview({id: image.id, ...result})).catch(error => setFailure(String(error.message)));
          }}>Show photo</button>
          {preview?.id === image.id && <figure className="staff-evidence-highlight">
            <img src={"data:" + preview.media_type + ";base64," + preview.encoded} alt={(kindTitles[image.kind] ?? image.kind) + " photo"} />
            <svg viewBox="0 0 1 1" preserveAspectRatio="none" aria-label="Highlighted findings">
              {findings.filter(finding => finding.region).map(({field, region}) => <rect key={field} x={region!.left} y={region!.top}
                width={region!.right - region!.left} height={region!.bottom - region!.top}><title>{field.replaceAll("_", " ")}</title></rect>)}
            </svg>
          </figure>}
        </article>;
      })}
    </div>)}
    <button type="button" className="quiet" disabled={busy || asked} onClick={() => {
      setFailure("");
      void onAskPhoto().then(() => setAsked(true)).catch(error => setFailure(String(error.message)));
    }}>{asked ? "Photo requested" : "Ask the customer for a photo"}</button>
    {failure && <p role="alert">{failure}</p>}
  </section>;
}

function ConflictWorkup({ active, onReply }: { active: Case; onReply?: Props["onReply"] }) {
  const details = active.events?.slice().reverse().find(event => event.kind === "carrier_conflict_reviewed")?.details;
  if (!details || !Array.isArray(details.source_summary)) return null;
  const answer = active.events?.find(event => event.kind === "conflict_question_answered")?.details.answer;
  const questionSent = active.events?.some(event => event.kind === "conflict_question_sent");
  const question = typeof details.draft_question === "string" ? details.draft_question : null;
  const sourceLabels: Record<string, string> = { carrier: "Carrier", proof: "Proof of delivery", pickup: "Pickup point", customer_reply: "Customer" };
  return <section className="card">
    <h2>Carrier conflict</h2>
    <ul>{details.source_summary.map((record: { source: string; status: string }) =>
      <li key={record.source + record.status}>{sourceLabels[record.source] ?? record.source} · {record.status}</li>
    )}</ul>
    <p>{String(details.unresolved)}</p>
    <p>{String(details.suggestion)}</p>
    {typeof answer === "string" ? <blockquote>{answer}</blockquote> :
      questionSent ? <p>Waiting for the customer’s answer.</p> :
      question && <>
        <p>Suggested question · {question}</p>
        {onReply && <button className="quiet" type="button" onClick={() => onReply(question)}>Review customer question</button>}
      </>}
  </section>;
}

function CopyCaseId({ caseId }: { caseId: string }) {
  const [message, setMessage] = useState("");
  const hide = useRef<number | undefined>(undefined);
  useEffect(() => () => window.clearTimeout(hide.current), []);
  async function copy() {
    try {
      await navigator.clipboard.writeText(caseId);
      setMessage("Copied");
    } catch {
      setMessage("Could not copy");
    }
    window.clearTimeout(hide.current);
    hide.current = window.setTimeout(() => setMessage(""), 1800);
  }
  return <div className="staff-copy-control">
    <button type="button" className="staff-copy-case quiet" aria-label="Copy case ID"
      title="Copy case ID" onClick={() => void copy()}>⧉</button>
    <span className="staff-copy-toast" role="status">{message}</span>
  </div>;
}

type ResolutionRoster = {
  generation: number;
  options: Resolution[];
  excluded?: Record<string, string[]>;
  decision_path?: {
    path: "rules" | "small" | "large" | "human";
    action: ResolutionAction | null;
    agreeing_votes: number;
    total_votes: number;
    provider_cost_usd: number;
    simulated?: boolean;
  };
};

function ResolutionChoices({ active, busy, onLoadResolutions, onSelectResolution, onVerifyIssue, onListImages }: Pick<Props, "busy" | "onLoadResolutions" | "onSelectResolution" | "onVerifyIssue" | "onListImages"> & {active: Case}) {
  const [damagePhotos, setDamagePhotos] = useState<EvidenceImage[]>([]);
  const [overrideCode, setOverrideCode] = useState<OverrideCode>("");
  const [overrideNote, setOverrideNote] = useState("");
  const [roster, setRoster] = useState<ResolutionRoster>();
  const [claim, setClaim] = useState<"damaged" | "wrong_item" | "missing_item">("damaged");
  const [photo, setPhoto] = useState("");
  useEffect(() => {
    let current = true;
    void onListImages().then(result => { if (current) setDamagePhotos(result.images.filter(image => image.kind === "damage")); }).catch(() => undefined);
    return () => { current = false; };
  }, [active.id, active.generation]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  async function load() {
    setLoading(true);
    setError("");
    try {
      setRoster(await onLoadResolutions());
    } catch (failure) {
      setError((failure as Error).message);
    } finally {
      setLoading(false);
    }
  }
  const previous = active.proposal ? active.proposal.document.resolution?.action ?? "replace" : null;
  const path = roster?.generation === active.generation ? roster.decision_path : undefined;
  const pathLabel = path && {
    rules: "Rules",
    small: `Small model · ${path.agreeing_votes}/${path.total_votes} agree`,
    large: "Escalated to large model",
    human: "Needs you",
  }[path.path];
  return <section className="card">
    <h2>Resolution options</h2>
    <button className="quiet" type="button" disabled={busy || loading} onClick={() => void load()}>
      {loading ? "Checking options…" : "Check available options"}
    </button>
    {error && <p role="alert">{error}</p>}
    {path && <p className="muted" role="status">{pathLabel} · ${path.provider_cost_usd.toFixed(2)} provider charge{path.simulated && " · Simulated demo"}</p>}
    {roster?.generation === active.generation && (
      roster.options.length ? <>
        {previous && roster.options.some(option => option.action !== previous) && <>
          <OverrideReason value={overrideCode} onChange={setOverrideCode} />
          <label>Note <textarea value={overrideNote} maxLength={500}
            onChange={event => setOverrideNote(event.target.value)} /></label>
        </>}
        <ul>{roster.options.map((option, index) => {
          const changing = Boolean(previous && option.action !== previous);
          return <li key={option.action}>
            <button className="quiet" type="button"
              disabled={busy || (changing && (!overrideCode || (overrideCode === "other" && !overrideNote.trim())))}
              onClick={() => void onSelectResolution(roster.generation, option.action,
                changing ? overrideCode : undefined, changing ? overrideNote.trim() : undefined)}>
              Propose {resolutionSummary(option)}{(path ? path.action === option.action : index === 0) ? " · recommended" : ""}
            </button>
            {option.reason && <p>{option.reason}</p>}
          </li>;
        })}</ul>
      </> : <p>No resolution is supported by the current evidence.</p>
    )}
    {roster?.generation === active.generation && roster.excluded && Object.keys(roster.excluded).length > 0 && <details>
      <summary>Why other options are unavailable</summary>
      <ul>{Object.entries(roster.excluded).map(([action, reasons]) => <li key={action}>
        {action in resolutionLabels ? resolutionLabels[action as ResolutionAction] : "Case"} · {reasons.map(reason => reason.replaceAll("_", " ")).join(", ")}
      </li>)}</ul>
    </details>}
    <details>
      <summary>Verify an item problem</summary>
      <form onSubmit={event => {
        event.preventDefault();
        void onVerifyIssue(claim, photo.trim());
      }}>
        <label>Verified issue <select value={claim} onChange={event => setClaim(event.target.value as typeof claim)}>
          <option value="damaged">Damaged item</option>
          <option value="wrong_item">Wrong item</option>
          <option value="missing_item">Missing item</option>
        </select></label>
        {claim === "damaged" && (damagePhotos.length ? <label>Damage photo <select required value={photo} onChange={event => setPhoto(event.target.value)}>
          <option value="">Choose a photo</option>
          {damagePhotos.map(image => <option key={image.id} value={image.id}>{sourceTitles[image.source].replace(/s$/, "")} · {new Date(image.created_at).toLocaleString("en-GB")}</option>)}
        </select></label> : <p className="muted">No damage photo from the customer or the carrier yet. Ask the customer for one.</p>)}
        <button className="quiet" type="submit" disabled={busy || (claim === "damaged" && !photo.trim())}>Record verified issue</button>
      </form>
    </details>
  </section>;
}

export function CasePanel(props: Props) {
  const { active, caseTag, customerName, onAsk, hasSelection, busy, evidenceNeedsRefresh } = props;
  const [escalation, setEscalation] = useState(false);
  const [escalationCode, setEscalationCode] = useState<OverrideCode>("");
  const escalationOverrides = Boolean(active?.proposal && ["awaiting_review", "approved"].includes(active.status));

  function closeEscalation() {
    setEscalation(false);
    setEscalationCode("");
    props.onCloseEscalation?.();
  }
  const metadata = active ? [
    customerName || "Customer unknown",
    active.delivery && [active.delivery.dispatch_origin, active.delivery.city].filter(Boolean).join(" → "),
    active.created_at && "Opened " + formatCaseTime(active.created_at),
  ].filter(Boolean).join(" · ") : "";
  return <section className="casepanel" id="staff-case" data-testid="selected-case" data-case-id={active?.id}
    tabIndex={-1} aria-label="Selected case">
    {!hasSelection ? <div className="empty card"><h2>No case matches this view</h2>
      <p className="muted">Change the filters to see another case.</p></div> : !active ? (
      <div className="card">Loading case…</div>
    ) : <>
      <section className="card caseheader">
        <div><h2>{props.orderDisplayNumber ?? active.request.order_id}</h2>
          <p className="staff-case-items-title">{formatCaseItems(active.request.items)}</p>
          <p className="muted">{metadata}</p></div>
        <div className="staff-case-header-actions">
          <CaseStatusTag {...(caseTag ?? { label: caseStatusLabels[active.status] ?? "Needs review", tone: "neutral" })} />
          <button type="button" className="quiet staff-ask-case" onClick={onAsk}>Ask about this case</button>
          {props.onReply && <button type="button" className="quiet" onClick={() => props.onReply?.()}>Reply to {customerName?.split(/\s+/)[0] || "customer"}</button>}
          {props.onClaim && <button type="button" className="quiet" onClick={props.onClaim}>Carrier claim</button>}
          <CopyCaseId key={active.id} caseId={active.id} />
        </div>
      </section>
      <div className="staff-case-zones">
        <div className="staff-case-evidence">
          <Conditions active={active} stale={evidenceNeedsRefresh} />
          <ConflictWorkup active={active} onReply={props.onReply} />
          <VisualEvidence key={active.id} {...props} active={active} />
          <CaseTimeline key={active.id} active={active} conflict={caseTag?.label === "Carrier conflict"} busy={busy} onReadCarrierNote={props.onReadCarrierNote} />
        </div>
        <div className="staff-case-decision">
          <CaseRecommendation {...props} active={active} onEscalate={() => setEscalation(true)} />
          {active.delivery && !["approved", "executed"].includes(active.status) && <ResolutionChoices {...props} key={active.id} active={active} />}
        </div>
      </div>
      {(escalation || props.requestEscalation) && <Dialog className="staff-escalation" labelledBy="staff-escalation-title" onClose={closeEscalation} busy={busy}>
        <form onSubmit={event => {
          event.preventDefault();
          if (active.status === "executed" || !props.reason.trim() || busy || (escalationOverrides && !escalationCode)) return;
          props.onEscalate(active.id, props.reason, escalationOverrides ? escalationCode : undefined);
          closeEscalation();
        }}>
          <h2 id="staff-escalation-title">Escalate to manager</h2>
          <p>This saves your note and marks the case for manager review.</p>
          {escalationOverrides && <OverrideReason value={escalationCode} onChange={setEscalationCode} />}
          <label>What needs checking?
            <textarea value={props.reason} maxLength={500} required onChange={event => props.onReasonChange(event.target.value)} />
          </label>
          <div className="actions">
            <button type="button" className="quiet" onClick={closeEscalation}>Cancel</button>
            <button type="submit" className="quiet" disabled={busy || !props.reason.trim() || (escalationOverrides && !escalationCode)}>Send to manager</button>
          </div>
        </form>
      </Dialog>}
    </>}
  </section>;
}

export function CaseRecommendation({
  active, busy, mayApprove, evidenceNeedsRefresh, onStartInvestigation, onCheckOrder, onApprove, onDecline,
  onCreateReplacement, onUndoPolicyApproval, compact = false, caseTag, report, onReportChange, onSubmitReport, onEscalate,
}: Pick<Props, "busy" | "mayApprove" | "evidenceNeedsRefresh" | "onStartInvestigation" |
  "onCheckOrder" | "onApprove" | "onDecline" | "onCreateReplacement"> &
  Partial<Pick<Props, "caseTag" | "report" | "onReportChange" | "onSubmitReport" | "onUndoPolicyApproval">> &
  { active: Case; compact?: boolean; onEscalate?: () => void }) {
  const pending = ["queued", "running"].includes(active.latest_job?.status ?? "");
  const locked = busy || pending;
  const ready = active.proposal && !evidenceNeedsRefresh && active.status === "awaiting_review";
  const initial = active.status === "open" && !active.assessment && !pending;
  const blocked = !ready && !initial && !pending && !["approved", "executed"].includes(active.status);
  const canInvestigate = Boolean(active.delivery && active.status === "open" && !active.shipment_investigation);
  const blockers = Object.entries(requirements)
    .filter(([key]) => active.assessment && active.assessment.facts[key] !== true).map(([, label]) => label);
  const complete = active.operation?.status === "verified";
  const conflict = !compact && (initial || blocked) && caseTag?.label === "Carrier conflict";
  const pair = conflict ? terminalConflict(active) : null;
  const overdue = initial && caseTag?.label === "Overdue";
  const lost = initial && caseTag?.label === "Lost";
  const resolution = active.proposal?.document.resolution;
  const action = resolution?.action ?? "replace";
  const label = resolutionLabels[action];
  const headline = ready && resolution && action !== "replace" ? "Proposed " + resolutionSummary(resolution) :
    ready ? "Replace " + formatCaseItems(active.proposal!.document.request.items) :
    complete ? (action === "replace" ? "Replacement confirmed" : "Resolution confirmed") : active.status === "executed" ? "Resolution needs confirmation" :
    active.status === "approved" ? (action === "replace" ? "Replacement approved" : "Resolution approved") :
    pending ? "Checking the order" : conflict ? "Carriers disagree on this parcel" :
    overdue ? "This parcel is overdue" : lost ? "The carrier marked this parcel lost" :
    initial ? "Next step: check the evidence" : "Can’t propose a fix yet";
  const automatic = active.policy_confirmation?.status === "pending";
  const guidance = automatic ? "The approval policy will confirm this after the undo window." :
    ready ? "Nothing is created yet." :
    resolution && action !== "replace" && ["approved", "executed"].includes(active.status)
      ? resolutionSummary(resolution) :
    pending ? "You can leave this page and come back when the checks finish." :
    pair ? "Carrier marked it lost on " + formatCaseTime(pair.lost.event_at) +
      ", but also shows a delivery. Check with the carrier before promising a replacement." :
    conflict ? "The carrier’s tracking records disagree. Check with the carrier before promising a replacement." :
    overdue ? "The parcel is past its promised delivery date. Check the latest tracking before deciding what to do." :
    lost ? "Check the order and stock before offering a replacement." :
    evidenceNeedsRefresh && (active.proposal || active.status === "approved")
      ? "Check the latest information before approving or creating a replacement." :
    active.latest_job?.status === "failed" ? "We couldn’t finish the checks. Try again or ask your manager." :
    nextStep(active);
  const nextAction = blocked && !conflict && (terminalConflict(active) ||
    (active.delivery && active.assessment?.facts.loss_confirmed === null))
    ? "Ask the carrier for a tracking update or proof of delivery." : "";

  return <section className="card next-step" aria-label="Recommended next step">
    <h2>{headline}</h2>
    <p>{guidance}</p>
    {blocked && blockers.length > 0 && <ul className="staff-decision-blockers">{blockers.map(label => <li key={label}>{label}</li>)}</ul>}
    {nextAction && <p>{nextAction}</p>}
    <div className="actions">
      {!compact && (initial || blocked || pending || evidenceNeedsRefresh) && active.status !== "executed" &&
        <button type="button" className="primary" disabled={locked}
          onClick={canInvestigate ? onStartInvestigation : () => onCheckOrder(active.id)}>
          {pending ? "Checking…" : initial || conflict ? "Investigate shipment" : "Check again"}
        </button>}
      {mayApprove && active.status === "awaiting_review" && <>
        <button type="button" className={compact || !ready ? "quiet" : "primary"} disabled={locked || !ready} onClick={onApprove}>
          {compact ? "Approve" : "Approve " + label}
        </button>
        {!compact && ready && <button type="button" className="quiet" disabled title="Editing a proposal is not available. Check the order again to prepare a new proposal.">Edit</button>}
        <button type="button" className="quiet" disabled={locked} onClick={onDecline}>Reject</button>
      </>}
      {!compact && automatic && onUndoPolicyApproval && <button className="quiet" type="button" disabled={locked} onClick={onUndoPolicyApproval}>Undo policy approval</button>}
      {!compact && !automatic && mayApprove && active.status === "approved" &&
        <button type="button" className={evidenceNeedsRefresh ? "quiet" : "primary"} disabled={locked || evidenceNeedsRefresh}
          onClick={onCreateReplacement}>{action === "replace" ? "Create replacement" : "Confirm " + label}</button>}
    </div>
    {!compact && report !== undefined && (initial || blocked) && <details className="staff-investigation-note">
      <summary>Add a note for the investigation</summary>
      <form onSubmit={onSubmitReport}>
        <label>Shipment report<textarea value={report} maxLength={1000} rows={3} disabled={locked}
          onChange={event => onReportChange?.(event.target.value)} /></label>
        <button className="quiet" type="submit" disabled={locked || !report.trim() || new TextEncoder().encode(report).length > 2000}>
          Investigate with note
        </button>
      </form>
    </details>}
    {ready && !compact && <details className="staff-proposal-reference">
      <summary>Proposal reference · {active.proposal!.content_hash.slice(0, 12)}</summary><p>{active.proposal!.content_hash}</p>
    </details>}
    {ready && mayApprove && <p className="muted">You confirm creation in a second step.</p>}
    {!mayApprove && ["awaiting_review", "approved"].includes(active.status) &&
      <p className="muted">{action === "replace"
        ? "An approver must review this replacement and confirm its creation separately."
        : "An approver must review this proposal and confirm it separately."}</p>}
    {!compact && <button type="button" className="quiet staff-escalate-link" disabled={locked || active.status === "executed"}
      onClick={onEscalate}>Escalate to manager</button>}
  </section>;
}
