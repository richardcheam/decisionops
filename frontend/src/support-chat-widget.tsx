import React, { useEffect, useRef, type ReactNode } from 'react';
import './support-chat.css';

export function ChatIcon({ send = false }: { send?: boolean }) {
  return send
    ? <svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8"><path d="m21 3-7 18-4-7-7-4 18-7ZM21 3 10 14" strokeLinecap="round" strokeLinejoin="round" /></svg>
    : <svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8"><path d="M20.5 11.5a8.5 8.5 0 0 1-8.5 8.5 9 9 0 0 1-3.5-.7L4 20l.9-4A8.5 8.5 0 1 1 20.5 11.5Z" strokeLinejoin="round" /><path d="M8 11.5h8" strokeLinecap="round" /></svg>;
}

type ChatProps = {
  variant?: 'staff' | 'customer';
  restoreFocus?: () => void;
  open: boolean;
  onOpen?: () => void;
  onClose: () => void;
  conversationId?: string;
  entries: { message: string; reply: string; reference?: string; extra?: ReactNode }[];
  message: string;
  setMessage: (text: string) => void;
  onSend: (event: React.FormEvent) => void;
  busy: boolean;
  typing: boolean;
  context?: string;
  removeContext: () => void;
  suggestions: { label: string; action: () => void }[];
  children?: ReactNode;
};

export function SupportChatWidget(props: ChatProps) {
  const staff = props.variant === 'staff';
  const label = staff ? 'Assistant' : 'Shop support';
  const launcher = useRef<HTMLButtonElement>(null);
  const composer = useRef<HTMLTextAreaElement>(null);
  const transcript = useRef<HTMLDivElement>(null);
  const wasOpen = useRef(false);
  useEffect(() => {
    if (props.open) composer.current?.focus();
    else if (wasOpen.current) {
      if (staff) props.restoreFocus?.();
      else launcher.current?.focus();
    }
    wasOpen.current = props.open;
  }, [props.open]);
  useEffect(() => {
    const log = transcript.current;
    if (log) log.scrollTop = log.scrollHeight;
  }, [props.open, props.entries.length, props.typing]);
  useEffect(() => {
    const input = composer.current;
    if (input) {
      input.style.height = 'auto';
      input.style.height = Math.min(92, input.scrollHeight) + 'px';
    }
  }, [props.open, props.message]);
  useEffect(() => {
    if (!props.open) return;
    const escape = (event: KeyboardEvent) => {
      if (event.key === 'Escape') props.onClose();
    };
    window.addEventListener('keydown', escape);
    return () => window.removeEventListener('keydown', escape);
  }, [props.open, props.onClose]);

  return <div className={staff ? "support-widget staff-support" : "support-widget"}>
    {!staff && <button type="button" className="support-launcher" ref={launcher} aria-label="Open shop support"
      aria-expanded={props.open} aria-controls="support-chat" hidden={props.open} title="Need help?"
      onClick={props.onOpen}><ChatIcon /></button>}
    <aside id={staff ? "staff-support-chat" : "support-chat"} className="support-panel" aria-label={label}
      data-testid={staff ? "staff-conversation" : "customer-conversation"} data-conversation-id={props.conversationId} hidden={!props.open}>
      <header className="support-header">
        <span className="support-avatar"><ChatIcon /></span>
        <div><h2>{label}</h2>{!staff && <span className="support-online">Online</span>}</div>
        {!staff && <button type="button" className="support-minimize" aria-label="Minimize chat" onClick={props.onClose}>−</button>}
        <button type="button" aria-label="Close chat" onClick={props.onClose}>×</button>
      </header>
      {props.context && <div className="support-context">{staff ? props.context : "About order " + props.context}
        {(!staff || props.context !== "Whole workspace") && <button type="button" aria-label={staff ? "Remove case context" : "Remove order context"} onClick={props.removeContext}>×</button>}
      </div>}
      <div className="support-log" ref={transcript} role="log" aria-label="Conversation messages">
        {props.entries.length === 0 && <p className="support-reply">{staff ? "Ask about deliveries or the selected case." : "Hi! How can I help you today?"}</p>}
        {props.entries.map((entry, index) => <React.Fragment key={index}>
          <p className="support-said">{entry.message}</p>
          <p className="support-reply">{entry.reply}{entry.reference && <small>Case reference: {entry.reference}</small>}</p>
          {staff && <small className="staff-chat-sources">Sources · —</small>}
          {entry.extra}
        </React.Fragment>)}
        {props.typing && <p className="support-reply support-typing" role="status">{label} is typing<span aria-hidden="true">…</span></p>}
      </div>
      {props.children && <div className="support-tools">{props.children}</div>}
      {props.suggestions.length > 0 && <div className="support-chips">
        {props.suggestions.map(({ label, action }) => <button type="button" key={label} disabled={props.busy}
          onClick={() => { action(); composer.current?.focus(); }}>{label}</button>)}
      </div>}
      <form className="support-composer" onSubmit={props.onSend}>
        <textarea ref={composer} aria-label={staff ? "Message" : "Your message"} placeholder="Write a message…" rows={1}
          value={props.message} maxLength={2000} onChange={event => props.setMessage(event.target.value)}
          onKeyDown={event => {
            if (event.key !== 'Enter' || event.shiftKey || event.nativeEvent.isComposing) return;
            event.preventDefault();
            event.currentTarget.form?.requestSubmit();
          }} />
        <button aria-label="Send message" type="submit" disabled={props.busy || !props.message.trim()}><ChatIcon send /></button>
      </form>
    </aside>
  </div>;
}
