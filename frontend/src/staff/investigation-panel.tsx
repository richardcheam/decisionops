import type { FormEvent } from "react";
import { formatCaseTime, type Case } from "./case-data";

type Investigation = NonNullable<Case["shipment_investigation"]>;

const toolLabels: Record<string, string> = {
  order_manifest: "Order items",
  replacement_policy: "Store replacement policy",
  payment: "Payment",
  fulfilment: "Shipment",
  carrier_loss: "Carrier loss confirmation",
  compensation_history: "Refund and replacement history",
  inventory: "Available stock",
};

function investigationStatus(
  investigation: Investigation, needsRefresh: boolean, replacementVerified: boolean,
) {
  if (replacementVerified) {
    return "These checks are complete. The replacement was created and confirmed.";
  }
  if (investigation.historical) {
    return "These checks are from an earlier review. Use the latest order checks and proposal.";
  }
  if (investigation.state === "active") {
    return "Investigation in progress. You can refresh or return later.";
  }
  if (investigation.state === "proposed") {
    return needsRefresh
      ? "Investigation complete. Check the order again before reviewing the replacement."
      : "Investigation complete. Replacement proposal ready for your review.";
  }
  return investigation.blockers.length
    ? "Investigation finished. A required condition was not met."
    : "Investigation finished. More information or staff review is needed.";
}

function SpecialistTracks({ investigation }: { investigation: Investigation }) {
  const { specialists, evidence } = investigation;
  if (!specialists?.length) return null;

  return (
    <section aria-label="Investigation checks" className="specialists">
      <h3>Investigation checks</h3>
      <div className="tracks">
        {specialists.map(branch => {
          const running = investigation.state === "active" && branch.state === "pending" && !investigation.historical;
          const observations = new Set(branch.observations);
          const completedTools = new Set(evidence
            .filter(row => row.source && observations.has(row.source.observation_id))
            .map(row => row.tool));
          const tools = [...new Set(branch.tools)];
          const label = branch.name.replaceAll("_", " ");
          const state = branch.state === "pending" ? "Waiting" : branch.state === "complete" ? "Finished" : "Review needed";
          return (
            <div key={branch.name} className={"track track-" + branch.name} data-live={running}>
              <div className="track-head">
                <h4>{label} specialist</h4>
                <span className={"tag" + (running ? " tag-live" : "")}>{running ? "working" : state}</span>
              </div>
              <ol className="steps" aria-label={label + " specialist reads"}>
                {tools.map(tool => {
                  const completed = completedTools.has(tool);
                  const finding = evidence.find(row => row.tool === tool && row.source && observations.has(row.source.observation_id));
                  const glyph = finding?.value === true ? "✓" : finding?.value === false ? "×" : "?";
                  return (
                    <li key={tool} className={"step " + (finding?.value === false ? "step-failed" : completed ? "step-done" : "step-wait")}>
                      <span className="step-mark" aria-hidden="true">{glyph}</span>
                      <span>{toolLabels[tool] || "Additional check"}</span>
                      <em>{completed ? "Checked" : "Not checked"}</em>
                    </li>
                  );
                })}
                {running && (
                  <li className="step step-live">
                    <span className="step-mark" aria-hidden="true" />
                    <span>Gathering evidence</span><em>in progress</em>
                  </li>
                )}
              </ol>
            </div>
          );
        })}
      </div>
    </section>
  );
}

function EvidenceList({ evidence, needsRefresh }: { evidence: Investigation["evidence"]; needsRefresh: boolean }) {
  return (
    <ol className="timeline evidence-list">
      {evidence.map((row, index) => {
        const current = row.applicability === "current";
        let finding = "Needs information";
        if (needsRefresh) finding = "Check again";
        else if (!current) finding = "Check again";
        else if (row.value === true) finding = "Confirmed";
        else if (row.value === false) finding = "Not met";

        const { source } = row;
        return (
          <li key={source?.observation_id || index} data-value={needsRefresh || !current ? "unknown" : String(row.value)}>
            <strong>{toolLabels[row.tool] || "Additional check"}</strong>: {finding}
            <time>Checked {formatCaseTime(row.observed_at)}{row.expires_at ? " · Valid until " + formatCaseTime(row.expires_at) : ""}</time>
          </li>
        );
      })}
    </ol>
  );
}

type Props = {
  caseStatus: string;
  hasDelivery: boolean;
  investigation: Case["shipment_investigation"];
  locked: boolean;
  report: string;
  onReportChange: (value: string) => void;
  onSubmitReport: (event: FormEvent) => Promise<void>;
  evidenceNeedsRefresh: boolean;
  replacementVerified: boolean;
};

export function InvestigationPanel({
  caseStatus, hasDelivery, investigation, locked, report, onReportChange, onSubmitReport,
  evidenceNeedsRefresh, replacementVerified,
}: Props) {
  const reportTooLong = new TextEncoder().encode(report).length > 2000;
  const hasInvalidEvidence = !investigation?.historical && investigation?.evidence.some(row =>
    ["expired", "dependency_changed", "future_timestamp", "conflicting_active_contents"].includes(row.applicability));

  return (
    <section className="card" aria-label="Shipment investigation">
      <h2>Investigation</h2>
      {caseStatus !== "executed" && (
        <details open={!hasDelivery} className="manual-report">
          <summary>Add a shipment report</summary>
          <form onSubmit={event => void onSubmitReport(event)}>
            <label htmlFor="shipment-report">Shipment report</label>
            <textarea
              id="shipment-report"
              rows={3}
              maxLength={1000}
              value={report}
              onChange={event => onReportChange(event.target.value)}
              placeholder="For example: the customer says their parcel has not arrived."
              disabled={locked}
              required
            />
            {reportTooLong && <p>Please shorten the report before submitting.</p>}
            <button type="submit" className="quiet" disabled={locked || !report.trim() || reportTooLong}>
              Investigate shipment
            </button>
          </form>
        </details>
      )}
      {investigation && (
        <div aria-live="polite">
          {evidenceNeedsRefresh && !replacementVerified && (
            <p role="status" className="error">The information may have changed. Check the order again before using these findings.</p>
          )}
          <p role="status" className="investigation-status"
            data-state={replacementVerified || investigation.historical ? "historical" : investigation.state}>
            {investigationStatus(investigation, evidenceNeedsRefresh, replacementVerified)}
          </p>
          <SpecialistTracks investigation={investigation} />
          {hasInvalidEvidence && (
            <p role="status" className="error">Saved findings include expired, changed or conflicting evidence. Refresh the investigation before treating these findings as current.</p>
          )}
          <p className="investigation-meta">Saved report: {investigation.report}</p>
          <p className="investigation-meta">{investigation.unknowns.length} checks still unknown</p>
          <EvidenceList evidence={investigation.evidence} needsRefresh={evidenceNeedsRefresh} />
        </div>
      )}
    </section>
  );
}

export function InvestigationProgress({ investigation }: { investigation: Investigation }) {
  if (investigation.historical) return null;
  const checked = [...new Set(investigation.evidence
    .filter(row => row.applicability === "current" && Object.hasOwn(toolLabels, row.tool))
    .map(row => toolLabels[row.tool]))];
  const message = investigation.state === "active"
    ? "Checking the order and parcel"
    : investigation.state === "proposed"
      ? "Replacement proposal ready for review"
      : "Checks finished. Review the case for the next step.";
  return <div className="support-notice" role="status" aria-label="Investigation progress">
    <strong>{message}</strong>
    {checked.length > 0 && <p>Checked: {checked.join(", ")}</p>}
  </div>;
}
