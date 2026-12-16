import {OverrideReason, type OverrideCode} from "./override-reason";
import {CarrierClaimPanel, OperationsPanel} from "./recovery";
import { ApprovalPolicyPanel } from "./approval-policy";
import { BatchBoard } from "./batch-board";
import { CustomerReplyDialog, draftCustomerReply } from "./customer-reply";
import { Dialog } from "./dialog";
import { PolicyCitationLink } from "./policy-citation";
import React, { useEffect, useRef, useState } from "react";
import { readChatReply, type ChatUpdate } from "../chat-stream";
import { endDemo, type DemoSession } from "../demo";
import { AssistantToggle } from "../support-chat-widget";
import { DeliveryWorkspace, type ChatReply } from "../delivery-workspace";
import { formatCaseItems, resolutionLabels, resolutionSummary, type Resolution, type Case } from "./case-data";
import { CasePanel, CaseRecommendation } from "./case-panel";
import "./operations.css";

type Order = {
  display_number?: string | null;
  id: string;
  customer_name?: string | null;
  lines: { variant_id: string; quantity: number }[];
  shipments: { id: string }[];
};

type Confirmation = {
  action: "approve" | "reject" | "execute";
  caseId: string;
  generation: number;
  proposalId: string;
  hash: string;
  items: Record<string, number>;
  operationId?: string;
  resolution?: Resolution;
};

class StaffRequestError extends Error {
  constructor(message: string, readonly status: number) {
    super(message);
  }
}

export function StaffWorkspace({ demo }: { demo?: DemoSession }) {
  const demoOpened = useRef(false);
  const topBar = useRef<HTMLElement>(null);
  const staffMain = useRef<HTMLElement>(null);
  const [auth, setAuth] = useState("");
  const [bedrock, setBedrock] = useState(false);
  const [role, setRole] = useState<"staff" | "approver">("staff");
  const [conversationId, setConversationId] = useState("");
  const [staleEvidence, setStaleEvidence] = useState<{caseId:string;generation:number} | null>(null);
  const selectionFlight = useRef(false);
  const caseSelectionFlight = useRef<Promise<void> | null>(null);
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [orders, setOrders] = useState<Order[]>([]);
  const [store, setStore] = useState("");
  const [search, setSearch] = useState("");
  const [chatOpen, setChatOpen] = useState(false);
  const [chatCase, setChatCase] = useState<string | null>(null);
  const [cases, setCases] = useState<Case[]>([]);
  const [selected, setSelected] = useState(() => new URLSearchParams(window.location.hash.slice(1)).get("case") || "");
  const [report, setReport] = useState("");
  const investigationFlight = useRef(false);
  useEffect(() => { window.history.replaceState(null, "", selected ? "#case=" + encodeURIComponent(selected) : window.location.pathname + window.location.search); }, [selected]);
  const [active, setActive] = useState<Case | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [reason, setReason] = useState("");
  const [undoCase, setUndoCase] = useState<string | null>(null);
  const [undoCode, setUndoCode] = useState<OverrideCode>("");
  const [undoNote, setUndoNote] = useState("");
  const [reviewCode, setReviewCode] = useState<OverrideCode>("");
  const [reviewNote, setReviewNote] = useState("");
  const [confirm, setConfirm] = useState<Confirmation | null>(null);
  const [operationsOpen, setOperationsOpen] = useState(false);
  const [claimCase, setClaimCase] = useState<string | null>(null);
  const [policyOpen, setPolicyOpen] = useState(false);
  const [reply, setReply] = useState<{ caseId: string; name: string; message: string; requestId: string; conflictQuestion?: boolean } | null>(null);
  const [replyError, setReplyError] = useState("");
  const [replySending, setReplySending] = useState(false);
  const [replyNotice, setReplyNotice] = useState("");
  const [intakes, setIntakes] = useState<{id: string; message: string; clarification?: string; scope?: {order_number?: string; parcel_number?: number}; case_id?: string}[]>([]);
  const [intakeCursor, setIntakeCursor] = useState<string | null>(null);
  const [hasMoreIntakes, setHasMoreIntakes] = useState(false);
  const intakeBrowsing = useRef(false);
  const intakeAuth = useRef(auth);
  intakeAuth.current = auth;
  async function loadMoreIntakes() {
    if (!intakeCursor) return;
    intakeBrowsing.current = true;
    try {
      const rows = await request<typeof intakes>("/api/intakes?after=" + encodeURIComponent(intakeCursor));
      if (intakeAuth.current !== auth) return;
      setIntakeCursor(rows.at(-1)?.id ?? null);
      setHasMoreIntakes(rows.length === 50);
      setIntakes(previous => [...new Map([...previous, ...rows].map(row => [row.id, row])).values()]);
    } catch (failure) { setError((failure as Error).message); }
  }
  useEffect(() => {
    setIntakes([]);
    setIntakeCursor(null);
    setHasMoreIntakes(false);
    intakeBrowsing.current = false;
    if (!auth) return;
    let active = true;
    const load = () => {
      if (intakeBrowsing.current) return;
      void request<typeof intakes>("/api/intakes").then(
        rows => {
          if (!active || intakeBrowsing.current) return;
          setIntakes(rows);
          setIntakeCursor(rows.at(-1)?.id ?? null);
          setHasMoreIntakes(rows.length === 50);
        },
        () => {},
      );
    };
    load();
    const timer = window.setInterval(load, 15_000);
    return () => { active = false; window.clearInterval(timer); };
  }, [auth]);

  const [batchId, setBatchId] = useState("");
  const [batchVisible, setBatchVisible] = useState(false);
  const [reviewCases, setReviewCases] = useState<string[]>([]);
  const [reviewIndex, setReviewIndex] = useState(0);
  const [batchEscalation, setBatchEscalation] = useState("");


  const [demoData, setDemoData] = useState<{aging: boolean; can_reset: boolean} | null>(null);
  useEffect(() => {
    if (!auth || demo) return;
    let active = true;
    void request<{aging: boolean; can_reset: boolean}>("/api/demo-data").then(
      data => { if (active) setDemoData(data); },
      () => { if (active) setDemoData(null); },
    );
    return () => { active = false; };
  }, [auth]);

  useEffect(() => {
    if (!auth) return;
    function shortcut(event: KeyboardEvent) {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "j") {
        event.preventDefault();
        setChatOpen(value => !value);
      }
    }
    window.addEventListener("keydown", shortcut);
    return () => window.removeEventListener("keydown", shortcut);
  }, [auth]);
  useEffect(() => {
    const header = topBar.current;
    const main = staffMain.current;
    if (!header || !main) return;
    const observer = new ResizeObserver(() => {
      main.style.setProperty("--staff-header-offset", header.getBoundingClientRect().height + 8 + "px");
    });
    observer.observe(header);
    return () => observer.disconnect();
  }, [auth]);

  useEffect(() => {
    if (!reviewCases.length || batchVisible) return;
    function keyboard(event: KeyboardEvent) {
      if (event.defaultPrevented || event.repeat || event.ctrlKey || event.metaKey || event.altKey || busy || confirm || reply || document.querySelector("dialog[open]") ||
          (event.target instanceof HTMLElement && (event.target.isContentEditable || /INPUT|TEXTAREA|SELECT/.test(event.target.tagName)))) return;
      if (event.key === "ArrowRight") {
        event.preventDefault();
        void nextBatchCase();
      } else if (role === "approver" && active?.status === "awaiting_review" && active.id === reviewCases[reviewIndex]) {
        if (event.key.toLowerCase() === "a") {
          event.preventDefault();
          confirmation("approve");
        } else if (event.key.toLowerCase() === "r") {
          event.preventDefault();
          confirmation("reject");
        }
      }
    }
    window.addEventListener("keydown", keyboard);
    return () => window.removeEventListener("keydown", keyboard);
  });

  async function request<T>(
    path: string,
    body?: unknown,
    authorization = auth,
    update?: (event: ChatUpdate) => void,
  ): Promise<T> {
    let response: Response;
    try {
      response = await fetch(path, {
        method: body === undefined ? "GET" : "POST",
        credentials: demo ? "same-origin" : "omit",
        cache: "no-store",
        headers: {
          ...(demo ? {} : { Authorization: authorization }),
          ...(update ? { Accept: "text/event-stream" } : {}),
          "Content-Type": "application/json",
        },
        body: body === undefined ? undefined : JSON.stringify(body),
      });
    } catch {
      throw new Error(
        "We cannot reach the store right now. Try again in a moment. If it continues, ask your manager for help.",
      );
    }
    if (demo && response.status === 401) location.replace("/#expired");
    if (demo && response.status === 429) throw new StaffRequestError("Too many demo requests. Try again shortly.", 429);
    if (response.ok && update) return await readChatReply<T>(response, update);
    if (!response.headers.get("Content-Type")?.includes("application/json"))
      throw new Error("The store is temporarily unavailable. Try again in a moment. If it continues, ask your manager for help.");
    const data = await response.json();
    if (!response.ok)
      throw new StaffRequestError(
        response.status === 503 && data?.detail === "Local assistant unavailable. Check the model and try again."
          ? "The assistant is temporarily unavailable. Try again shortly."
          : response.status === 403 && data?.detail === "Origin is not permitted"
          ? "This address is not enabled for the demo. Use the demo address in the setup instructions."
          : response.status === 401
          ? "Your sign-in details were not accepted. Sign in again or ask your manager for help."
          : response.status === 409
            ? "This case has changed or the action is no longer available. Refresh the case and review the latest information before continuing."
            : response.status === 503
              ? "The store is temporarily unavailable. Try again in a moment. If it continues, ask your manager for help."
              : response.status === 422
                ? "Check the order and quantities, then try again."
                : response.status === 404
                  ? "We could not find that order or case. Refresh the page and try again."
                  : "We could not complete this request. Try again or ask your manager for help.",
        response.status,
      );
    return data as T;
  }
  async function investigateBatch(caseIds: string[]) {
    setBusy(true);
    try {
      const result = await request<{batch_id: string}>("/api/cases/investigate-batch",
        {case_ids: caseIds, request_id: crypto.randomUUID()});
      setBatchId(result.batch_id);
      setBatchVisible(true);
      setReviewCases([]);
    } finally { setBusy(false); }
  }

  async function openBatchCase(caseId: string, action?: "reply" | "escalate") {
    setBatchVisible(false);
    try {
      await selectCase(caseId);
      if (action === "escalate") {
        setBatchEscalation(caseId);
      } else if (action === "reply") {
        const row = await request<Case>("/api/cases/" + encodeURIComponent(caseId));
        const firstName = orders.find(order => order.id === row.request.order_id)?.customer_name?.split(/\s+/)[0] || "";
        openReply(row, firstName);
      }
    } catch (failure) { setError((failure as Error).message); }
  }

  async function reviewBatch(caseIds: string[]) {
    if (!caseIds.length) return;
    setReviewCases(caseIds);
    setReviewIndex(0);
    setBatchVisible(false);
    await selectCase(caseIds[0]);
  }

  async function nextBatchCase() {
    if (busy || confirm) return;
    const index = reviewIndex + 1;
    if (index >= reviewCases.length) {
      setReviewCases([]);
      setBatchVisible(true);
      return;
    }
    setReviewIndex(index);
    await selectCase(reviewCases[index]);
  }

  function openReply(openCase: Case, name: string, conflictQuestion?: string) {
    setReplyError("");
    setReply({caseId: openCase.id, name, message: conflictQuestion ?? draftCustomerReply(openCase, name), requestId: crypto.randomUUID(), conflictQuestion: Boolean(conflictQuestion)});
  }

  async function sendReply() {
    if (!reply || replySending || !reply.message.trim()) return;
    setReplySending(true);
    setReplyError("");
    try {
      await request("/api/cases/" + encodeURIComponent(reply.caseId) + "/customer-messages",
        {message: reply.message, request_id: reply.requestId, conflict_question: reply.conflictQuestion ?? false});
      setReply(null);
      setReplyNotice(reply.name ? "Sent to " + reply.name : "Message sent");
      void refresh().catch(failure => setError((failure as Error).message));
    } catch (failure) {
      setReplyError((failure as Error).message);
    } finally { setReplySending(false); }
  }

  async function resetDemo() {
    if (!window.confirm("Reset the fictional store to its starting data?")) return;
    await perform(async () => {
      const data = await request<{aging: boolean}>("/api/demo-data/reset", {});
      const conversation = await request<{id: string}>("/api/conversations", {});
      setDemoData({aging: data.aging, can_reset: true});
      setSelected("");
      setActive(null);
      setConversationId(conversation.id);
      setChatCase(null);
      setChatOpen(false);
      setBatchId(""); setBatchVisible(false); setReviewCases([]); setBatchEscalation("");
      await refresh("");
    });
  }

  async function refresh(id = selected) {
    const list = await request<Case[]>("/api/cases");
    setCases(list);
    if (id)
      setActive(await request<Case>("/api/cases/" + encodeURIComponent(id)));
  }
  useEffect(() => {
    if (!auth) return;
    let disposed = false;
    const poll = async () => {
      try {
        const list = await request<Case[]>("/api/cases");
        const detail = selected
          ? await request<Case>("/api/cases/" + encodeURIComponent(selected))
          : null;
        if (!disposed) {
          setCases(list);
          if (detail) setActive(detail);
        }
      } catch (e) {
        if (!disposed) setError((e as Error).message);
      }
    };
    void poll();
    const timer = window.setInterval(() => void poll(), 2000);
    return () => {
      disposed = true;
      window.clearInterval(timer);
    };
  }, [auth, selected]);
  async function openWorkspace(authorization: string) {
    setError("");
    setBusy(true);
    try {
      const session = await request<{role?: "staff" | "approver"; store_id?: string; mode?: string}>("/api/session", undefined, authorization);
      const conversation = await request<{id: string}>("/api/conversations", {}, authorization);
      if (selected) {
        try {
          await request("/api/conversations/" + conversation.id + "/select", { case_id: selected }, authorization);
          setChatCase(selected);
        } catch (failure) {
          if (!(failure instanceof StaffRequestError) || failure.status !== 404) throw failure;
          setSelected("");
          setError("That case link is no longer available. Choose a case from the queue.");
        }
      }
      setBedrock(session.mode === "bedrock");
      setRole(session.role || "approver");
      setStore(session.store_id === "demo-store" ? "Maison Paris" : session.store_id || "Store unavailable");
      setConversationId(conversation.id);
      const loaded = await request<Order[]>(
        "/api/orders",
        undefined,
        authorization,
      );
      setOrders(loaded);
      setPassword("");
      setAuth(authorization);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setPassword("");
      setBusy(false);
    }
  }
  function login(event: React.FormEvent) {
    event.preventDefault();
    void openWorkspace("Basic " + btoa(username + ":" + password));
  }
  useEffect(() => {
    if (demo && !demoOpened.current) {
      demoOpened.current = true;
      void openWorkspace("sandbox");
    }
  }, [demo]);

  async function perform(action: () => Promise<unknown>) {
    setBusy(true);
    setError("");
    try {
      await action();
      await refresh();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  async function openCase(orderId: string, shipment: string) {
    const order = orders.find((row) => row.id === orderId);
    if (!order) return;
    setBusy(true);
    setError("");
    try {
      const result = await request<Case>("/api/cases", {
        order_id: order.id,
        shipment_id: shipment,
        items: Object.fromEntries(
          order.lines.map((line) => [line.variant_id, line.quantity]),
        ),
      });
      await request("/api/conversations/" + conversationId + "/select", {case_id: result.id});
      setStaleEvidence(null);
      setSelected(result.id);
      setChatCase(result.id);
      setActive(result);
      await request("/api/cases/" + result.id + "/investigate", {});
      await refresh(result.id);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  async function selectCase(id: string, automatic = false) {
    const earlier = caseSelectionFlight.current;
    if (earlier && automatic) return;
    if (earlier) await earlier.catch(() => {});
    if ((!earlier && (busy || selectionFlight.current)) || confirm || (id === selected && id === active?.id && id === chatCase)) return;
    selectionFlight.current = true;
    const selection = (async () => {
      setBusy(true);
      // The automatic selection of the first case must not wipe a notice already shown (a stale case link).
      if (!automatic) setError("");
      const binding = await request<{selected_case_id: string}>("/api/conversations/" + conversationId + "/select", {case_id: id});
      setStaleEvidence(null);
      setSelected(binding.selected_case_id);
      setChatCase(binding.selected_case_id);
      setActive(null);
      setReport("");
      await refresh(binding.selected_case_id);
    })();
    caseSelectionFlight.current = selection;
    try { await selection; } finally {
      if (caseSelectionFlight.current === selection) {
        caseSelectionFlight.current = null;
        selectionFlight.current = false;
        setBusy(false);
      }
    }
  }
  async function sendMessage(message: string, requestId: string, update?: (event: ChatUpdate) => void): Promise<ChatReply> {
    setBusy(true);
    setError("");
    let refreshing = false;
    try {
      const reply = await request<ChatReply>("/api/conversations/" + conversationId + "/messages", {message, request_id: requestId}, auth, update);
      const id = reply.selected_case_id || "";
      setChatCase(id || null);
      if (id && id !== selected) { setSelected(id); setActive(null); setReport(""); setStaleEvidence(null); }
      if (reply.evidence_current !== undefined) setStaleEvidence(reply.evidence_current === false && typeof reply.case_generation === 'number' ? {caseId:id,generation:reply.case_generation} : null);
      if (id) {
        refreshing = true;
        void refresh(id).catch(failure => setError((failure as Error).message)).finally(() => setBusy(false));
      }
      return reply;
    } finally { if (!refreshing) setBusy(false); }
  }
  async function setAssistantContext(caseId: string | null) {
    if (busy || confirm || selectionFlight.current) return false;
    selectionFlight.current = true;
    setBusy(true);
    try {
      await request("/api/conversations/" + conversationId + "/select", { case_id: caseId });
      setChatCase(caseId);
      return true;
    } finally {
      selectionFlight.current = false;
      setBusy(false);
    }
  }
  async function askAboutCase() {
    if (!selected) return;
    try {
      if (await setAssistantContext(selected)) setChatOpen(true);
    } catch (failure) { setError((failure as Error).message); }
  }
  async function investigateShipment(event?: React.FormEvent) {
    event?.preventDefault();
    if (!active || investigationFlight.current) return;
    investigationFlight.current = true;
    const snapshot = active;
    try {
      await perform(async () => {
        await request("/api/cases/" + snapshot.id + "/shipment-investigation", {
          report: report.trim() || "Staff requested a case check.",
          request_id: crypto.randomUUID(), expected_generation: snapshot.generation,
        });
        setStaleEvidence(null);
      });
    } finally { investigationFlight.current = false; }
  }
  const historicalInvestigation = active?.shipment_investigation?.historical === true;
  const evidenceNeedsRefresh = Boolean(staleEvidence && staleEvidence.caseId === active?.id && staleEvidence.generation === active?.generation) || (!historicalInvestigation && active?.shipment_investigation?.evidence_current === false);
  async function startInvestigation() {
    if (!active || busy || selectionFlight.current) return;
    if (demo || bedrock) {
      await investigateShipment();
      return;
    }
    try {
      if (chatCase !== active.id) {
        selectionFlight.current = true;
        setBusy(true);
        await request("/api/conversations/" + conversationId + "/select", { case_id: active.id });
        setChatCase(active.id);
      }
      await sendMessage("Fix this", crypto.randomUUID());
    } catch (failure) {
      setError((failure as Error).message);
    } finally {
      selectionFlight.current = false;
      setBusy(false);
    }
  }
  function confirmation(action: "approve" | "reject" | "execute") {
    if (!active?.proposal) return;
    setReviewNote("");
    setReviewCode("");
    setConfirm({
      action,
      caseId: active.id,
      generation: active.generation,
      proposalId: active.proposal.id,
      hash: active.proposal.content_hash,
      items: { ...active.request.items },
      operationId: active.approval?.operation_id,
      resolution: active.proposal.document.resolution,
    });
  }
  async function review(
    decision: "approve" | "reject",
    snapshot?: Confirmation,
  ) {
    if (!active?.proposal && !snapshot) return;
    const current = snapshot || {
      caseId: active!.id,
      generation: active!.generation,
      proposalId: active!.proposal!.id,
      hash: active!.proposal!.content_hash,
    };
    await perform(() =>
      request("/api/cases/" + current.caseId + "/review", {
        generation: current.generation,
        proposal_id: current.proposalId,
        content_hash: current.hash,
        decision,
        reason: reviewNote.trim() || undefined,
        override_code: decision === "reject" ? reviewCode : undefined,
      }),
    );
    setConfirm(null);
  }
  async function execute(snapshot: Confirmation) {
    if (!snapshot.operationId) return;
    await perform(() =>
      request("/api/cases/" + snapshot.caseId + "/execute", {
        operation_id: snapshot.operationId,
      }),
    );
    setConfirm(null);
  }
  if (!auth && demo) return <main className="login">
    {error ? <><p role="alert" className="error">{error}</p><button className="primary" onClick={() => void openWorkspace("sandbox")}>Try again</button></> : <p role="status">Opening your store…</p>}
  </main>;
  if (!auth)
    return (
      <main className="login">
        <p className="eyebrow">DecisionOps</p>
        <h1>Staff sign in</h1>
        <form onSubmit={login} className="loginform">
          <label>
            Username
            <input
              autoComplete="username"
              value={username}
              onChange={(event) => setUsername(event.target.value)}
              required
            />
          </label>
          <label>
            Password
            <input
              type="password"
              autoComplete="current-password"
              value={password}
              onChange={(event) => setPassword(event.target.value)}
              required
            />
          </label>
          <button className="primary" disabled={busy}>
            {busy ? "Signing in…" : "Sign in"}
          </button>
        </form>
        {error && (
          <p role="alert" className="error">
            {error}
          </p>
        )}
        <nav aria-label="Application entry points"><a href="/customer">Customer help</a> · <a href="/staff">Staff workspace</a></nav>
        <p className="footnote">Fictional store</p>
      </main>
    );
  const caseCustomer = orders.find(order => order.id === active?.request.order_id)?.customer_name;
  const customer = Object.entries(demo?.customers ?? {}).find(([, name]) => name === caseCustomer)?.[0] ?? demo?.default_customer;
  const customerView = customer ? "/customer?as=" + encodeURIComponent(customer) : "/customer";
  return (
    <>
      <header className="staff-operations-top" ref={topBar}>
        <a className="staff-brand" href="/staff">DecisionOps</a>
        <nav aria-label="Staff navigation">
          {demo ? <a href={customerView} target="_blank" rel="noopener">Open customer view</a> : <a href="/customer">Customer help</a>}
          <button type="button" className="quiet" onClick={() => setOperationsOpen(true)}>Operations</button>
        </nav>
        <div className="staff-toolbar">
          <input type="search" aria-label="Search order, parcel or customer" placeholder="Search order, parcel or customer…"
            value={search} onChange={event => setSearch(event.target.value)} />
          <AssistantToggle id="staff-ask" panelId="staff-support-chat" open={chatOpen} toggle={() => setChatOpen(value => !value)} />
          <details className="staff-user-menu"><summary><small>{role === "approver" ? "Approver" : "Staff"} · {store}</small>{store === "Maison Paris" && <span className="staff-demo-tag">Demo store</span>}</summary>
            {role === "approver" && <button type="button" onClick={() => setPolicyOpen(true)}>Approval policy</button>}
            {demoData?.can_reset && <button type="button" disabled={busy} onClick={() => void resetDemo()}>Reset demo data</button>}
            {demo ? <button type="button" onClick={() => void perform(async () => {
              await endDemo();
              location.assign("/");
            })}>End demo</button> : <button type="button" onClick={() => {
              setPolicyOpen(false); setReply(null); setReplyNotice(""); setBatchId(""); setBatchVisible(false); setReviewCases([]); setBatchEscalation(""); setDemoData(null); setAuth(""); setConversationId(""); setRole("staff");
              setActive(null); setSelected(""); setCases([]); setError(""); setConfirm(null);
              setChatOpen(false); setChatCase(null); setSearch("");
            }}>Sign out</button>}
          </details>
        </div>
      </header>
      <main className="staff-operations" ref={staffMain}>
        {replyNotice && <p role="status">{replyNotice}</p>}
        {!!intakes.length && <details className="card">
          <summary>Customer reports to read ({intakes.length})</summary>
          <ul>{intakes.map(intake => <li key={intake.id}>{intake.scope
            ? <p>{intake.scope.order_number ?? "Order"} · Parcel {intake.scope.parcel_number}</p>
            : <p>Parcel needs to be identified</p>}
            <blockquote>{intake.message}</blockquote>
            {intake.clarification && <p>Customer clarification: {intake.clarification}</p>}
            {intake.case_id && <button type="button" className="quiet" onClick={() => void selectCase(intake.case_id!)}>Open case</button>}</li>)}</ul>
          {hasMoreIntakes && intakeCursor && <button type="button" className="quiet" onClick={() => void loadMoreIntakes()}>Load more reports</button>}
        </details>}
        {demoData?.aging && <p role="status">Carrier updates expire after 24 hours. {demoData.can_reset ? <button type="button" disabled={busy} onClick={() => void resetDemo()}>Reset demo data</button> : "Ask your manager to reset the demo data."}</p>}
        {error && (
          <div role="alert" className="error workspace-error">
            {error}
            <button
              className="quiet"
              onClick={() =>
                void perform(async () => {
                  await refresh();
                })
              }
            >
              Refresh case
            </button>
          </div>
        )}
        {batchId && !batchVisible && <div className="staff-batch-shortcuts">
          <button type="button" className="quiet" disabled={busy || Boolean(confirm)} onClick={() => {
            setReviewCases([]); setBatchVisible(true);
          }}>Back to batch</button>
          {reviewCases.length > 0 && <>
            <span>Review {reviewIndex + 1} of {reviewCases.length}</span>
            <button type="button" className="quiet" disabled={busy || Boolean(confirm)} onClick={() => void nextBatchCase()}>Skip →</button>
          </>}
        </div>}
        <DeliveryWorkspace key={conversationId} conversationId={conversationId} request={request}
          cases={cases} orders={orders} selected={selected} loadedCaseId={active?.id} chatCase={chatCase} chatOpen={chatOpen} search={search}
          investigation={active?.id === chatCase ? active?.shipment_investigation : undefined}
          disabled={busy || Boolean(confirm)} onSelect={selectCase} onMessage={sendMessage} onOpenOrder={openCase}
          onInvestigateBatch={investigateBatch}
          batchBoard={batchId && batchVisible ? <BatchBoard id={batchId} request={request}
            onBack={() => setBatchVisible(false)}
            onOpen={(id, action) => void openBatchCase(id, action)}
            onReview={ids => void reviewBatch(ids)} /> : undefined}
          onClearContext={async () => { await setAssistantContext(null); }} onCloseChat={() => setChatOpen(false)}
          proposal={active?.proposal && active.status === "awaiting_review" && <CaseRecommendation
            compact active={active} busy={busy || Boolean(confirm)} mayApprove={role === "approver"}
            evidenceNeedsRefresh={evidenceNeedsRefresh} onStartInvestigation={() => {}} onCheckOrder={() => {}}
            onApprove={() => confirmation("approve")} onDecline={() => confirmation("reject")} onCreateReplacement={() => {}} />}>
          {caseTag => <CasePanel
            orderDisplayNumber={orders.find(order => order.id === active?.request.order_id)?.display_number}
            onReply={active && orders.some(order => order.id === active.request.order_id && order.customer_name)
              ? question => openReply(active, orders.find(order => order.id === active.request.order_id)?.customer_name?.split(/\s+/)[0] || "", question)
              : undefined}
            requestEscalation={Boolean(active && batchEscalation === active.id)}
            onCloseEscalation={() => setBatchEscalation("")}
            caseTag={caseTag}
            active={active}
            customerName={orders.find(order => order.id === active?.request.order_id)?.customer_name}
            onAsk={() => void askAboutCase()}
            onClaim={active ? () => setClaimCase(active.id) : undefined}
            hasSelection={Boolean(selected)}
            busy={busy}
            mayApprove={role === "approver"}
            evidenceNeedsRefresh={evidenceNeedsRefresh}
            report={report}
            reason={reason}
            onStartInvestigation={() => void startInvestigation()}
            onCheckOrder={id => void perform(() => request("/api/cases/" + id + "/investigate", {}))}
            onApprove={() => confirmation("approve")}
            onDecline={() => confirmation("reject")}
            onCreateReplacement={() => confirmation("execute")}
            onUndoPolicyApproval={() => { setUndoCode(""); setUndoNote(""); setUndoCase(active!.id); }}
            onReadCarrierNote={source_id => perform(() => request("/api/cases/" + active!.id + "/carrier-note-findings", {
              generation: active!.generation, source_id,
            }))}
            publicDemo={Boolean(demo)}
            onListImages={() => request("/api/cases/" + active!.id + "/evidence-images")}
            onImagePreview={image => request("/api/cases/" + active!.id + "/evidence-images/" + encodeURIComponent(image))}
            onAskPhoto={async () => { await request("/api/cases/" + active!.id + "/ask-customer-photo", {}); }}
            onLoadResolutions={() => request("/api/cases/" + active!.id + "/resolution-options")}
            onSelectResolution={(generation, action, override_code, override_note) => perform(() =>
              request("/api/cases/" + active!.id + "/resolution-proposal", { generation, action, override_code, override_note }))}
            onVerifyIssue={(claim_type, photo) => perform(() => request("/api/cases/" + active!.id + "/resolution-verification", {
              generation: active!.generation, claim_type, photo_reference: claim_type === "damaged" ? photo : null,
            }))}
            onReportChange={setReport}
            onSubmitReport={investigateShipment}
            onReasonChange={setReason}
            onEscalate={(id, reason, override_code) => void perform(() => request("/api/cases/" + id + "/escalate", { reason, override_code }))}
          />}
        </DeliveryWorkspace>
      </main>
      {undoCase && <Dialog labelledBy="undo-policy-title" busy={busy} onClose={() => setUndoCase(null)}>
        <h2 id="undo-policy-title">Undo policy approval</h2>
        <p>This cancels the scheduled confirmation and returns the case for review.</p>
        <OverrideReason value={undoCode} onChange={setUndoCode} />
        <label>Note <textarea value={undoNote} onChange={event => setUndoNote(event.target.value)} maxLength={500} /></label>
        <div className="modal-actions">
          <button type="button" className="quiet" disabled={busy} onClick={() => setUndoCase(null)}>Cancel</button>
          <button type="button" className="primary" disabled={busy || !undoCode || (undoCode === "other" && !undoNote.trim())}
            onClick={() => void perform(() => request("/api/cases/" + undoCase + "/policy-undo", {
              override_code: undoCode, override_note: undoNote.trim() || undefined,
            })).then(() => setUndoCase(null))}>Undo approval</button>
        </div>
      </Dialog>}
      {operationsOpen && <OperationsPanel request={request} onClose={() => setOperationsOpen(false)} onSweep={() => refresh()} />}
      {claimCase && <CarrierClaimPanel request={request} caseId={claimCase} onClose={() => setClaimCase(null)} />}
      {policyOpen && role === "approver" && <ApprovalPolicyPanel request={request} onClose={() => setPolicyOpen(false)} />}
      {reply && <CustomerReplyDialog name={reply.name} message={reply.message} error={replyError} sending={replySending}
        onText={message => {
          setReplyError("");
          setReply(previous => previous ? {...previous, message, requestId: crypto.randomUUID()} : null);
        }}
        onClose={() => setReply(null)} onSend={() => void sendReply()} />}
      {confirm && active && (
        <Dialog labelledBy="confirm-title" busy={busy} onClose={() => setConfirm(null)}>
            <h2 id="confirm-title" tabIndex={-1} data-dialog-focus>
              {confirm.action === "reject"
                ? "Reject this proposal?"
                : confirm.action === "approve"
                ? "Approve this " + resolutionLabels[confirm.resolution?.action ?? "replace"] + "?"
                : confirm.resolution && confirm.resolution.action !== "replace"
                  ? "Confirm this " + resolutionLabels[confirm.resolution.action] + "?"
                  : "Create this replacement?"}
            </h2>
            <p>{formatCaseItems(confirm.items)}</p>
            {confirm.resolution && <p>{resolutionSummary(confirm.resolution)}</p>}
            {confirm.caseId === active.id && confirm.generation === active.generation &&
              confirm.hash === active.proposal?.content_hash &&
              (confirm.resolution?.action ?? "replace") === "replace" && active.policy_check &&
              <p><PolicyCitationLink citation={active.policy_check.citation} /></p>}
            {confirm.action === "reject" && <OverrideReason value={reviewCode} onChange={setReviewCode} />}
            {confirm.action !== "execute" && <label>Reason for your decision <textarea
              value={reviewNote} onChange={event => setReviewNote(event.target.value)} maxLength={500} />
            </label>}
            {confirm.action !== "reject" && <p className="muted">
              {confirm.resolution && confirm.resolution.action !== "replace"
                ? confirm.action === "approve"
                  ? "This records your approval. Confirm the action separately to complete it."
                  : "This records the approved action for the items shown above."
                : confirm.action === "approve"
                ? "Approve the items and quantities shown above. You will still need to choose Create replacement to set the items aside."
                : "Create the replacement for these items and set them aside. This does not ship them."}
            </p>}
            <div className="modal-actions">
              <button
                className="quiet"
                disabled={busy}
                onClick={() => setConfirm(null)}
              >
                Cancel
              </button>
              <button
                className="primary"
                disabled={busy || (confirm.action === "reject" && (!reviewCode || (reviewCode === "other" && !reviewNote.trim())))}
                onClick={() =>
                  void (confirm.action === "execute"
                    ? execute(confirm)
                    : review(confirm.action, confirm))
                }
              >
                {confirm.action === "reject" ? "Reject proposal"
                  : confirm.action === "approve"
                  ? "Confirm approval"
                  : "Confirm " + resolutionLabels[confirm.resolution?.action ?? "replace"]}
              </button>
            </div>
        </Dialog>
      )}
    </>
  );
}
