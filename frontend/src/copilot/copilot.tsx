import { MODE_SHORT } from "./policy-words";
import { useEffect, useRef, useState } from "react";
import type { ChatUpdate } from "../chat-stream";
import {
  makeRequest, RequestError,
  type Activity, type Card, type Context, type CopilotReply, type Request, type Step,
} from "./api";
import { CardView, ErrorCard } from "./cards";
import { IntegrationsPanel } from "./integrations-panel";
import { PolicyPanel } from "./policy-panel";
import "./copilot.css";

type Message =
  | { id: string; role: "you"; text: string }
  | { id: string; role: "agent"; text?: string | null; cards: Card[]; suggestions: string[]; pending?: string; error?: string; retry?: string };

const START = ["What needs my attention today?"];
const uid = () => crypto.randomUUID();
const isActive = (card: Card) => card.type === "investigation" && card.state === "running";

export function Copilot({ demo }: { demo?: boolean }) {
  const [request, setRequest] = useState<Request | null>(null);
  const [context, setContext] = useState<Context | null>(null);
  const [conversation, setConversation] = useState("");
  const [messages, setMessages] = useState<Message[]>([]);
  const [draft, setDraft] = useState("");
  const [working, setWorking] = useState(false);
  const [turnSteps, setTurnSteps] = useState<Step[]>([]);
  const [activity, setActivity] = useState<Activity | null>(null);
  const [policyOpen, setPolicyOpen] = useState<false | { preset?: "off" | "shadow" | "on" }>(false);
  const [integrationsOpen, setIntegrationsOpen] = useState(false);
  const [signInError, setSignInError] = useState("");
  const end = useRef<HTMLDivElement>(null);
  // Set when following a run keeps failing, so a card never shows "running" for ever.
  const [followError, setFollowError] = useState<string | null>(null);
  const [followAttempt, setFollowAttempt] = useState(0);

  async function open(auth: string | null) {
    const call = makeRequest(auth);
    const loaded = await call<Context>("/api/copilot/context");
    const created = await call<{ id: string }>("/api/conversations", {});
    setRequest(() => call);
    setContext(loaded);
    setConversation(created.id);
  }
  useEffect(() => { if (demo) void open(null).catch(failure => setSignInError((failure as Error).message)); }, [demo]);
  useEffect(() => { end.current?.scrollIntoView?.({ block: "end", behavior: "smooth" }); }, [messages, working]);

  const latestCase = [...messages].reverse().flatMap(m => m.role === "agent" ? [...m.cards].reverse() : [])
    .find(card => "case_id" in card && ["investigation", "proposal"].includes(card.type)) as { case_id: string } | undefined;
  const caseId = latestCase?.case_id;

  // Follow the selected case's run: the activity panel and its cards update live.
  useEffect(() => {
    if (!request || !caseId) return;
    let stopped = false;
    let timer = 0;
    let failures = 0;
    const started = Date.now();
    setFollowError(null);
    async function poll() {
      try {
        const view = await request!<{ activity: Activity | null; cards: Card[] }>(`/api/copilot/cases/${caseId}`);
        if (stopped) return;
        failures = 0;
        setActivity(view.activity);
        replaceCaseCards(caseId!, view.cards);
        if (view.activity?.state === "running") {
          if (Date.now() - started < 120_000) timer = window.setTimeout(poll, 1200);
          else setFollowError("The investigation is taking longer than expected. It may still finish.");
        }
      } catch {
        if (stopped) return;
        // One failed read can be a collision with the worker's write (409) or a blip: keep the
        // last good view and keep following. Repeated failures end in a visible error with Retry.
        failures += 1;
        if (failures >= 3) setFollowError("The case view could not be loaded. Nothing changed. Try again in a moment.");
        else timer = window.setTimeout(poll, 1200);
      }
    }
    void poll();
    return () => { stopped = true; window.clearTimeout(timer); };
  }, [request, caseId, followAttempt]);

  function replaceCaseCards(id: string, cards: Card[]) {
    setMessages(previous => {
      let index = -1;
      previous.forEach((m, at) => {
        if (m.role === "agent" && m.cards.some(card => "case_id" in card && card.case_id === id && card.type !== "draft")) index = at;
      });
      if (index < 0) return previous;
      const message = previous[index] as Extract<Message, { role: "agent" }>;
      const others = message.cards.filter(card => !("case_id" in card) || card.case_id !== id || card.type === "draft");
      const next = [...previous];
      next[index] = { ...message, cards: [...others, ...cards] };
      return next;
    });
  }

  async function refresh(id: string): Promise<Card[]> {
    const view = await request!<{ activity: Activity | null; cards: Card[] }>(`/api/copilot/cases/${id}`);
    setActivity(view.activity);
    replaceCaseCards(id, view.cards);
    if (view.activity?.state === "running") {
      window.setTimeout(() => void refresh(id).catch(() => window.setTimeout(() => void refresh(id).catch(() => {}), 1200)), 1200);
    }
    return view.cards;
  }

  async function send(text: string, replaceId?: string) {
    if (!request || !text.trim() || working) return;
    const pendingId = replaceId ?? uid();
    setWorking(true);
    setTurnSteps([]);
    setMessages(previous => [
      ...previous.filter(m => m.id !== replaceId),
      ...(replaceId ? [] : [{ id: uid(), role: "you" as const, text }]),
      { id: pendingId, role: "agent", cards: [], suggestions: [], pending: "Reading your request" },
    ]);
    setDraft("");
    const update = (event: ChatUpdate) => {
      if (event.kind === "progress") setMessages(previous => previous.map(m => m.id === pendingId ? { ...m, pending: event.text } as Message : m));
      if (event.kind === "activity") setTurnSteps(steps => [...steps, event.step]);
    };
    try {
      const reply = await request<CopilotReply>(`/api/conversations/${conversation}/copilot`, { message: text, request_id: uid() }, update);
      setTurnSteps(reply.activity);
      setMessages(previous => previous.map(m => m.id === pendingId
        ? { id: pendingId, role: "agent", text: reply.text, cards: reply.cards, suggestions: reply.suggestions } : m));
      if (reply.cards.some(isActive)) setActivity(null);
    } catch (failure) {
      const message = failure instanceof RequestError ? failure.message : "The agent could not finish. Nothing changed.";
      setMessages(previous => previous.map(m => m.id === pendingId
        ? { id: pendingId, role: "agent", cards: [], suggestions: [], error: message, retry: text } : m));
    } finally {
      setWorking(false);
    }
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
        <div className="cp-brand"><i />DecisionOps <small>Ops Copilot</small></div>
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
  const modeLabel = MODE_SHORT[context.policy_mode];
  const cardProps = {
    request, refresh, ask: (text: string) => void send(text), openPolicy: (preset?: "off" | "shadow" | "on") => setPolicyOpen({ preset }), role: context.role,
    openScreen: (screen: "integrations" | "policy") => screen === "policy" ? setPolicyOpen({}) : setIntegrationsOpen(true),
  };

  return <div className="cp" id="cp-root">
    <header className="cp-header">
      <div className="cp-brand"><i />DecisionOps <small>Ops Copilot</small></div>
      <span className="cp-pill">{context.store_name} · demo store</span>
      <div className="cp-spacer" />
      <button className={"cp-pill cp-policy " + context.policy_mode} disabled={context.role !== "approver"}
        title={context.role === "approver" ? "Open the approval policy" : "An approver changes the approval policy"}
        onClick={() => setPolicyOpen({})}>Approval policy: <b>{modeLabel}</b></button>
      {context.integrations && <button className="cp-pill" onClick={() => setIntegrationsOpen(true)}>Integrations</button>}
      <a className="cp-link" href="/customer" target="_blank" rel="noreferrer">Customer view ↗</a>
      {context.trace_url && <a className="cp-link" href={context.trace_url} target="_blank" rel="noreferrer">Trace ↗</a>}
    </header>

    <div className="cp-layout">
      <main className="cp-chat" aria-label="Conversation with the operations agent">
        {!messages.length && <div className="cp-welcome">
          <h1>What should we look at?</h1>
          <p className="cp-muted">The agent investigates and proposes. Nothing changes until you approve the exact proposal and confirm it.</p>
        </div>}
        {messages.map(message => message.role === "you"
          ? <div key={message.id} className="cp-you">{message.text}</div>
          : <div key={message.id} className="cp-agent">
            <div className="cp-avatar" aria-hidden="true">D</div>
            <div className="cp-agent-body">
              {message.pending && <p className="cp-typing" role="status"><span className="cp-dots" aria-hidden="true"><i /><i /><i /></span>{message.pending}…</p>}
              {message.error && <ErrorCard message={message.error} retry={message.retry ? () => void send(message.retry!, message.id) : undefined} />}
              {message.text && <p>{message.text}</p>}
              {message.cards.map((card, index) => <CardView key={card.type + ("case_id" in card ? card.case_id : "") + index} card={card} {...cardProps} />)}
            </div>
          </div>)}
        {followError && <ErrorCard message={followError} retry={() => setFollowAttempt(n => n + 1)} />}
        <div ref={end} />
      </main>

      <aside className="cp-aside" aria-label="Agent activity">
        <h2>Agent activity{activity ? " · " + activity.order : ""}</h2>
        <div className="cp-card">
          {!turnSteps.length && !activity ? <p className="cp-muted">Steps appear here while the agent works.</p> : <>
            <ul className="cp-run">
              {turnSteps.map((step, index) => <RunStep key={"turn" + index} step={step} />)}
              {activity?.steps.map((step, index) => <RunStep key={"case" + index} step={step} />)}
            </ul>
            {activity && <div className="cp-total"><span>Model cost for this case</span>
              <b>{!activity.model_calls ? "no model calls"
                : `${activity.cost_usd} · ${activity.model_calls} call${activity.model_calls === 1 ? "" : "s"}${activity.pending_calls ? ` (${activity.pending_calls} not settled)` : ""}`}</b></div>}
          </>}
        </div>
        <p className="cp-legend">Models read and propose. Only you, or the approval policy you enable, can act.</p>
      </aside>
    </div>

    <div className="cp-composer"><div className="cp-composer-inner">
      {chips.length > 0 && <div className="cp-chips">{chips.map(chip =>
        <button key={chip} className="cp-chip" disabled={working} onClick={() => void send(chip)}>{chip}</button>)}</div>}
      <form className="cp-box" onSubmit={event => { event.preventDefault(); void send(draft); }}>
        <textarea rows={1} aria-label="Message the agent" placeholder="Ask the agent to check, explain or prepare something…"
          value={draft} maxLength={2000} onChange={event => setDraft(event.target.value)}
          onKeyDown={event => { if (event.key === "Enter" && !event.shiftKey) { event.preventDefault(); void send(draft); } }} />
        <button className="cp-send" type="submit" aria-label="Send" disabled={working || !draft.trim()}>↑</button>
      </form>
    </div></div>

    {integrationsOpen && context.integrations && <IntegrationsPanel request={request} onClose={() => setIntegrationsOpen(false)} />}
    {policyOpen && <PolicyPanel request={request} preset={policyOpen.preset} onClose={() => setPolicyOpen(false)}
      onSaved={mode => setContext({ ...context, policy_mode: mode })} />}
  </div>;
}

function RunStep({ step }: { step: Step }) {
  return <li className={step.state}>
    <span className="cp-who">{step.who}</span> {step.what}
    {step.meta && <span className="cp-meta">{step.meta}</span>}
  </li>;
}
