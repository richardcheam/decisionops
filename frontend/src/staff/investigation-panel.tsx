import type { Case } from "./case-data";

type Investigation = NonNullable<Case["shipment_investigation"]>;

const toolLabels: Record<string, string> = {
  order_manifest: "Order items",
  replacement_policy: "Store replacement policy",
  payment: "Payment",
  fulfilment: "Shipment",
  carrier_loss: "Carrier loss confirmation",
  compensation_history: "Refund and replacement history",
  claimant_history: "Customer's earlier compensations",
  inventory: "Available stock",
};

export function InvestigationProgress({ investigation }: { investigation: Investigation }) {
  if (investigation.historical) return null;
  const checked = [...new Set(investigation.evidence
    .filter(row => row.applicability === "current" && Object.hasOwn(toolLabels, row.tool))
    .map(row => toolLabels[row.tool]))];
  const active = investigation.state === "active";
  const latestReads = new Map<string, boolean>();
  for (const { kind, data } of investigation.steps) {
    if (!data.tool) continue;
    if (kind === "specialist_read_reserved") latestReads.set(data.tool, true);
    if (kind === "specialist_read_result") latestReads.set(data.tool, false);
  }
  const running = [...latestReads].find(([tool, pending]) => pending && Object.hasOwn(toolLabels, tool))?.[0];
  const lastCompleted = [...investigation.steps].reverse()
    .find(({ kind, data }) => kind === "specialist_read_result" && data.tool && Object.hasOwn(toolLabels, data.tool))?.data.tool;
  const lastChecked = (lastCompleted && toolLabels[lastCompleted]) || checked.at(-1);
  const message = active
    ? running
      ? `Checking ${running === "carrier_loss" ? "the carrier record" : toolLabels[running].toLowerCase()}…`
      : lastChecked ? "Checked: " + lastChecked : "Checking the order and parcel…"
    : investigation.state === "proposed"
      ? "Replacement proposal ready for review"
      : "Checks finished. Review the case for the next step.";
  return <div className="support-notice" role="status" aria-label="Investigation progress">
    <strong className={active ? "support-investigation-active" : undefined}>{message}</strong>
    {!active && checked.length > 0 && <p>Checked: {checked.join(", ")}</p>}
  </div>;
}
