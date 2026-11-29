import type { Case } from "./case-data";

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
