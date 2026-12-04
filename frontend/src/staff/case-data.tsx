import { productName } from "../customer-account-data";
import type { PolicyCitation } from "./policy-citation";

type Evidence = {
  requirement: string;
  value: boolean | null;
  source_id: string;
  source_version: string;
  observed_at: string;
  details: Record<string, unknown>;
};
type Assessment = {
  facts: Record<string, boolean | null>;
  decision: { status: string; blockers: string[]; unknowns: string[] };
  read_tools: Evidence[];
  scope_reasons?: string[];
};
export type ResolutionAction = "replace" | "refund" | "voucher" | "wait_and_recheck";
export type Resolution = {
  action: ResolutionAction;
  amount_minor?: number;
  recheck_after_hours?: number;
  reason?: string;
};
export const resolutionLabels: Record<ResolutionAction, string> = {
  replace: "replacement",
  refund: "refund",
  voucher: "voucher",
  wait_and_recheck: "carrier recheck",
};
export function resolutionSummary(option: Resolution): string {
  const title = resolutionLabels[option.action];
  if (option.amount_minor !== undefined) {
    return title + " · " + new Intl.NumberFormat("en", { style: "currency", currency: "EUR" }).format(option.amount_minor / 100);
  }
  return option.recheck_after_hours === undefined ? title : title + " · in " + option.recheck_after_hours + " hours";
}

export type Case = {
  id: string;
  status: string;
  generation: number;
  request: {
    order_id: string;
    shipment_id: string;
    items: Record<string, number>;
  };
  updated_at: string;
  created_at?: string;
  delivery?: {
    city: string; promised_at: string | null; dispatch_origin: string; feed_available?: boolean;
    carrier_events: {id: string; source: string; external_id: string; event_at: string; received_at: string; status: string; verified: boolean; original: Record<string, unknown>}[];
  } | null;
  assessment?: Assessment;
  proposal?: {
    id: string;
    content_hash: string;
    document: { policy_id: string; resolution?: Resolution; request: { items: Record<string, number> } };
  } | null;
  policy_check?: { observed_at: string; citation: PolicyCitation } | null;
  policy_confirmation?: {due_at: string; status: string} | null;
  approval?: { operation_id: string; actor: string } | null;
  events?: {
    id: string;
    kind: string;
    created_at: string;
    details: Record<string, unknown>;
  }[];
  latest_job?: {
    id: string;
    status: string;
    action: string;
    error_kind: string | null;
  } | null;
  shipment_investigation?: {
    id: string; generation?: number; historical?: boolean; state: string; report: string; mode: string; reason: string | null;
    unknowns: string[]; blockers: string[]; facts: Record<string, boolean | null>; evidence_current?: boolean; planned_checks?: string[];
    evidence: {tool: string; value: boolean | null; applicability: string; status: string; reason: string | null; observed_at: string; expires_at?: string; source?: {kind:string;observation_id:string;version:string;order_id:string;shipment_id:string;tables:string[]}}[];
    steps: {sequence: number; kind: string; data: {specialist?: string; tool?: string; status?: string; chosen_action?: {tool?: string; kind?: string}; reason?: string}; created_at: string}[];
    specialists?: {name: string; state: string; tools: string[]; reason?: string | null; observations: string[]}[];
  } | null;
  operation?: {
    status: string;
    replacement_id: string;
    operation_id: string;
    meaning: string;
  } | null;
};
export const caseStatusLabels: Record<string, string> = {
  open: "Ready to check",
  awaiting_review: "Ready for your review",
  needs_review: "Needs more information",
  blocked: "Replacement unavailable",
  approved: "Replacement approved",
  rejected: "Replacement declined",
  escalated: "Needs manager review",
  executed: "Replacement created",
};
// Display labels for known variants; requests still use exact IDs.
const productNames: Record<string, string> = {
  "shirt-blue-M": "Blue shirt · Size M",
  "shirt-red-M": "Red shirt · Size M",
};
const paris = "Europe/Paris";
const year = new Intl.DateTimeFormat("en-GB", { year: "numeric", timeZone: paris });
export function formatCaseDate(value: string) {
  const date = new Date(value);
  return date.toLocaleDateString("en-GB", {
    timeZone: paris, day: "numeric", month: "short",
    ...(year.format(date) === year.format(new Date()) ? {} : { year: "numeric" }),
  });
}
export function formatCaseTime(value: string) {
  return formatCaseDate(value) + ", " + new Date(value).toLocaleTimeString("en-GB", {
    timeZone: paris, hour: "2-digit", minute: "2-digit",
  });
}
function itemName(variant: string) { return productName(variant) ?? productNames[variant] ?? variant; }
export function formatCaseItems(value: Record<string, number>) {
  return Object.entries(value)
    .map(([variant, qty]) => `${itemName(variant)} × ${qty}`)
    .join(", ");
}

export function CaseStatusTag({ label, tone }: { label: string; tone: string }) {
  const glyph = { urgent: "×", ok: "✓", warning: "?", neutral: "·" }[tone] ?? "·";
  return <span className="status staff-case-status" data-case-tone={tone}><span aria-hidden="true">{glyph}</span> {label}</span>;
}
