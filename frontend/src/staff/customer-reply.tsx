import { Dialog } from "./dialog";
import { formatCaseItems, type Case } from "./case-data";

export function draftCustomerReply(active: Case, firstName: string) {
  const greeting = firstName ? `Hi ${firstName},` : "Hello,";
  if (active.status === "executed" && active.operation?.status === "verified") {
    return `${greeting} we’ve set aside a replacement for ${formatCaseItems(active.request.items)}. It hasn’t shipped yet.`;
  }
  return `${greeting} thanks for getting in touch about your parcel. We’ll update you here after we’ve checked what happened.`;
}

export function CustomerReplyDialog({ name, message, error, sending, onText, onClose, onSend }: {
  name: string; message: string; error: string; sending: boolean;
  onText: (message: string) => void; onClose: () => void; onSend: () => void;
}) {
  const recipient = name || "customer";
  return <Dialog labelledBy="staff-reply-title" busy={sending} onClose={onClose}>
    <h2 id="staff-reply-title">Reply to {recipient}</h2>
    <p>Suggested from the case · edit freely</p>
    <form onSubmit={event => { event.preventDefault(); if (!sending && message.trim()) onSend(); }}>
      <label>Message to {recipient}
        <textarea value={message} maxLength={1000} rows={6} disabled={sending}
          data-dialog-focus onChange={event => onText(event.target.value)} />
      </label>
      <p className="staff-reply-count">{message.length} / 1000</p>
      {message.trim() && <>
        <p>{name || "The customer"} will see</p>
        <div className="support-reply staff-reply-preview">{message}</div>
      </>}
      {error && <p role="alert">{error}</p>}
      <footer>
        <button type="button" className="quiet" disabled={sending} onClick={onClose}>Cancel</button>
        <button type="submit" className="primary" disabled={sending || !message.trim()}>
          {sending ? "Sending…" : error ? "Retry" : `Send to ${recipient}`}
        </button>
      </footer>
    </form>
  </Dialog>;
}
