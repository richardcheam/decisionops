import React, { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from 'react';
import './support-chat.css';

function SendIcon() {
  return <svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8">
    <path d="m21 3-7 18-4-7-7-4 18-7ZM21 3 10 14" strokeLinecap="round" strokeLinejoin="round" />
  </svg>;
}

export function AssistantToggle({ id, panelId, open, toggle, unread = 0 }: {
  id: string; panelId: string; open: boolean; toggle: () => void; unread?: number;
}) {
  return <button className="assistant-toggle" id={id} type="button" aria-controls={panelId} aria-expanded={open} onClick={toggle}>
    <span aria-hidden="true">✦</span> Ask assistant <kbd aria-hidden="true">{/Mac|iPhone|iPad/.test(navigator.platform) ? "⌘" : "Ctrl+"}J</kbd>
    {unread > 0 && <span className="customer-update-count" aria-label={`${unread} unread updates`}>{unread}</span>}
  </button>;
}

type ChatProps = {
  variant?: 'staff' | 'customer';
  restoreFocus?: () => void;
  open: boolean;
  onClose: () => void;
  conversationId?: string;
  entries: { id?: string; message: string; reply?: string; replyLabel?: string; reference?: string; extra?: ReactNode; replyExtra?: ReactNode;
    fresh?: boolean; welcome?: string; retry?: () => void; retryDisabled?: boolean }[];
  message: string;
  setMessage: (text: string) => void;
  onSend: (event: React.FormEvent) => void;
  busy: boolean;
  pendingRequestId?: string;
  waitingForReply?: boolean;
  progress?: string;
  partialReply?: string;
  context?: string;
  removeContext: () => void;
  suggestions: { label: string; action: () => void }[];
  children?: ReactNode;
};

function revealWords(text: string) {
  const parts = text.split(/(\s+)/);
  const interval = Math.min(20, 950 / Math.ceil(parts.length / 2));
  return parts.map((part, index) => index % 2 ? part : <span className="support-word" key={index}
    style={{ animationDelay: Math.floor(index / 2) * interval + 'ms' }}>{part}</span>);
}

function WorkingBubble({ label, progress }: { label: string; progress: string }) {
  const [previous, setPrevious] = useState("");
  const lastStage = useRef(progress);
  useLayoutEffect(() => {
    if (lastStage.current === progress) return;
    setPrevious(lastStage.current);
    lastStage.current = progress;
    const timer = window.setTimeout(() => setPrevious(""), 150);
    return () => window.clearTimeout(timer);
  }, [progress]);

  return <div className="support-reply support-working" role="status">
    <span className="support-sr">{label} is working{progress ? ": " + progress : ""}</span>
    <span className="support-dots" aria-hidden="true"><i /><i /><i /></span>
    {progress && <span className="support-stage" aria-hidden="true">
      {previous && <span className="support-stage-out">{previous}</span>}
      <span key={progress} className="support-stage-in"><span className="support-shimmer">{progress}</span></span>
    </span>}
  </div>;
}

function CaseReference({ reference }: { reference: string }) {
  const [notice, setNotice] = useState("");
  const short = reference.replace(/^CASE-/i, "").slice(0, 8).toUpperCase();
  async function copy() {
    try {
      await navigator.clipboard.writeText(reference);
      setNotice("Copied");
    } catch {
      setNotice("Could not copy");
    }
  }
  return <div className="support-case-reference">
    <button type="button" aria-label={`Copy case reference ${short}`} onClick={() => void copy()}>
      Case {short} <span aria-hidden="true">⧉</span>
    </button>
    <span role="status">{notice}</span>
  </div>;
}

function replyText(text: string, reference?: string) {
  return reference ? text.replace(`Your case reference is ${reference}. `, "").replaceAll(reference, "this case") : text;
}

export function SupportChatWidget(props: ChatProps) {
  const staff = props.variant === 'staff';
  const label = staff ? 'Assistant' : 'Shop support';
  const composer = useRef<HTMLTextAreaElement>(null);
  const transcript = useRef<HTMLDivElement>(null);
  const wasOpen = useRef(false);
  const nearBottom = useRef(true);
  const [newMessage, setNewMessage] = useState(false);
  const [visibleTyping, setVisibleTyping] = useState<string | null>(null);
  const pendingId = props.pendingRequestId;
  const progress = props.progress?.replace(/(?:…|\.{3})\s*$/, "").trim() ?? "";
  const typing = Boolean(pendingId && !props.partialReply && (progress || pendingId === visibleTyping));
  const replyCount = props.entries.filter(entry => entry.reply).length;
  const seen = useRef({ id: props.conversationId, count: replyCount });

  useEffect(() => {
    if (!pendingId) return;
    const timer = window.setTimeout(() => setVisibleTyping(pendingId), 300);
    return () => { window.clearTimeout(timer); setVisibleTyping(null); };
  }, [pendingId]);
  useEffect(() => {
    if (props.open) composer.current?.focus({ preventScroll: true });
    else if (wasOpen.current) props.restoreFocus?.();
    wasOpen.current = props.open;
  }, [props.open]);
  useLayoutEffect(() => {
    const log = transcript.current;
    if (seen.current.id !== props.conversationId) {
      nearBottom.current = true;
      setNewMessage(false);
      seen.current = { id: props.conversationId, count: replyCount };
    }
    if (!props.open || !log) return;
    if (nearBottom.current) log.scrollTop = log.scrollHeight;
    else if (replyCount > seen.current.count) setNewMessage(true);
    seen.current.count = replyCount;
  }, [props.open, props.conversationId, props.entries.length, replyCount, typing, props.progress, props.partialReply]);

  function jumpToLatest() {
    const log = transcript.current;
    if (log) log.scrollTop = log.scrollHeight;
    nearBottom.current = true;
    setNewMessage(false);
  }
  useLayoutEffect(() => {
    const input = composer.current;
    if (!props.open || !input) return;
    function fitInput(field: HTMLTextAreaElement) {
      field.style.height = '';
      const oneLine = field.clientHeight;
      const contentHeight = field.scrollHeight;
      field.style.height = contentHeight + 'px';
      field.form?.toggleAttribute('data-multiline', contentHeight > oneLine);
    }
    fitInput(input);
    let width = input.clientWidth;
    const resize = new ResizeObserver(() => {
      if (input.clientWidth === width) return;
      width = input.clientWidth;
      fitInput(input);
    });
    resize.observe(input);
    return () => resize.disconnect();
  }, [props.open, props.message]);
  useEffect(() => {
    if (!props.open) return;
    const escape = (event: KeyboardEvent) => {
      if (event.key === 'Escape') props.onClose();
    };
    window.addEventListener('keydown', escape);
    return () => window.removeEventListener('keydown', escape);
  }, [props.open, props.onClose]);

  function submit(event: React.FormEvent) {
    if (props.busy || !props.message.trim()) {
      event.preventDefault();
      return;
    }
    props.onSend(event);
    composer.current?.focus({ preventScroll: true });
  }

  return <div className={staff ? "support-widget assistant-panel staff-support" : "support-widget assistant-panel account-support"} hidden={!props.open}>
    <aside id={staff ? "staff-support-chat" : "support-chat"} className="support-panel" aria-label={label}
      data-testid={staff ? "staff-conversation" : "customer-conversation"} data-conversation-id={props.conversationId} hidden={!props.open}>
      <header className="support-header">
        <span className="support-avatar" aria-hidden="true" />
        <div><h2>{label}</h2></div>
        <button type="button" aria-label="Close chat" onClick={props.onClose}>×</button>
      </header>
      {props.context && <div className="support-context">{staff ? props.context : "About order " + props.context}
        {(!staff || props.context !== "Whole workspace") && <button type="button" aria-label={staff ? "Remove case context" : "Remove order context"} onClick={props.removeContext}>×</button>}
      </div>}
      <div className="support-log" ref={transcript} onScroll={event => {
          const log = event.currentTarget;
          nearBottom.current = log.scrollHeight - log.scrollTop - log.clientHeight < 48;
          if (nearBottom.current) setNewMessage(false);
        }}>
        <div className="support-history" role="log" aria-label="Conversation messages" aria-relevant="additions">
          {props.entries.length === 0 && <p className="support-reply">{staff ? "Ask about deliveries or the selected case." : "Hi! How can I help you today?"}</p>}
          {props.entries.map((entry, index) => <React.Fragment key={entry.id ?? index}>
            <p className={"support-said" + (entry.fresh ? " support-new" : "")}>{entry.message}</p>
            {entry.retry && <button type="button" className="support-retry" disabled={props.busy || entry.retryDisabled}
              title={entry.retryDisabled ? "Select the original order and parcel to retry" : undefined}
              onClick={() => { entry.retry?.(); composer.current?.focus({ preventScroll: true }); }}>Not sent · Retry</button>}
            {entry.reply && <div className={"support-reply" + (entry.fresh ? " support-new" : "")}>
              {entry.replyLabel && <strong>{entry.replyLabel}<br /></strong>}
              {entry.welcome && <>{entry.welcome}{' '}</>}{entry.fresh && !entry.welcome ? revealWords(replyText(entry.reply, entry.reference)) : replyText(entry.reply, entry.reference)}
              {entry.reference && <CaseReference reference={entry.reference} />}
              {entry.replyExtra}
            </div>}
            {entry.extra}
          </React.Fragment>)}
        </div>
        {typing && <WorkingBubble label={label} progress={progress} />}
        {props.partialReply && <p className="support-reply" aria-live="off">{props.partialReply}<span className="support-caret" aria-hidden="true" /></p>}
      </div>
      {newMessage && <button type="button" className="support-jump" onClick={jumpToLatest}>New message ↓</button>}
      {props.children && <div className="support-tools">{props.children}</div>}
      {props.suggestions.length > 0 && <div className="support-chips">
        {props.suggestions.map(({ label, action }) => <button type="button" key={label} disabled={props.busy}
          onClick={() => { action(); composer.current?.focus({ preventScroll: true }); }}>{label}</button>)}
      </div>}
      <form className="support-composer" onSubmit={submit}>
        <textarea ref={composer} aria-label={staff ? "Message" : "Your message"} placeholder="Write a message…" rows={1}
          value={props.message} maxLength={2000} onChange={event => props.setMessage(event.target.value)}
          onKeyDown={event => {
            if (event.key !== 'Enter' || event.shiftKey || event.nativeEvent.isComposing) return;
            event.preventDefault();
            event.currentTarget.form?.requestSubmit();
          }} />
        <span title={props.waitingForReply ? "Wait for the reply…" : undefined}>
          <button aria-label="Send message" type="submit" disabled={props.busy || !props.message.trim()}><SendIcon /></button>
        </span>
      </form>
    </aside>
  </div>;
}
