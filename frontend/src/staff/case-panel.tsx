import type { FormEvent } from "react";
import { caseStatusLabels, formatCaseItems, formatCaseTime, itemName, type Case } from "./case-data";
import { orderNumber } from "../customer-account-data";
import { InvestigationPanel } from "./investigation-panel";

const requirements: Record<string, string> = {
  paid: "Payment confirmed",
  shipped: "Full order shipped",
  loss_confirmed: "Carrier confirms loss",
  quantities_valid: "Items and quantities match",
  no_previous_compensation: "Not already refunded or replaced",
  stock_available: "Replacement stock available",
  policy_permits: "Store policy permits replacement",
};
const events: Record<string, string> = {
  opened: "Case opened",
  customer_report_received: "Customer reported a missing parcel",
  adaptive_started: "Shipment investigation started",
  staff_investigation_requested: "Shipment report received",
  adaptive_proposed: "Evidence checked — proposal prepared",
  adaptive_finished: "Shipment investigation finished",
  investigated: "Order checked",
  reviewed: "Review decision saved",
  approval_invalidated: "Information changed — approval needed again",
  proposal_stale: "Information changed — check again",
  executed: "Replacement created and items set aside",
  escalated: "Marked for manager review",
};
const missingInformation: Record<string, string> = {
  paid: "We need confirmation that this order was paid.",
  shipped: "We need confirmation that all these items were shipped.",
  loss_confirmed: "We need an up-to-date confirmation from the carrier that the parcel is lost.",
  quantities_valid: "We need to confirm these items and quantities match the order.",
  no_previous_compensation: "We need the full refund and replacement history before continuing.",
  stock_available: "We need current stock information before promising a replacement.",
  policy_permits: "We need to confirm which store rule applies to this order.",
};
const failedChecks: Record<string, string> = {
  paid: "Payment is not confirmed for this order.",
  shipped: "These items have not all been shipped.",
  loss_confirmed: "The carrier reports a status other than lost. Ask your manager to review the delivery issue.",
  quantities_valid: "These items or quantities do not match the original order.",
  no_previous_compensation: "These items have already been refunded or replaced.",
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
  active: Case | null;
  caseTag?: { label: string; tone: string };
  onAsk: () => void;
  orderItems?: { variant_id: string; quantity: number }[];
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
  onReportChange: (value: string) => void;
  onSubmitReport: (event: FormEvent) => Promise<void>;
  onReasonChange: (value: string) => void;
  onEscalate: (caseId: string, reason: string) => void;
};

export function CasePanel({
  active, caseTag, onAsk, orderItems, hasSelection, busy, mayApprove, evidenceNeedsRefresh, report, reason,
  onStartInvestigation, onCheckOrder, onApprove, onDecline, onCreateReplacement,
  onReportChange, onSubmitReport, onReasonChange, onEscalate,
}: Props) {
  const pending = active?.latest_job && ["queued", "running"].includes(active.latest_job.status);
  const locked = busy || Boolean(pending);
  const replacementVerified = active?.operation?.status === "verified";

  const initialCheck = active?.status === "open" && !active.proposal;
  const recommendation = active && <CaseRecommendation active={active} busy={busy} mayApprove={mayApprove}
            evidenceNeedsRefresh={evidenceNeedsRefresh} onStartInvestigation={onStartInvestigation}
            onCheckOrder={onCheckOrder} onApprove={onApprove} onDecline={onDecline}
            onCreateReplacement={onCreateReplacement} />;

  return (
    <section className="casepanel" id="staff-case" data-testid="selected-case" tabIndex={-1} aria-label="Selected case">
      {!hasSelection ? (
        <div className="empty card">
          <h2>No case matches this view</h2>
          <p className="muted">Change the filters to see another case.</p>
        </div>
      ) : !active ? (
        <div className="card">Loading case…</div>
      ) : (
        <>
          <section className="card caseheader">
            <div>
              <p className="staff-kicker">Case · {active.delivery ? "missing parcel" : "order check"}</p>
              <h2>{orderNumber(active.request.order_id)}</h2>
              <p className="staff-case-items-title">{formatCaseItems(active.request.items)}</p>
              <p className="muted">— · — · {active.delivery ? `${active.delivery.dispatch_origin} → ${active.delivery.city}` : "—"} · Opened {active.created_at ? formatCaseTime(active.created_at) + " Paris time" : "—"}</p>
            </div>
            <div className="staff-case-header-actions">
              <span className={"status " + active.status} data-case-tone={caseTag?.tone}>{caseTag?.label ?? caseStatusLabels[active.status]}</span>
              <button type="button" className="quiet" onClick={onAsk}>Ask about this case</button>
              <button type="button" aria-label="Copy case ID" title="Copy case ID" onClick={event => {
                const button = event.currentTarget;
                void navigator.clipboard.writeText(active.id).then(() => { button.textContent = "✓"; }).catch(() => {});
              }}>⧉</button>
            </div>
          </section>
          {initialCheck && recommendation}
          {active.latest_job?.status === "failed" && (
            <div role="alert" className="error">
              We could not finish checking this order. Try checking again.
              If it continues, ask your manager for help.
            </div>
          )}
          {active.operation && (
            <section
              className={
                "card outcome " +
                (active.operation.status === "verified" ? "success" : "")
              }
            >
              <p className="eyebrow">Result</p>
              <h2>
                {active.operation.status === "verified"
                  ? "Replacement confirmed"
                  : "Replacement needs confirmation"}
              </h2>
              <p>
                {active.operation.status === "verified"
                  ? "The replacement is created and the items are set aside. They have not been shipped yet."
                  : "We could not confirm the result. Ask your manager to check this case before creating another replacement."}
              </p>
            </section>
          )}
          {active.delivery && <details className="card" aria-label="Carrier timeline">
            <summary>Parcel timeline</summary>
            <p>{active.delivery.dispatch_origin} → {active.delivery.city}. {active.delivery.promised_at ? "Promised " + formatCaseTime(active.delivery.promised_at) : "Delivery promise unknown"}.</p>
            {active.delivery.carrier_events.some(event => event.verified && event.status === "lost") && active.delivery.carrier_events.some(event => event.verified && event.status === "delivered") && <p className="error">Conflicting verified loss and delivery records require review.</p>}
            <ol className="timeline">{active.delivery.carrier_events.map(event => <li key={event.id} data-case-tone={event.status === "lost" ? "urgent" : !event.verified ? "warning" : undefined}>
              <strong>{event.status.replaceAll("_", " ")} · {event.verified ? "Verified record" : "Unverified record"}</strong>
              <p>Event <time dateTime={event.event_at}>{formatCaseTime(event.event_at)}</time> · Received <time dateTime={event.received_at}>{formatCaseTime(event.received_at)}</time></p>
              <p>Source: {event.source} · Event ID: {event.external_id} · Record: {event.id}</p>
              <details><summary>Original simulated carrier event</summary><pre>{JSON.stringify(event.original, null, 2)}</pre></details>
            </li>)}</ol>
          </details>}
          <section className="card">
            <h2>{orderItems ? "Items in the order" : "Items in this case"}</h2>
            <ul className="staff-order-items">{(orderItems?.map(line => [line.variant_id, line.quantity] as const)
              ?? Object.entries(active.request.items)).map(([item, quantity]) =>
              <li key={item}>{item === "canvas-tote" && <img src="/account/tote.webp" width="48" height="48" alt="" />}
                <span>{itemName(item)}</span><span>Qty {quantity}</span></li>)}</ul>
          </section>
          <InvestigationPanel
            caseStatus={active.status}
            hasDelivery={Boolean(active.delivery)}
            investigation={active.shipment_investigation}
            locked={locked}
            report={report}
            onReportChange={onReportChange}
            onSubmitReport={onSubmitReport}
            evidenceNeedsRefresh={evidenceNeedsRefresh}
            replacementVerified={replacementVerified}
          />
          {!replacementVerified && (
            <section className="card">
              <div className="sectionhead">
                <h2>Conditions</h2>
                <span className="muted">
                  {!active.assessment || evidenceNeedsRefresh ? "—" : Object.keys(requirements).filter(key => active.assessment?.facts[key] === true).length} of {Object.keys(requirements).length} met · checked by the coordinator
                </span>
              </div>
              {(() => {
                const values = Object.keys(requirements).map(key => evidenceNeedsRefresh ? null : active.assessment?.facts[key]);
                const met = values.filter(value => value === true).length;
                return <div className="meter" role="img" aria-label={`${met} of ${values.length} conditions confirmed`}>
                  {values.map((value, i) => <span key={i} className={value === true ? "met" : value === false ? "unmet" : "unknown"} />)}
                </div>;
              })()}
              <div className="requirements">
                {Object.entries(requirements).map(([key, label]) => {
                  const value = evidenceNeedsRefresh ? null : active.assessment?.facts[key];
                  const evidence = active.assessment?.read_tools.find(
                    (row) => row.requirement === key,
                  );
                  return (
                    <div className="requirement" key={key}>
                      <span
                        className={
                          "fact-icon " +
                          (value === true
                            ? "true"
                            : value === false
                              ? "false"
                              : "unknown")
                        }
                      >
                        {value === true
                          ? "✓"
                          : value === false
                            ? "×"
                            : "?"}
                      </span>
                      <div>
                        <strong>{label}</strong>
                        <span>
                          {value === true
                            ? "Confirmed"
                            : value === false
                              ? "Not met"
                              : "Needs information"}
                        </span>
                        {value !== true && <p>{value === false ? failedChecks[key] : missingInformation[key]}</p>}
                        {evidence && <small>Last checked {formatCaseTime(evidence.observed_at)}</small>}
                      </div>
                    </div>
                  );
                })}
              </div>
            </section>
          )}
          {!initialCheck && recommendation}
          {active.status !== "executed" && (
            <section className="card">
              <h2>Ask a manager</h2>
              <p className="muted">Save a note, then share the case with your manager.</p>
              <label>
                What needs checking?
                <input
                  value={reason}
                  maxLength={500}
                  onChange={(event) => onReasonChange(event.target.value)}
                  placeholder="For example: the carrier has not confirmed the parcel is lost"
                />
              </label>
              <button
                className="quiet"
                disabled={locked || !reason.trim()}
                onClick={() => onEscalate(active.id, reason)}
              >
                Ask for help
              </button>
            </section>
          )}
          <details className="card">
            <summary>Technical details</summary>
            {active.shipment_investigation && <p>{active.shipment_investigation.mode === "llm" ? "Local LLM specialists" : active.shipment_investigation.mode === "mock_specialists" ? "Simulated specialists" : active.shipment_investigation.mode === "simulated_decisions" ? "Simulated Decisions responses" : "Rules investigation"}</p>}
            <pre>{JSON.stringify(active, null, 2)}</pre>
          </details>
          <section className="card">
            <h2>Activity log</h2>

            <ol className="staff-activity">
              {active.events?.map((event) => (
                <li key={event.id}>
                  <time dateTime={event.created_at}>{formatCaseTime(event.created_at)}</time>
                  <div>
                    <strong>{events[event.kind] || event.kind}</strong>
                    {event.kind === "customer_report_received" && typeof event.details.message === "string" && <p>{event.details.message}</p>}
                    {typeof event.details.actor === "string" && <p>{event.details.actor}</p>}
                  </div>
                </li>
              ))}
              {active.status === "awaiting_review" && <li className="staff-awaiting"><span>Now</span><div>Waiting for an approver{mayApprove ? " · You can approve" : ""}</div></li>}
            </ol>
          </section>
        </>
      )}
    </section>
  );
}


export function CaseRecommendation({
  active, busy, mayApprove, evidenceNeedsRefresh, onStartInvestigation,
  onCheckOrder, onApprove, onDecline, onCreateReplacement, compact = false,
}: Pick<Props, "busy" | "mayApprove" | "evidenceNeedsRefresh" | "onStartInvestigation" |
  "onCheckOrder" | "onApprove" | "onDecline" | "onCreateReplacement"> & { active: Case; compact?: boolean }) {
  const pending = active.latest_job && ["queued", "running"].includes(active.latest_job.status);
  const locked = busy || Boolean(pending);
  const replacementVerified = active.operation?.status === "verified";
  const canStartDeliveryInvestigation = Boolean(active.delivery && active.status === "open");
  const carrierEvents = active.delivery?.carrier_events ?? [];
  const carrierConflict = carrierEvents.some(event => event.verified && event.status === "lost") &&
    carrierEvents.some(event => event.verified && event.status === "delivered");
  let nextStepMessage = active.status === "open" && carrierConflict
    ? "Check the conflicting carrier records before promising a replacement."
    : nextStep(active);
  if (!replacementVerified && pending) {
    nextStepMessage = "We are checking the order. You can leave this page and return later.";
  } else if (!replacementVerified && evidenceNeedsRefresh) {
    nextStepMessage = "Saved evidence needs an explicit investigation refresh before approval or execution.";
  }

  return (
          <section className="card next-step" aria-label="Recommended next step">
            {active.proposal && !evidenceNeedsRefresh && active.status === "awaiting_review" ? <>
              <p className="staff-kicker">Proposal · needs your decision</p>
              <h2>Replace {formatCaseItems(active.proposal.document.request.items)}</h2>
              <p>Set aside a replacement for this order after confirmation. Nothing is created yet.</p>
              {!compact && <p className="staff-hash">{active.proposal.id} · gen {active.generation} · sha {active.proposal.content_hash}</p>}
            </> : <><h2>{compact ? "Proposed action" : "Recommended next step"}</h2><p>{nextStepMessage}</p></>}
            <div className="actions">
              {!compact && canStartDeliveryInvestigation && (
                <button className="primary" disabled={locked}
                  onClick={onStartInvestigation}>
                  Investigate case
                </button>
              )}
              {!compact && !canStartDeliveryInvestigation && active.status !== "executed" && <button
                className={active.proposal && !evidenceNeedsRefresh ? "quiet" : "primary"}
                disabled={locked}
                onClick={() => onCheckOrder(active.id)}
              >
                {pending
                  ? "Checking…"
                  : active.generation
                    ? "Check again"
                    : "Check order"}
              </button>}
              {mayApprove && active.status === "awaiting_review" && (
                <>
                  <button
                    className={compact ? "quiet" : "primary"}
                    disabled={locked || evidenceNeedsRefresh}
                    onClick={onApprove}
                  >
                    {compact ? "Approve" : "Approve replacement"}
                  </button>
                  <button
                    className="quiet danger"
                    disabled={locked}
                    onClick={onDecline}
                  >
                    {compact ? "Reject" : "Decline replacement"}
                  </button>
                </>
              )}
              {!compact && mayApprove && active.status === "approved" && (
                <button
                  className="primary"
                  disabled={locked || evidenceNeedsRefresh}
                  onClick={onCreateReplacement}
                >
                  Create replacement
                </button>
              )}
              {pending && <span className="muted" role="status">
                {active.latest_job?.status === "queued" ? "Your order check will start shortly" : "Checking order information"}
              </span>}
            </div>
            {mayApprove && active.status === "awaiting_review" && !evidenceNeedsRefresh && <p className="muted">You confirm creation in a second step.</p>}
            {!mayApprove && ["awaiting_review", "approved"].includes(active.status) &&
              <p className="muted">An approver must review the exact proposal and separately confirm execution.</p>}
          </section>
  );
}
