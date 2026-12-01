import { useEffect, useRef, useState } from "react";
import { formatCaseTime } from "./case-data";

export type BatchRow = {
  case_id: string; number: string; customer?: string; problem: string; note: string;
  state: "queued" | "running" | "ready" | "manager" | "waiting" | "failed" | "created" | "skipped";
  stage?: string; skip?: string; draft?: string; elapsed_seconds?: number | null;
};
type Batch = { started_at: string; rows: BatchRow[] };
type Draft = { text: string; selected: boolean; requestId: string; sent?: boolean; error?: string };

const labels = {
  queued: "Queued", running: "Running", ready: "Ready", manager: "Needs a manager", waiting: "Waiting",
  failed: "Failed", created: "Created", skipped: "Skipped",
};

export function BatchBoard({ id, request, onBack, onOpen, onReview }: {
  id: string;
  request: <T>(path: string, body?: unknown) => Promise<T>;
  onBack: () => void;
  onOpen: (caseId: string, action?: "reply" | "escalate") => void;
  onReview: (caseIds: string[]) => void;
}) {
  const requestRef = useRef(request);
  requestRef.current = request;
  const [batch, setBatch] = useState<Batch | null>(null);
  const [error, setError] = useState("");
  const [drafts, setDrafts] = useState<Record<string, Draft> | null>(null);
  const [sending, setSending] = useState(false);

  useEffect(() => {
    let disposed = false;
    let inFlight = false;
    async function poll() {
      if (inFlight) return;
      inFlight = true;
      try {
        const data = await requestRef.current<Batch>("/api/investigation-batches/" + encodeURIComponent(id));
        if (!disposed) {
          setBatch(data); setError("");
        }
      } catch (failure) {
        if (!disposed) setError((failure as Error).message);
      } finally { inFlight = false; }
    }
    void poll();
    const timer = window.setInterval(() => void poll(), 1500);
    return () => { disposed = true; window.clearInterval(timer); };
  }, [id]);

  const rows = batch?.rows ?? [];
  const completed = rows.filter(row => row.state !== "running" && row.state !== "queued").length;
  const ready = rows.filter(row => row.state === "ready");
  const updates = rows.filter(row => row.draft);
  function openDrafts() {
    setDrafts(Object.fromEntries(updates.map(row => [row.case_id, {
      text: row.draft!, selected: true, requestId: crypto.randomUUID(),
    }])));
  }

  async function sendSelected() {
    if (!drafts || sending) return;
    setSending(true);
    try {
      for (const [caseId, draft] of Object.entries(drafts)) {
        if (!draft.selected || draft.sent || !draft.text.trim()) continue;
        let error = "";
        try {
          await request("/api/cases/" + encodeURIComponent(caseId) + "/customer-messages",
            {message: draft.text.trim(), request_id: draft.requestId});
        } catch (failure) { error = (failure as Error).message; }
        setDrafts(previous => previous && ({...previous, [caseId]: {...draft, error, sent: !error}}));
      }
    } finally { setSending(false); }
  }

  return <section className="card staff-batch-board" aria-label="Batch investigation">
    <button type="button" className="quiet" onClick={onBack} disabled={sending}>Back to queue</button>
    <h2>{batch ? `Investigating ${rows.length} cases · started ${formatCaseTime(batch.started_at)}` : "Opening the batch…"}</h2>
    {error && <p role="alert">{error}</p>}
    {batch && <>
      <progress aria-label="Batch progress" max={rows.length || 1} value={completed} />
      <p role="status">{completed} of {rows.length} checks finished</p>
      <div className="staff-batch-outcomes">
        {Object.entries(labels).map(([state, label]) => {
          const count = rows.filter(row => row.state === state).length;
          return count > 0 && <span key={state}>{count} {label.toLowerCase()}</span>;
        })}
      </div>
      {ready.length > 0 && <button type="button" onClick={() => onReview(ready.map(row => row.case_id))}>
        Review {ready.length} ready</button>}
      <ul className="staff-batch-rows">
        {rows.map(row => <li key={row.case_id}>
          <div><strong>{[row.number, row.customer, row.problem].filter(Boolean).join(" · ")}</strong>
            <p>{row.skip ?? row.note}</p></div>
          <button type="button" className="quiet" onClick={() => row.state === "ready" ? onReview([row.case_id]) :
            onOpen(row.case_id, row.state === "manager" && row.stage !== "escalated" ? "escalate" :
              row.draft && row.state !== "manager" ? "reply" : undefined)}>
            {row.state === "ready" ? "Review" : row.state === "manager" && row.stage !== "escalated" ? "Escalate"
              : row.draft && row.state !== "manager" ? "Send update" : "Open"}
          </button>
        </li>)}
      </ul>
      {completed === rows.length && !drafts && updates.length > 0 &&
        <button type="button" onClick={openDrafts}>{updates.length} customer updates drafted · Review and send</button>}
      {drafts && <div className="staff-batch-drafts">
        <h3>Review customer updates</h3>
        {rows.filter(row => drafts[row.case_id]).map(row => {
          const draft = drafts[row.case_id];
          const update = (patch: Partial<Draft>) => setDrafts({...drafts, [row.case_id]: {...draft, ...patch}});
          return <div key={row.case_id}>
            <label><input type="checkbox" checked={draft.selected && !draft.sent}
              disabled={sending || draft.sent} onChange={event => update({selected: event.target.checked})} />
              {[row.number, row.customer].filter(Boolean).join(" · ")}{draft.sent && " · Sent"}
            </label>
            <textarea aria-label={`Update for ${row.number}`} value={draft.text} maxLength={1000} rows={3}
              disabled={sending || draft.sent} onChange={event => update({text: event.target.value,
                requestId: crypto.randomUUID(), error: undefined})} />
            {draft.error && <p role="alert">{draft.error}</p>}
          </div>;
        })}
        <button type="button" disabled={sending || !Object.values(drafts).some(draft => !draft.sent && draft.selected && draft.text.trim())}
          onClick={() => void sendSelected()}>{sending ? "Sending…" : "Send selected"}</button>
      </div>}
    </>}
  </section>;
}
