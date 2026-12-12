import React, { useEffect, useLayoutEffect, useRef, useState } from "react";
import { orderNumbers, type PublicOrderNumber } from "./customer-account-data";
import type { ChatUpdate } from "./chat-stream";
import { InvestigationProgress } from "./staff/investigation-panel";
import { SupportChatWidget } from "./support-chat-widget";
import { caseStatusLabels, CaseStatusTag, formatCaseDate, formatCaseItems, formatCaseTime, type Case } from "./staff/case-data";

export type CaseLink = { case_id: string; order_id: string; shipment_id: string };
export type DeliveryReport = {
  timezone: string; start: string; end: string; as_of: string;
  completed: number; open: number; overdue: number; exceptions: number;
  case_links: CaseLink[];
  semantics: { completed: string; open: string; overdue: string };
};
type Exception = CaseLink & { city: string; triggers: string[]; carrier_status: string; promised_at: string };
type AssistantAction = "open_case" | "open_queue" | "open_weekly_report" | "copy_draft";
export type ChatReply = {
  intent: string; text: string; selected_case_id: string | null;
  draft?: string; actions?: AssistantAction[];
  report?: DeliveryReport; case_links?: CaseLink[]; evidence_current?: boolean; case_generation?: number;
};
type Message = { id: string; message: string; reply: string; links?: CaseLink[]; caseId?: string | null; draft?: string; actions?: AssistantAction[] };
type Props = {
  children: (tag?: {label: string; tone: string}) => React.ReactNode;
  conversationId: string;
  request: <T>(path: string, body?: unknown) => Promise<T>;
  cases: Case[];
  orders: (PublicOrderNumber & { customer_name?: string | null; shipments: { id: string }[] })[];
  selected: string;
  loadedCaseId?: string;
  chatCase: string | null;
  chatOpen: boolean;
  search: string;
  proposal: React.ReactNode;
  onInvestigateBatch: (caseIds: string[]) => Promise<void>;
  batchBoard?: React.ReactNode;
  investigation?: Case["shipment_investigation"];
  disabled: boolean;
  onCloseChat: () => void;
  onClearContext: () => Promise<void>;
  onSelect: (id: string, automatic?: boolean) => Promise<void>;
  onOpenOrder: (id: string, shipment: string) => Promise<void>;
  onMessage: (message: string, requestId: string, update?: (event: ChatUpdate) => void) => Promise<ChatReply>;
};
const resolved = new Set(["executed", "rejected"]);
const includes = (value: string, query: string) => value.toLocaleLowerCase().includes(query);

function badge(row: Case, parcel?: Exception) {
  if (resolved.has(row.status)) return {label: "Resolved", tone: "ok"};
  if (parcel?.triggers.includes("carrier_conflict")) return {label: "Carrier conflict", tone: "warning"};
  if (parcel?.carrier_status === "lost") return {label: "Lost", tone: "urgent"};
  if (parcel?.triggers.includes("customer_claim")) return {label: "Needs triage", tone: "warning"};
  if (row.status === "blocked" || row.latest_job?.status === "failed") return {label: "Replacement unavailable", tone: "urgent"};
  if (parcel?.triggers.includes("overdue")) return {label: "Overdue", tone: "warning"};
  if (parcel?.carrier_status === "in_transit") return {label: "In transit", tone: "neutral"};
  return { label: caseStatusLabels[row.status] ?? row.status, tone: "warning" };
}

export function DeliveryWorkspace({
  conversationId, request, cases, orders, selected, loadedCaseId, chatCase, chatOpen, search, proposal,
  disabled, onSelect, onMessage, investigation, onOpenOrder, onCloseChat, onClearContext, children,
  onInvestigateBatch, batchBoard,
}: Props) {
  const { orderNumber, customerOrderReferences } = orderNumbers(orders);
  const [report, setReport] = useState<DeliveryReport | null>(null);
  const [queue, setQueue] = useState<Exception[]>([]);
  const [error, setError] = useState("");
  const [messages, setMessages] = useState<Message[]>([]);
  const [draft, setDraft] = useState("");
  const [sending, setSending] = useState(false);
  const [filter, setFilter] = useState("action");
  const [caseToReveal, setCaseToReveal] = useState<string | null>(null);
  const [checked, setChecked] = useState<string[]>([]);
  const reportDetails = useRef<HTMLDetailsElement>(null);
  const list = useRef<HTMLUListElement>(null);
  const messageFlight = useRef(false);
  const lastAutoScope = useRef("");
  const requestRef = useRef(request);
  requestRef.current = request;
  const queueById = new Map(queue.map(row => [row.case_id, row]));
  const orderNames = new Map(orders.map(order => [order.id, order.customer_name]));
  const rows = cases.map(row => {
    const parcel = queueById.get(row.id);
    return { row, parcel, badge: badge(row, parcel), customer: orderNames.get(row.request.order_id),
      city: parcel?.city ?? row.delivery?.city };
  }).sort((a, b) => Number(!a.parcel) - Number(!b.parcel) ||
    (a.parcel?.promised_at ?? "").localeCompare(b.parcel?.promised_at ?? ""));
  const query = search.trim().toLocaleLowerCase();
  const matches = rows.filter(({row, parcel, customer}) =>
    (filter === "all" || (filter === "resolved" && resolved.has(row.status)) ||
      (filter === "action" && !resolved.has(row.status)) ||
      (filter === "open" && Boolean(parcel) && !resolved.has(row.status)) ||
      (filter === "overdue" && parcel?.triggers.includes("overdue")) ||
      (filter === "exceptions" && Boolean(parcel)) ||
      (filter === "delivered" && parcel?.carrier_status === "delivered")) &&
    (!query || [row.id, row.request.order_id, orderNumber(row.request.order_id), row.request.shipment_id, customer ?? ""].some(value => includes(value, query))));
  const linkedOrders = new Set(cases.map(row => row.request.order_id));
  const newOrders = query ? orders.filter(order => !linkedOrders.has(order.id) &&
    [order.id, orderNumber(order.id), order.customer_name ?? "", ...order.shipments.map(shipment => shipment.id)]
      .some(value => includes(value, query))) : [];
  const actionable = rows.filter(({row}) => !resolved.has(row.status)).map(({row}) => row.id);
  const selectedIds = checked.filter(id => actionable.includes(id));
  function toggleBatch(id: string) {
    setChecked(previous => previous.includes(id) ? previous.filter(value => value !== id) : [...previous, id]);
  }
  async function submitBatch() {
    try {
      await onInvestigateBatch(selectedIds);
      setChecked([]);
    } catch (failure) { setError((failure as Error).message); }
  }
  const chatRow = rows.find(entry => entry.row.id === chatCase);
  const currentMatch = matches.some(({row}) => row.id === selected);
  const first = matches[0]?.row.id;
  const scope = JSON.stringify([filter, query]);

  useEffect(() => {
    function dismiss(event: PointerEvent | KeyboardEvent) {
      const details = reportDetails.current;
      if (!details?.open) return;
      if (event instanceof KeyboardEvent) {
        if (event.key !== "Escape") return;
        event.stopPropagation();
        details.open = false;
        details.querySelector("summary")?.focus();
      } else if (event.target instanceof Node && !details.contains(event.target)) {
        details.open = false;
      }
    }
    document.addEventListener("pointerdown", dismiss);
    document.addEventListener("keydown", dismiss);
    return () => {
      document.removeEventListener("pointerdown", dismiss);
      document.removeEventListener("keydown", dismiss);
    };
  }, []);

  useEffect(() => {
    let disposed = false;
    async function load() {
      try {
        const [summary, exceptions] = await Promise.all([
          requestRef.current<DeliveryReport>("/api/deliveries"),
          requestRef.current<Exception[]>("/api/exceptions"),
        ]);
        if (!disposed) { setReport(summary); setQueue(exceptions); }
      } catch (failure) {
        if (!disposed) setError((failure as Error).message);
      }
    }
    void load();
    const timer = window.setInterval(() => void load(), 5000);
    return () => { disposed = true; window.clearInterval(timer); };
  }, [conversationId]);

  useEffect(() => {
    if (!report || disabled || sending || !first || lastAutoScope.current === scope) return;
    const initial = !lastAutoScope.current;
    lastAutoScope.current = scope;
    if (currentMatch || (initial && selected)) return;
    void onSelect(first, true).catch(failure => setError((failure as Error).message));
  }, [report, disabled, sending, first, currentMatch, selected, scope]);

  async function choose(id: string) {
    setError("");
    try {
      await onSelect(id);
      setCaseToReveal(id);
    } catch (failure) { setError((failure as Error).message); }
  }

  useLayoutEffect(() => {
    if (!caseToReveal || caseToReveal !== loadedCaseId) return;
    setCaseToReveal(null);
    if (chatOpen || batchBoard) return;
    const panel = document.getElementById("staff-case");
    panel?.focus({ preventScroll: true });
    const heading = panel?.querySelector(".caseheader");
    const headerBottom = document.querySelector(".staff-operations-top")?.getBoundingClientRect().bottom ?? 0;
    const top = heading?.getBoundingClientRect().top;
    if (top !== undefined && (top < headerBottom || top > window.innerHeight - 160)) {
      panel?.scrollIntoView({ block: "start" });
    }
  }, [batchBoard, caseToReveal, chatOpen, loadedCaseId]);

  const [progress, setProgress] = useState("");
  const [partial, setPartial] = useState("");
  const [pendingMessage, setPendingMessage] = useState<{ id: string; text: string; failed?: boolean } | null>(null);

  async function send(raw: string, retryId?: string) {
    if (!raw || disabled || messageFlight.current) return;
    messageFlight.current = true;
    setSending(true);
    setError("");
    if (!retryId) setDraft("");
    const id = retryId ?? crypto.randomUUID();
    setPendingMessage({ id, text: raw });
    setPartial("");
    setProgress("");
    try {
      const reply = await onMessage(raw, id, update => {
        if (update.kind === "progress") setProgress(update.text);
        else if (update.kind === "text") setPartial(text => text + update.text);
      });
      setMessages(rows => [...rows, {id, message: raw, reply: customerOrderReferences(reply.text),
        links: reply.case_links || reply.report?.case_links, caseId: reply.selected_case_id, draft: reply.draft, actions: reply.actions}]);
      setPendingMessage(null);
      if (reply.report) setReport(reply.report);
    } catch (failure) {
      setError((failure as Error).message);
      setPendingMessage({ id, text: raw, failed: true });
    } finally { messageFlight.current = false; setSending(false); setProgress(""); setPartial(""); }
  }

  const tabs = [["action", "Needs action"], ["all", "All"], ["resolved", "Resolved"]];
  const metrics = report ? [
    {key: "delivered", label: "Delivered this week", count: report.completed},
    {key: "open", label: "Open parcels", count: report.open},
    {key: "overdue", label: "Overdue", count: report.overdue},
    {key: "exceptions", label: "Exceptions", count: report.exceptions},
  ] : [];
  const lastMessage = messages.at(-1);
  const prompts = chatCase
    ? [["Summarize this case", "What is the status of this case?"], ["What should I do next?", "What’s still missing?"], ["Draft a reply to the customer", "Can you draft a reply to the customer about this case?"]]
    : [["How many parcels arrived this week?", "How many parcels arrived this week?"], ["Which cases are most urgent?", "Which parcels are overdue?"]];

  return <div className={"staff-delivery-layout" + (chatOpen ? " assistant-open" : "")}>
    <div className="staff-delivery-content">

      {error && !chatOpen && <p role="alert" className="error">{error}</p>}
      <section className="staff-overview" aria-label="Delivery overview">
        <div className="staff-report-heading"><h1>Deliveries</h1>
        {!report ? <p role="status">Loading delivery totals…</p> : <>
          <div className="staff-report">
            <span><time data-testid="report-start" dateTime={report.start}>{formatCaseDate(report.start)}</time>–<time data-testid="report-end" dateTime={report.end}>{formatCaseDate(report.end)}</time> · Paris time · Updated <time data-testid="report-freshness" dateTime={report.as_of}>{formatCaseTime(report.as_of)}</time></span>
            <details ref={reportDetails}><summary>How these are counted</summary>
              <div className="staff-report-popover">
                <p><strong>Delivered this week:</strong> Parcels with a confirmed delivery between Monday and Sunday (Paris time).</p>
                <p><strong>Open:</strong> Shipped parcels not yet confirmed delivered.</p>
                <p><strong>Overdue:</strong> Open parcels past their promised delivery date. Overdue doesn’t mean lost.</p>
              </div>
            </details>
          </div>
        </>}
        </div>
          <div className="staff-metrics">{metrics.map(metric => <button key={metric.key} type="button"
            aria-pressed={filter === metric.key} className={metric.key === "overdue" ? "metric-warning" : ""}
            onClick={() => setFilter(filter === metric.key ? "action" : metric.key)}>
            <span>{metric.label}</span><strong>{metric.count}</strong>
          </button>)}</div>
      </section>
      <div className="staff-case-grid">
        <section className="card staff-case-list" aria-label="Delivery cases">
          <div className="staff-queue-heading"><h2>Exception queue</h2><span className="count">{matches.length}</span></div>
          <div className="staff-case-tabs" aria-label="Case views">{tabs.map(([key,label]) => <button type="button" key={key}
            aria-pressed={filter === key} onClick={() => setFilter(key)}>{key === "action" ? <>
              <span className="staff-tab-full">{label}</span><span className="staff-tab-short">To do</span>
            </> : label}</button>)}</div>
          {metrics.some(metric => metric.key === filter) && <p className="staff-active-filter">Showing {metrics.find(metric => metric.key === filter)?.label.toLocaleLowerCase()} cases</p>}
          {!matches.length && !newOrders.length && <p className="staff-empty">{!query && filter === "action" ? "No exceptions — all parcels on track." : "No cases match these filters."}</p>}
          {actionable.length > 0 && <div className="staff-batch-selection">
            <label><input type="checkbox" disabled={disabled || Boolean(batchBoard)}
              checked={selectedIds.length === actionable.length}
              onChange={event => setChecked(event.target.checked ? actionable : [])} />
              Select all needing action
            </label>
            {!!selectedIds.length && <button type="button" disabled={disabled || Boolean(batchBoard)}
              onClick={() => void submitBatch()}>
              {selectedIds.length} selected · Investigate {selectedIds.length} {selectedIds.length === 1 ? "case" : "cases"}
            </button>}
          </div>}
          <ul className="staff-case-rows" ref={list}>{matches.map(({row, parcel, badge:tag, customer, city:location}) => {
            const age = parcel && report ? Math.max(0, Math.floor((Date.parse(report.as_of)-Date.parse(parcel.promised_at))/86_400_000)) : 0;
            return <li key={row.id}>
              {!resolved.has(row.status) && <input type="checkbox" className="staff-batch-check"
                aria-label={`Select ${orderNumber(row.request.order_id)} for investigation`} checked={selectedIds.includes(row.id)}
                disabled={disabled || Boolean(batchBoard)} onChange={() => toggleBatch(row.id)} />}
              <button type="button" aria-pressed={row.id === selected}
              disabled={disabled || report === null} onClick={() => void choose(row.id)} onKeyDown={event => {
                if (event.key !== "ArrowDown" && event.key !== "ArrowUp") return;
                event.preventDefault();
                const buttons = Array.from(list.current?.querySelectorAll("button:not(:disabled)") ?? []) as HTMLButtonElement[];
                buttons[buttons.indexOf(event.currentTarget) + (event.key === "ArrowDown" ? 1 : -1)]?.focus();
              }}>
              <span className="staff-row-title"><strong>{orderNumber(row.request.order_id)}</strong><CaseStatusTag {...tag} /></span>
              <span>{[customer, formatCaseItems(row.request.items)].filter(Boolean).join(" · ")}</span>
              <span className="staff-row-meta">{[location, row.status === "awaiting_review" ? "Ready to approve" : age ? age + (age === 1 ? " day overdue" : " days overdue") : tag.label].filter(Boolean).join(" · ")}</span>
            </button></li>;
          })}</ul>
          <p className="staff-queue-hint">↑ ↓ to move · Enter to open</p>
          {newOrders.map(order => <div className="staff-order-result" key={order.id}>
            <strong>{orderNumber(order.id)}</strong>
            {order.shipments.map((shipment, index) => <button key={shipment.id} disabled={disabled} type="button"
              onClick={() => void onOpenOrder(order.id, shipment.id)}>
              {order.shipments.length === 1 ? "Open order case" : "Open case for parcel " + (index+1)}
            </button>)}
          </div>)}
        </section>
        <div className="staff-case-detail">
          {batchBoard ?? (!first && !(selected && lastAutoScope.current === scope) ? <div className="card staff-empty">No case to show for these filters.</div> : children(rows.find(entry => entry.row.id === selected)?.badge))}
        </div>
      </div>
    </div>
    <SupportChatWidget variant="staff" open={chatOpen} onClose={onCloseChat}
      restoreFocus={() => document.getElementById("staff-ask")?.focus()} conversationId={conversationId}
      entries={[...messages.map(entry => ({id: entry.id, message: entry.message, reply: entry.reply,
        extra: entry.draft || entry.actions?.length || entry.links?.length ? <div className="case-links">
          {entry.draft && <div><strong>Draft · not sent</strong><p>{entry.draft}</p>
            <button type="button" onClick={() => void navigator.clipboard.writeText(entry.draft ?? "")}>Copy draft</button>
          </div>}
          {entry.links?.map(link => <button type="button" key={link.case_id}
            disabled={disabled} onClick={() => void choose(link.case_id)}>Open {orderNumber(link.order_id)} · {link.shipment_id}</button>)}
          {entry.actions?.includes("open_case") && entry.caseId && <button type="button" onClick={() => void choose(entry.caseId!)}>Open selected case</button>}
          {entry.actions?.includes("open_queue") && <button type="button" onClick={() => { onCloseChat(); list.current?.scrollIntoView(); }}>See the queue</button>}
          {entry.actions?.includes("open_weekly_report") && <button type="button" onClick={() => { onCloseChat(); document.querySelector('[data-testid="report-start"]')?.scrollIntoView(); }}>See the weekly report</button>}
        </div> : undefined})), ...(pendingMessage ? [{id: pendingMessage.id, message: pendingMessage.text, fresh: sending,
          retry: pendingMessage.failed ? () => void send(pendingMessage.text, pendingMessage.id) : undefined}] : [])]}
      message={draft} setMessage={setDraft} onSend={event => { event.preventDefault(); void send(draft.trim()); }} busy={disabled || sending}
      pendingRequestId={sending ? pendingMessage?.id : undefined} progress={progress} partialReply={partial} waitingForReply={sending}
      context={chatRow ? `Case ${orderNumber(chatRow.row.request.order_id)}` : "Whole workspace"}
      removeContext={() => void onClearContext().catch(failure => setError((failure as Error).message))}
      suggestions={prompts.map(([label,message]) => ({label,action:() => setDraft(message)}))}>
      {error && <p role="alert" className="support-notice">{error}</p>}
      {investigation && <InvestigationProgress investigation={investigation} />}
      {proposal && chatCase === selected && lastMessage?.caseId === selected && proposal}
    </SupportChatWidget>
  </div>;
}
