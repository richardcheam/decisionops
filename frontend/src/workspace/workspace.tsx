import { useEffect, useMemo, useRef, useState } from "react";
import type { ChatUpdate } from "../chat-stream";
import { MODE_SHORT } from "../copilot/policy-words";
import {
  makeRequest, RequestError,
  type Activity, type Card, type CaseView, type Context, type CopilotReply, type DraftCard, type Queue, type QueueRow, type Request, type SendAllCard, type Step,
} from "../copilot/api";
import { CardView, ErrorCard, SendAll } from "../copilot/cards";
import { IntegrationsPanel } from "../copilot/integrations-panel";
import { PolicyPanel } from "../copilot/policy-panel";
import "../copilot/copilot.css";
import "./workspace.css";
import { CasePane } from "./case-pane";
import { Icon } from "./icons";
import { QueuePane } from "./queue";
import { clockTime } from "./time";

type Message =
  | { id: string; role: "you"; text: string }
  | { id: string; role: "agent"; text?: string | null; cards: Card[]; suggestions: string[]; pending?: string; error?: string; retry?: string };

const START = ["What needs my attention today?"];
const uid = () => crypto.randomUUID();
const CASE_CARDS = ["investigation", "evidence", "proposal", "conflict"];
type Pane = { kind: "case"; caseId: string } | { kind: "replies" } | null;

// What changed between two reads of one case: only sections the person can see, from the two records.
function changesBetween(before: CaseView, after: CaseView): string[] {
  const pick = (view: CaseView, type: string) => view.cards.find(card => card.type === type) as Record<string, unknown> | undefined;
  const same = (a: unknown, b: unknown) => JSON.stringify(a ?? null) === JSON.stringify(b ?? null);
  const names: string[] = [];
  if (!same(pick(before, "evidence")?.carrier, pick(after, "evidence")?.carrier) && pick(after, "evidence")?.carrier) names.push("carrier");
  if (!same(pick(before, "evidence")?.facts, pick(after, "evidence")?.facts) && (pick(after, "evidence")?.facts as unknown[] | undefined)?.length) names.push("eligibility");
  const [was, now] = [pick(before, "proposal"), pick(after, "proposal")];
  if (now && (!was || was.status !== now.status || was.created !== now.created)) names.push("proposal");
  return names;
}

export function Workspace({ demo, openPanel }: { demo?: boolean; openPanel?: boolean }) {
  const [request, setRequest] = useState<Request | null>(null);
  const [context, setContext] = useState<Context | null>(null);
  const [conversation, setConversation] = useState("");
  const [messages, setMessages] = useState<Message[]>([]);
  const [draft, setDraft] = useState("");
  const [working, setWorking] = useState(false);
  const [turnSteps, setTurnSteps] = useState<Step[]>([]);
  const [signInError, setSignInError] = useState("");
  const [queue, setQueue] = useState<Queue | null>(null);
  const [pane, setPane] = useState<Pane>(null);
  const [views, setViews] = useState<Record<string, CaseView>>({});
  const [caseError, setCaseError] = useState<string | null>(null);
  const [changes, setChanges] = useState<{ names: Set<string>; since: string } | null>(null);
  const [replies, setReplies] = useState<{ drafts: DraftCard[]; claims: DraftCard[]; all: SendAllCard | null }>({ drafts: [], claims: [], all: null });
  const [panelOpen, setPanelOpen] = useState(() => openPanel || (window.matchMedia?.("(min-width: 901px)").matches ?? true));
  const [menuOpen, setMenuOpen] = useState(false);
  const [policyOpen, setPolicyOpen] = useState<false | { preset?: "off" | "shadow" | "on" }>(false);
  const [integrationsOpen, setIntegrationsOpen] = useState(false);
  const [now, setNow] = useState(Date.now());
  const [attempt, setAttempt] = useState(0);
  const end = useRef<HTMLDivElement>(null);
  const previous = useRef<Record<string, { view: CaseView; at: string }>>({});

  async function open(auth: string | null) {
    const call = makeRequest(auth);
    const loaded = await call<Context>("/api/copilot/context");
    const created = await call<{ id: string }>("/api/conversations", {});
    setRequest(() => call);
    setContext(loaded);
    setConversation(created.id);
  }
  useEffect(() => { if (demo) void open(null).catch(failure => setSignInError((failure as Error).message)); }, [demo]);
  useEffect(() => { const timer = window.setInterval(() => setNow(Date.now()), 30_000); return () => window.clearInterval(timer); }, []);
  useEffect(() => { end.current?.scrollIntoView?.({ block: "end" }); }, [messages, working]);

  // The queue follows the records: quickly while something is running, slowly otherwise.
  const busy = working || !!queue?.cases.some(row => row.chip === "Investigating");
  useEffect(() => {
    if (!request) return;
    let stopped = false, timer = 0;
    async function load() {
      try { const next = await request!<Queue>("/api/copilot/queue"); if (!stopped) setQueue(next); } catch { /* keep the last good queue */ }
      if (!stopped) timer = window.setTimeout(load, busy ? 2000 : 10_000);
    }
    void load();
    return () => { stopped = true; window.clearTimeout(timer); };
  }, [request, busy]);

  const caseId = pane?.kind === "case" ? pane.caseId : null;
  const row = useMemo(() => queue?.cases.find(item => item.case_id === caseId) ?? null, [queue, caseId]);
  const chip = row?.chip;

  // Follow the selected case: re-read while its run is going, and highlight what changed since the last read.
  useEffect(() => {
    if (!request || !caseId) return;
    let stopped = false, timer = 0, failures = 0;
    setCaseError(null);
    async function poll() {
      try {
        const view = await request!<CaseView>(`/api/copilot/cases/${caseId}`);
        if (stopped) return;
        failures = 0;
        const before = previous.current[caseId!];
        if (before) {
          const names = changesBetween(before.view, view);
          if (names.length) setChanges({ names: new Set(names), since: before.at });
        }
        previous.current[caseId!] = { view, at: clockTime() };
        setViews(current => ({ ...current, [caseId!]: view }));
        if (view.cards.some(card => card.type === "investigation" && card.state === "running") || view.activity?.state === "running") timer = window.setTimeout(poll, 1200);
      } catch {
        if (stopped) return;
        failures += 1;
        if (failures >= 3) setCaseError("The case could not be loaded. Nothing changed. Try again in a moment.");
        else timer = window.setTimeout(poll, 1200);
      }
    }
    void poll();
    return () => { stopped = true; window.clearTimeout(timer); };
  }, [request, caseId, attempt, chip]);

  function select(target: Pane) {
    setPane(target);
    setChanges(null);
    setCaseError(null);
  }

  async function refresh(id: string): Promise<Card[]> {
    const view = await request!<CaseView>(`/api/copilot/cases/${id}`);
    setViews(current => ({ ...current, [id]: view }));
    return view.cards;
  }

  // The person's turn. The reply tells the workspace where to look: the case it worked on, or the replies to send.
  function focus(reply: CopilotReply) {
    const drafts = reply.cards.filter(card => card.type === "draft" && card.kind === "customer_reply") as DraftCard[];
    const claims = reply.cards.filter(card => card.type === "draft" && card.kind === "carrier_claim") as DraftCard[];
    const all = (reply.cards.find(card => card.type === "send_all") as SendAllCard | undefined) ?? null;
    if (drafts.length || claims.length || all) { setReplies({ drafts, claims, all }); select({ kind: "replies" }); return; }
    const target = reply.cards.find(card => CASE_CARDS.includes(card.type)) as { case_id: string } | undefined;
    const batch = reply.cards.find(card => card.type === "batch") as { candidates: { case_id: string }[] } | undefined;
    const id = target?.case_id ?? batch?.candidates[0]?.case_id;
    if (id) select({ kind: "case", caseId: id });
  }

  async function send(text: string, replaceId?: string) {
    if (!request || !text.trim() || working) return;
    const pendingId = replaceId ?? uid();
    setWorking(true); setTurnSteps([]);
    setMessages(list => [
      ...list.filter(m => m.id !== replaceId),
      ...(replaceId ? [] : [{ id: uid(), role: "you" as const, text }]),
      { id: pendingId, role: "agent", cards: [], suggestions: [], pending: "Reading your request" },
    ]);
    setDraft("");
    const update = (event: ChatUpdate) => {
      if (event.kind === "progress") setMessages(list => list.map(m => m.id === pendingId ? { ...m, pending: event.text } as Message : m));
      if (event.kind === "activity") setTurnSteps(steps => [...steps, event.step]);
    };
    try {
      const reply = await request<CopilotReply>(`/api/conversations/${conversation}/copilot`, { message: text, request_id: uid() }, update);
      setTurnSteps(reply.activity);
      setMessages(list => list.map(m => m.id === pendingId ? { id: pendingId, role: "agent", text: reply.text, cards: reply.cards, suggestions: reply.suggestions } : m));
      focus(reply);
    } catch (failure) {
      const message = failure instanceof RequestError ? failure.message : "The agent could not finish. Nothing changed.";
      setMessages(list => list.map(m => m.id === pendingId ? { id: pendingId, role: "agent", cards: [], suggestions: [], error: message, retry: text } : m));
    } finally { setWorking(false); }
  }

  if (!context || !request) {
    return <main className="cp cp-signin" id="cp-root">
      <form onSubmit={event => {
        event.preventDefault();
        const data = new FormData(event.currentTarget);
        const auth = "Basic " + btoa(`${data.get("username")}:${data.get("password")}`);
        setSignInError("");
        void open(auth).catch(failure => setSignInError((failure as Error).message));
      }}>
        <div className="cp-brand"><i />DecisionOps</div>
        {demo ? <p className="cp-muted" role="status">{signInError || "Opening your store…"}</p> : <>
          <label>Username<input name="username" autoComplete="username" required /></label>
          <label>Password<input name="password" type="password" autoComplete="current-password" required /></label>
          <button className="cp-btn primary" type="submit">Sign in</button>
          {signInError && <p className="cp-error" role="alert">{signInError}</p>}
        </>}
      </form>
    </main>;
  }

  const last = [...messages].reverse().find(m => m.role === "agent" && !m.pending && !m.error) as Extract<Message, { role: "agent" }> | undefined;
  const chips = last?.suggestions.length ? last.suggestions : messages.length ? [] : START;
  const isApprover = context.role === "approver";
  const cardProps = {
    request, refresh, ask: (text: string) => void send(text), openPolicy: (preset?: "off" | "shadow" | "on") => setPolicyOpen({ preset }), role: context.role,
    openScreen: (screen: "integrations" | "policy") => screen === "policy" ? setPolicyOpen({}) : setIntegrationsOpen(true),
  };
  const view = caseId ? views[caseId] ?? null : null;
  const mobileShows = pane ? "pane" : "queue";

  return <div className={"cp ws" + (panelOpen ? " panel-open" : "") + " show-" + mobileShows} id="cp-root">
    <header className="ws-header">
      <div className="ws-brand"><i />DecisionOps</div>
      <span className="ws-store"><Icon name="store" size={16} />{context.store_name}</span>
      <div className="ws-spacer" />
      <button className={"ws-policy " + context.policy_mode} aria-label={"Approval policy " + MODE_SHORT[context.policy_mode]} disabled={!isApprover} onClick={() => setPolicyOpen({})}
        title={isApprover ? "Open the approval policy" : "An approver changes the approval policy"}><Icon name="shield" size={16} /><span className="ws-policy-label">Approval policy </span><b>{MODE_SHORT[context.policy_mode]}</b>{isApprover && <Icon name="chevronDown" size={14} />}</button>
      <a className="ws-link" href="/customer" target="_blank" rel="noreferrer"><Icon name="eye" size={16} /><span>Customer view</span></a>
      <button className={"ws-link" + (panelOpen ? " on" : "")} aria-pressed={panelOpen} onClick={() => setPanelOpen(open => !open)}><Icon name="panel" size={16} /><span>Copilot</span></button>
      <div className="ws-menu">
        <button className="ws-avatar" aria-label="Account menu" aria-expanded={menuOpen} onClick={() => setMenuOpen(open => !open)}>{(context.username[0] ?? "?").toUpperCase()}</button>
        {menuOpen && <div className="ws-popover" role="menu">
          <p><b>{context.username}</b><br /><span>{isApprover ? "Approver" : "Staff"}</span></p>
          <a role="menuitem" href="/customer" target="_blank" rel="noreferrer">Customer view ↗</a>
          {context.integrations && <button role="menuitem" onClick={() => { setMenuOpen(false); setIntegrationsOpen(true); }}>Integrations</button>}
          {context.trace_url && <a role="menuitem" href={context.trace_url} target="_blank" rel="noreferrer">Trace ↗</a>}
        </div>}
      </div>
    </header>

    <div className="ws-body">
      <QueuePane queue={queue} now={now} selected={caseId} onSelect={item => select({ kind: "case", caseId: item.case_id })} />
      <main className="ws-pane" aria-label="Case">
        {pane && <button className="ws-back" onClick={() => select(null)}><Icon name="chevron" size={16} />Queue</button>}
        {pane?.kind === "case" && row && <CasePane request={request} row={row} view={view} error={caseError} retry={() => setAttempt(n => n + 1)}
          changes={changes} refresh={refresh} ask={text => void send(text)} now={now} />}
        {pane?.kind === "replies" && <section className="ws-replies" aria-label="Replies to send">
          <header><div><h1>Replies to send <span className="ws-count">{replies.drafts.length} draft{replies.drafts.length === 1 ? "" : "s"}</span></h1>
            <p className="ws-sub">Built by code from each case's records. Nothing is sent until you press Send.</p></div>
            {replies.all && <SendAll card={replies.all} request={request} />}</header>
          {replies.drafts.map(item => <CardView key={item.case_id} card={item} {...cardProps} />)}
          {replies.claims.length > 0 && <>
            <h2 className="ws-subhead">Carrier claims to file <span className="ws-count">{replies.claims.length}</span></h2>
            {replies.claims.map(item => <CardView key={item.case_id + "claim"} card={item} {...cardProps} />)}
          </>}
        </section>}
        {!pane && <div className="ws-welcome"><h1>Pick a case</h1><p className="ws-sub">Choose one from the queue, or ask the Copilot what needs you. The Copilot reads and proposes. You decide.</p></div>}
      </main>

      {panelOpen
        ? <aside className="ws-panel" aria-label="Copilot">
          <header><span className="ws-bot"><Icon name="robot" size={20} /></span><div><b>Copilot</b><small>Reads and proposes. Never acts.</small></div>
            <button className="ws-iconbtn" aria-label="Collapse the Copilot" onClick={() => setPanelOpen(false)}><Icon name="panel" /></button></header>
          <div className="ws-thread" aria-label="Conversation with the operations agent">
            {!messages.length && <p className="ws-sub">Ask about your cases. Nothing changes until you approve the exact proposal and confirm it.</p>}
            {messages.map(message => message.role === "you"
              ? <div key={message.id} className="cp-you">{message.text}</div>
              : <div key={message.id} className="ws-agent">
                {message.pending && <p className="cp-typing" role="status"><span className="cp-dots" aria-hidden="true"><i /><i /><i /></span>{message.pending}…</p>}
                {message.error && <ErrorCard message={message.error} retry={message.retry ? () => void send(message.retry!, message.id) : undefined} />}
                {message.text && <p>{message.text}</p>}
                {message.cards.filter((card, index, all) => !(card.type === "evidence" && all.some(other => other.type === "investigation" && (other as { case_id: string }).case_id === (card as { case_id: string }).case_id)))
                  .map((card, index) => <PanelCard key={card.type + index} card={card} props={cardProps}
                  openCase={id => select({ kind: "case", caseId: id })} openReplies={() => select({ kind: "replies" })} />)}
              </div>)}
            {turnSteps.length > 0 && <details className="ws-activity" open={working}><summary>Agent activity <small>{turnSteps.length} step{turnSteps.length === 1 ? "" : "s"}</small></summary>
              <ul className="cp-run">{turnSteps.map((step, index) => <li key={index} className={step.state}><span className="cp-who">{step.who}</span> {step.what}{step.meta && <span className="cp-meta">{step.meta}</span>}</li>)}</ul></details>}
            <div ref={end} />
          </div>
          <div className="ws-compose">
            {chips.length > 0 && <div className="cp-chips">{chips.map(chip => <button key={chip} className="cp-chip" disabled={working} onClick={() => void send(chip)}>{chip}</button>)}</div>}
            <form className="ws-box" onSubmit={event => { event.preventDefault(); void send(draft); }}>
              <textarea rows={1} aria-label="Message the agent" placeholder="Ask about your cases…" value={draft} maxLength={2000} onChange={event => setDraft(event.target.value)}
                onKeyDown={event => { if (event.key === "Enter" && !event.shiftKey) { event.preventDefault(); void send(draft); } }} />
              <button className="ws-sendbtn" type="submit" aria-label="Send" disabled={working || !draft.trim()}><Icon name="arrowUp" size={16} /></button>
            </form>
          </div>
        </aside>
        : <button className="ws-slim" aria-label="Open the Copilot" onClick={() => setPanelOpen(true)}><span className="ws-bot"><Icon name="robot" size={20} /></span><span className="vertical">Copilot</span><Icon name="chevron" size={14} /></button>}
    </div>
    {!panelOpen && <button className="ws-fab" onClick={() => setPanelOpen(true)}><Icon name="robot" size={18} />Ask Copilot</button>}

    {integrationsOpen && context.integrations && <IntegrationsPanel request={request} onClose={() => setIntegrationsOpen(false)} />}
    {policyOpen && <PolicyPanel request={request} preset={policyOpen.preset} onClose={() => setPolicyOpen(false)} onSaved={mode => setContext({ ...context, policy_mode: mode })} />}
  </div>;
}

// In the panel, cards the workspace already shows in full are replaced by one link to them.
function PanelCard({ card, props, openCase, openReplies }: { card: Card; props: Parameters<typeof CardView>[0] extends infer P ? Omit<P & object, "card"> : never; openCase: (id: string) => void; openReplies: () => void }) {
  if (card.type === "draft" || card.type === "send_all") return card.type === "send_all"
    ? <button className="ws-link-btn" onClick={openReplies}>Review them in the workspace →</button> : null;
  if (CASE_CARDS.includes(card.type)) {
    const id = (card as { case_id: string }).case_id, order = (card as { order: string }).order;
    return card.type === "investigation" || card.type === "evidence"
      ? <button className="ws-link-btn" onClick={() => openCase(id)}>Open {order} in the workspace →</button> : null;
  }
  return <CardView card={card} {...(props as Omit<Parameters<typeof CardView>[0], "card">)} />;
}
