import { readChatReply, type ChatUpdate } from "../chat-stream";

export type Step = { who: string; what: string; meta: string | null; state: "done" | "running" | "waiting"; tools?: string[] };
export type Activity = { case_id: string; order: string; state: "running" | "finished"; steps: Step[]; cost_recorded: boolean;
  model_calls?: number; pending_calls?: number; cost_usd?: string | null };

export type AttentionCard = {
  type: "attention"; total: number; detected_before_contact: number;
  groups: { label: string; count: number }[];
  oldest: { case_id: string; order: string; city: string; opened_at: string } | null;
  cases: { case_id: string; order: string; city: string; kind: string; status: string; detected_before_contact: boolean }[];
};
export type InvestigationCard = {
  type: "investigation"; case_id: string; order: string; state: "not_started" | "running" | "finished";
  met: number; conditions: number; steps: { text: string; state: string; parallel: boolean }[];
  unverified?: string[]; can_check_missing?: boolean;
};
export type Citation = { clause_id: string; section: string; title: string; text: string; version: number | string; effective_from: string; document_title?: string };
export type EvidenceCard = {
  type: "evidence"; case_id: string; order: string; customer: string | null; city: string | null; currency: string;
  items: { variant: string; quantity: number; unit_price_minor: number; available: number | null }[];
  stock_checked?: boolean; carrier_checked?: boolean;
  carrier: { status: string; at: string; verified: boolean } | null | false | [];
  evidence_current: boolean; recorded_at_creation?: boolean; facts: { name: string; value: boolean | null }[]; citation: Citation | null;
};
export type ProposalCard = {
  type: "proposal"; case_id: string; order: string; action: string; items: Record<string, number>; status: string;
  generation: number; proposal_id: string; content_hash: string; approved_by: "you" | "approval policy" | null;
  approved_at: string | null; operation_id: string | null; created: boolean; undo_due_at: string | null; can_approve: boolean; notice?: string | null; policy_note?: string | null;
};
export type BatchRow = {
  case_id: string; order: string; note: string; by?: "you" | "policy"; action?: string;
  generation?: number; proposal_id?: string; content_hash?: string; forecast?: boolean;
  operation_id?: string | null; undo_due_at?: string | null; creating?: boolean;
  unverified?: string[]; changed?: string[];
};
export type BatchCard = {
  type: "batch"; batch_id: string | null; policy: { mode: "off" | "shadow" | "on"; version: number; limit_minor: number };
  agreement: { reviewed: number; agreed: number; unsafe: number; text?: string };
  candidates: { case_id: string; order: string; status: string }[];
  ready: BatchRow[]; approved: BatchRow[]; created: BatchRow[]; incomplete: BatchRow[];
  needs_you: BatchRow[]; in_progress: BatchRow[]; finished: boolean;
};
export type ConflictCard = {
  type: "conflict"; case_id: string; order: string; sources: { source: string; says: string }[];
  unresolved: string; suggestion: string; verify: string[]; draft_question: string | null;
  findings: { source: string; field: string; value: string | boolean; confidence: number | null; needs_staff_review: boolean; label: string; quote?: string | null; model_id?: string; fell_back_from?: string[] }[];
};
export type DraftCard = {
  type: "draft"; kind: "customer_reply" | "carrier_claim"; case_id: string; order: string; text: string;
  customer?: string | null; conflict_question?: boolean; can_send?: boolean;
  amount_minor?: number; currency?: string; content_hash?: string; filed?: boolean; receipt_status?: string | null; source?: string;
};
// "Send all (N)": one press, each draft sent only if it still says what the person saw (its hash).
export type SendAllCard = { type: "send_all"; count: number; items: { case_id: string; order: string; content_hash: string }[] };
export type PolicyCard = { type: "policy"; citations: Citation[] };
export type CapabilitiesCard = {
  type: "capabilities"; title: string; lines: string[]; examples: { label: string; message: string }[]; note: string;
};
export type HelpCard = {
  type: "help"; topic: string; title: string; paragraphs: string[]; notice: string | null;
  links: ({ kind: "doc"; label: string; href: string } | { kind: "screen"; label: string; action: "integrations" | "policy" })[];
};
export type Card = CapabilitiesCard | HelpCard | AttentionCard | InvestigationCard | EvidenceCard | ProposalCard | BatchCard | ConflictCard | DraftCard | SendAllCard | PolicyCard;

export type CopilotReply = {
  text: string | null; tools: string[]; chooser: "model" | "rules"; cards: Card[];
  activity: Step[]; suggestions: string[];
};
export type QueueRow = {
  case_id: string; order: string; customer: string | null; city: string; kind: string;
  chip: "Needs you" | "Investigating" | "Proposal ready" | "Waiting" | "Resolved";
  note: string; item: string | null; amount_minor: number | null; currency: string | null; opened_at: string;
};
export type Queue = { open: number; groups: { label: string; count: number }[]; cases: QueueRow[] };
export type CaseView = { activity: Activity | null; cards: Card[]; drafts: DraftCard[] };
export type Context = { username: string; role: "staff" | "approver"; store_name: string; policy_mode: "off" | "shadow" | "on"; trace_url: string | null; integrations?: boolean };

export class RequestError extends Error {
  constructor(message: string, readonly status: number) { super(message); }
}

const MESSAGES: Record<number, string> = {
  401: "Your sign-in was not accepted. Sign in again.",
  403: "Your account cannot do this. Ask an approver.",
  404: "That case or order is no longer available.",
  409: "This case changed. The card has been refreshed; review it before continuing.",
  422: "That request was not valid.",
  429: "Too many requests. Try again shortly.",
};

export type Request = <T>(path: string, body?: unknown, update?: (event: ChatUpdate) => void, method?: "POST" | "PUT") => Promise<T>;

export function makeRequest(authorization: string | null): Request {
  return async function request<T>(path: string, body?: unknown, update?: (event: ChatUpdate) => void, method?: "POST" | "PUT") {
    let response: Response;
    try {
      response = await fetch(path, {
        method: body === undefined ? "GET" : method ?? "POST",
        credentials: authorization ? "omit" : "same-origin",
        cache: "no-store",
        headers: {
          ...(authorization ? { Authorization: authorization } : {}),
          ...(update ? { Accept: "text/event-stream" } : {}),
          "Content-Type": "application/json",
        },
        body: body === undefined ? undefined : JSON.stringify(body),
      });
    } catch {
      throw new RequestError("We cannot reach the store right now. Try again in a moment.", 0);
    }
    if (response.ok && update) return await readChatReply<T>(response, update);
    const data = await response.json().catch(() => null);
    if (!response.ok) throw new RequestError(MESSAGES[response.status] ?? "The store is temporarily unavailable. Try again.", response.status);
    return data as T;
  };
}

export const euros = (minor: number, currency = "EUR") =>
  new Intl.NumberFormat("en-IE", { style: "currency", currency, maximumFractionDigits: minor % 100 ? 2 : 0 }).format(minor / 100);

export const shortDate = (value: string) =>
  new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", timeZone: "Europe/Paris" }).format(new Date(value));
