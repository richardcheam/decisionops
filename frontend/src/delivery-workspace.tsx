import React, { useEffect, useRef, useState } from "react";
import { orderNumber, customerOrderReferences, internalOrderReferences } from "./customer-account-data";
import { SupportChatWidget } from "./support-chat-widget";
import { caseStatusLabels, formatCaseItems, type Case } from "./staff/case-data";
import { cityForOrder, customerForOrder } from "./staff/delivery-presentation";

export type CaseLink = { case_id: string; order_id: string; shipment_id: string };
export type DeliveryReport = {
  timezone: string; start: string; end: string; as_of: string;
  completed: number; open: number; overdue: number; exceptions: number;
  case_links: CaseLink[];
  semantics: { completed: string; open: string; overdue: string };
};
type Exception = CaseLink & { city: string; triggers: string[]; carrier_status: string; promised_at: string };
export type ChatReply = {
  intent: string; text: string; selected_case_id: string | null;
  report?: DeliveryReport; case_links?: CaseLink[]; evidence_current?: boolean; case_generation?: number;
};
type Message = { id: string; message: string; reply: string; links?: CaseLink[]; caseId?: string | null };
type Props = {
  children: React.ReactNode;
  conversationId: string;
  request: <T>(path: string, body?: unknown) => Promise<T>;
  cases: Case[];
  orders: { id: string; shipments: { id: string }[] }[];
  selected: string;
  chatCase: string | null;
  chatOpen: boolean;
  search: string;
  proposal: React.ReactNode;
  disabled: boolean;
  onCloseChat: () => void;
  onClearContext: () => Promise<void>;
  onSelect: (id: string) => Promise<void>;
  onOpenOrder: (id: string, shipment: string) => Promise<void>;
  onMessage: (message: string, requestId: string) => Promise<ChatReply>;
};
const resolved = new Set(["executed", "rejected"]);
const day = (value: string) => new Date(value).toLocaleDateString("en-GB", { timeZone: "Europe/Paris", day: "numeric", month: "short" });
const time = (value: string) => new Date(value).toLocaleTimeString("en-GB", { timeZone: "Europe/Paris", hour: "2-digit", minute: "2-digit" });
const includes = (value: string, query: string) => value.toLocaleLowerCase().includes(query);

function badge(row: Case, parcel?: Exception) {
  if (resolved.has(row.status)) return {label: "Resolved", tone: "ok"};
  if (parcel?.triggers.includes("carrier_conflict")) return {label: "Carrier conflict", tone: "warning"};
  if (parcel?.carrier_status === "lost") return {label: "Lost", tone: "urgent"};
  if (row.status === "blocked" || row.latest_job?.status === "failed") return {label: "Blocked", tone: "urgent"};
  if (parcel?.triggers.includes("overdue")) return {label: "Overdue", tone: "warning"};
  if (parcel?.carrier_status === "in_transit") return {label: "In transit", tone: "neutral"};
  return { label: caseStatusLabels[row.status] ?? row.status, tone: "warning" };
}

export function DeliveryWorkspace({
  conversationId, request, cases, orders, selected, chatCase, chatOpen, search, proposal,
  disabled, onSelect, onMessage, onOpenOrder, onCloseChat, onClearContext, children,
}: Props) {
  const [report, setReport] = useState<DeliveryReport | null>(null);
  const [queue, setQueue] = useState<Exception[]>([]);
  const [error, setError] = useState("");
  const [messages, setMessages] = useState<Message[]>([]);
  const [draft, setDraft] = useState("");
  const [sending, setSending] = useState(false);
  const [filter, setFilter] = useState("action");
  const [status, setStatus] = useState("");
  const [carrier, setCarrier] = useState("");
  const [city, setCity] = useState("");
  const [mobileDetail, setMobileDetail] = useState(() => Boolean(window.location.hash));
  const list = useRef<HTMLUListElement>(null);
  const messageFlight = useRef(false);
  const lastAutoScope = useRef("");
  const requestRef = useRef(request);
  requestRef.current = request;
  const queueById = new Map(queue.map(row => [row.case_id, row]));
  const rows = cases.map(row => {
    const parcel = queueById.get(row.id);
    return { row, parcel, badge: badge(row, parcel), customer: customerForOrder(row.request.order_id),
      city: parcel?.city ?? row.delivery?.city ?? cityForOrder(row.request.order_id), carrier: "Carrier unavailable" };
  }).sort((a, b) => Number(!a.parcel) - Number(!b.parcel) ||
    (a.parcel?.promised_at ?? "").localeCompare(b.parcel?.promised_at ?? ""));
  const query = search.trim().toLocaleLowerCase();
  const matches = rows.filter(({row, parcel, badge: tag, customer, city: location, carrier: source}) =>
    (filter === "all" || (filter === "resolved" && resolved.has(row.status)) ||
      (filter === "action" && !resolved.has(row.status)) ||
      (filter === "open" && Boolean(parcel) && !resolved.has(row.status)) ||
      (filter === "overdue" && parcel?.triggers.includes("overdue")) ||
      (filter === "exceptions" && Boolean(parcel)) ||
      (filter === "delivered" && parcel?.carrier_status === "delivered")) &&
    (!status || status === tag.label) && (!carrier || carrier === source) && (!city || city === location) &&
    (!query || [row.id, row.request.order_id, orderNumber(row.request.order_id), row.request.shipment_id, customer].some(value => includes(value, query))));
  const linkedOrders = new Set(cases.map(row => row.request.order_id));
  const newOrders = query ? orders.filter(order => !linkedOrders.has(order.id) &&
    [order.id, orderNumber(order.id), customerForOrder(order.id), ...order.shipments.map(shipment => shipment.id)]
      .some(value => includes(value, query))) : [];
  const chatRow = rows.find(entry => entry.row.id === chatCase);
  const currentMatch = matches.some(({row}) => row.id === selected);
  const first = matches[0]?.row.id;
  const scope = JSON.stringify([filter, status, carrier, city, query]);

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
    void onSelect(first).catch(failure => setError((failure as Error).message));
  }, [report, disabled, sending, first, currentMatch, selected, scope]);

  async function choose(id: string) {
    setError("");
    try {
      await onSelect(id);
      setMobileDetail(true);
      document.getElementById("staff-case")?.focus();
    } catch (failure) { setError((failure as Error).message); }
  }

  async function send(event: React.FormEvent) {
    event.preventDefault();
    const raw = draft.trim();
    if (!raw || disabled || messageFlight.current) return;
    const message = internalOrderReferences(raw);
    if (message === null) { setError("Check the order number and try again."); return; }
    messageFlight.current = true;
    setSending(true);
    setError("");
    setDraft("");
    try {
      const id = crypto.randomUUID();
      const reply = await onMessage(message, id);
      setMessages(rows => [...rows, {id, message: raw, reply: customerOrderReferences(reply.text),
        links: reply.case_links || reply.report?.case_links, caseId: reply.selected_case_id}]);
      if (reply.report) setReport(reply.report);
    } catch (failure) {
      setError((failure as Error).message);
      setDraft(raw);
    } finally { messageFlight.current = false; setSending(false); }
  }

  function setListFilter(value: string) {
    setFilter(value); setStatus(""); setCarrier(""); setCity(""); setMobileDetail(false);
  }

  const tabs = [["action", "Needs action"], ["all", "All"], ["resolved", "Resolved"]];
  const metrics = report ? [
    {key: "delivered", label: "Delivered this week", count: report.completed},
    {key: "open", label: "Open parcels", count: report.open},
    {key: "overdue", label: "Overdue parcels", count: report.overdue},
    {key: "exceptions", label: "Exceptions", count: report.exceptions},
  ] : [];
  const lastMessage = messages.at(-1);
  const prompts = chatCase
    ? [["Summarize this case", "What is the status of this case?"], ["What should I do next?", "What’s still missing?"], ["Draft a message to the customer", "Can you draft a message to the customer about this case?"]]
    : [["How many parcels arrived this week?", "How many parcels arrived this week?"], ["Which cases are most urgent?", "Which parcels are overdue?"]];

  return <div className={"staff-delivery-layout" + (chatOpen ? " assistant-open" : "")}>
    <div className="staff-delivery-content">
      <h1>Deliveries</h1>
      {error && !chatOpen && <p role="alert" className="error">{error}</p>}
      <section className="staff-overview" aria-label="Delivery overview">
        {!report ? <p role="status">Loading delivery totals…</p> : <>
          <div className="staff-metrics">{metrics.map(metric => <button key={metric.key} type="button"
            aria-pressed={filter === metric.key} className={metric.key === "overdue" ? "metric-warning" : ""}
            onClick={() => setListFilter(filter === metric.key ? "action" : metric.key)}>
            <span>{metric.label}</span><strong>{metric.count}</strong>
          </button>)}</div>
          <div className="staff-report">
            <span><time data-testid="report-start" dateTime={report.start}>{day(report.start)}</time>–<time data-testid="report-end" dateTime={report.end}>{day(report.end)}</time> · Paris time · Updated <time data-testid="report-freshness" dateTime={report.as_of}>{time(report.as_of)}</time></span>
            <details><summary>Report details</summary><p>Times use {report.timezone}. The end time is exclusive.</p>
              <ul>{Object.values(report.semantics).map(text => <li key={text}>{text}</li>)}</ul>
            </details>
          </div>
        </>}
      </section>
      <div className={"staff-case-grid" + (mobileDetail ? " detail-open" : "")}>
        <section className="card staff-case-list" aria-label="Delivery cases">
          <h2>Cases</h2>
          <div className="staff-case-tabs" aria-label="Case views">{tabs.map(([key,label]) => <button type="button" key={key}
            aria-pressed={filter === key} onClick={() => setListFilter(key)}>{label}</button>)}</div>
          {metrics.some(metric => metric.key === filter) && <p className="staff-active-filter">Showing {metrics.find(metric => metric.key === filter)?.label.toLocaleLowerCase()} cases</p>}
          <div className="staff-case-filters">
            {[{label:"Status", value:status, set:setStatus, options:rows.map(row=>row.badge.label)},
              {label:"Carrier", value:carrier, set:setCarrier, options:rows.map(row=>row.carrier)},
              {label:"City", value:city, set:setCity, options:rows.flatMap(row=>row.city ? [row.city] : [])}].map(field =>
              <label key={field.label}>{field.label}<select value={field.value} onChange={event => { field.set(event.target.value); setMobileDetail(false); }}>
                <option value="">All</option>{[...new Set(field.options)].sort().map(option => <option key={option}>{option}</option>)}
              </select></label>)}
          </div>
          {!matches.length && !newOrders.length && <p className="staff-empty">{!query && filter === "action" && !status && !carrier && !city ? "No exceptions — all parcels on track." : "No cases match these filters."}</p>}
          <ul className="staff-case-rows" ref={list}>{matches.map(({row, parcel, badge:tag, customer, city:location, carrier:source}) => {
            const age = parcel && report ? Math.max(0, Math.floor((Date.parse(report.as_of)-Date.parse(parcel.promised_at))/86_400_000)) : 0;
            return <li key={row.id}><button type="button" aria-pressed={row.id === selected}
              disabled={disabled} onClick={() => void choose(row.id)} onKeyDown={event => {
                if (event.key !== "ArrowDown" && event.key !== "ArrowUp") return;
                event.preventDefault();
                const buttons = Array.from(list.current?.querySelectorAll("button:not(:disabled)") ?? []) as HTMLButtonElement[];
                buttons[buttons.indexOf(event.currentTarget) + (event.key === "ArrowDown" ? 1 : -1)]?.focus();
              }}>
              <span className="staff-row-title"><strong>{orderNumber(row.request.order_id)}</strong><span className="status" data-case-tone={tag.tone}>{tag.label}</span></span>
              <span>{customer} · {formatCaseItems(row.request.items)}</span>
              <span className="staff-row-meta">{location ?? "City unavailable"} · {source}</span>
              <span className="staff-row-meta">{age ? age + (age === 1 ? " day overdue" : " days overdue") : "Updated " + day(row.updated_at)} · Assignee unavailable</span>
              <span className="staff-case-id">{row.id}</span>
            </button></li>;
          })}</ul>
          {newOrders.map(order => <div className="staff-order-result" key={order.id}>
            <strong>{orderNumber(order.id)} · {customerForOrder(order.id)}</strong>
            {order.shipments.map((shipment, index) => <button key={shipment.id} disabled={disabled} type="button"
              onClick={() => { setMobileDetail(true); void onOpenOrder(order.id, shipment.id); }}>
              {order.shipments.length === 1 ? "Open order case" : "Open case for parcel " + (index+1)}
            </button>)}
          </div>)}
        </section>
        <div className="staff-case-detail">
          <button type="button" className="staff-detail-back quiet" onClick={() => {setMobileDetail(false); requestAnimationFrame(() => list.current?.querySelector<HTMLElement>('[aria-pressed="true"]')?.focus());}}>← Back to cases</button>
          {!first && !mobileDetail && !(selected && lastAutoScope.current === scope) ? <div className="card staff-empty">No case to show for these filters.</div> : children}
        </div>
      </div>
    </div>
    <SupportChatWidget variant="staff" open={chatOpen} onClose={onCloseChat}
      restoreFocus={() => document.getElementById("staff-ask")?.focus()} conversationId={conversationId}
      entries={messages.map(entry => ({message: entry.message, reply: entry.reply,
        extra: entry.links?.length ? <div className="case-links">{entry.links.map(link => <button type="button" key={link.case_id}
          disabled={disabled} onClick={() => void choose(link.case_id)}>Open {orderNumber(link.order_id)} · {link.shipment_id}</button>)}</div> : undefined}))}
      message={draft} setMessage={setDraft} onSend={event => void send(event)} busy={disabled || sending} typing={sending}
      context={chatRow ? `Case ${orderNumber(chatRow.row.request.order_id)}${chatRow.city ? " · " + chatRow.city : ""}` : "Whole workspace"}
      removeContext={() => void onClearContext().catch(failure => setError((failure as Error).message))}
      suggestions={prompts.map(([label,message]) => ({label,action:() => setDraft(message)}))}>
      {error && <p role="alert" className="support-notice">{error}</p>}
      {proposal && chatCase === selected && lastMessage?.caseId === selected && proposal}
    </SupportChatWidget>
  </div>;
}
