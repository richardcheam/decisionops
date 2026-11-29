import React, { useEffect, useRef, useState } from 'react';
import './customer.css';
import { orderNumber, orderDetails, currency, customerOrderReferences, internalOrderReferences, type AccountOrderLine } from './customer-account-data';
import { readChatReply, type ChatUpdate } from './chat-stream';
import { ParcelTracker, parcelPresentation, type ParcelTracking } from './parcel-tracker';
import { AssistantToggle, SupportChatWidget } from './support-chat-widget';
import { returnCustomerUpdate, returnItemName, returnReason, returnStatusLabels, returnStatusTone, type ReturnCase, type ReturnEligibility } from './return-data';

type CustomerSession = { customer_id: string; display_name: string; store_id: string; role: 'customer' };
type Parcel = ParcelTracking;
type CustomerOrder = { id: string; parcels: Parcel[]; lines?: AccountOrderLine[] };
type CustomerReply = { intent: string; text: string; shipment_id?: string; status?: string; case_id?: string; parcels?: Parcel[]; return_order_id?: string };
type CaseUpdate = { case_id: string; order_id: string; shipment_id: string; status: string; text: string; replacement_created: boolean; shipped: boolean };
type CustomerConversation = {
  id: string;
  selected_order_id: string | null;
  selected_shipment_id: string | null;
  messages: { message: string; response: CustomerReply }[];
  cases: CaseUpdate[];
  returns?: ReturnCase[];
};

type DraftTurn = { id: string; message: string; text: string; conversationId: string; orderId: string | null; shipmentId: string | null; historyLength: number };

const accountTabs = { orders: 'My orders', returns: 'Returns & refunds', cases: 'My cases', account: 'Account details' };
type AccountTab = keyof typeof accountTabs;

function statusOf(order: CustomerOrder) {
  if (order.id === 'RETURN-EXPIRED') return { label: 'Return window closed', tone: 'warning' };
  const statuses = order.parcels.map(parcel => parcel.status);
  if (statuses.length && statuses.every(status => status === 'delivered')) return { label: 'Delivered', tone: 'ok' };
  if (statuses.some(status => status === 'lost')) return { label: 'Needs attention', tone: 'urgent' };
  if (statuses.some(status => status === 'unknown')) return { label: 'Tracking needs review', tone: 'warning' };
  if (statuses.some(status => status === 'in_transit' || status === 'shipped')) return { label: 'Shipped', tone: 'neutral' };
  return { label: 'Processing', tone: 'neutral' };
}

class CustomerRequestError extends Error {
  constructor(message: string, readonly status: number) { super(message); }
}

/** Authentication and ownership are resolved by the server; this component only presents its allowlisted customer views. */
export function CustomerPortal() {
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [auth, setAuth] = useState<string | null>(null);
  const [session, setSession] = useState<CustomerSession | null>(null);
  const [orders, setOrders] = useState<CustomerOrder[]>([]);
  const [conversation, setConversation] = useState<CustomerConversation | null>(null);
  const [message, setMessage] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [returnCheck, setReturnCheck] = useState<{ result: ReturnEligibility; item: string | null } | null>(null);
  const currentLogin = useRef(0);
  const [tab, setTab] = useState<AccountTab>('orders');
  const [detailId, setDetailId] = useState<string | null>(null);
  const [chatOpen, setChatOpen] = useState(false);
  const [contextId, setContextId] = useState<string | null>(null);
  const [detached, setDetached] = useState(false);
  const [pending, setPending] = useState<DraftTurn | null>(null);
  const [failed, setFailed] = useState<DraftTurn[]>([]);
  const [freshReply, setFreshReply] = useState<{ conversationId: string; index: number; message: string } | null>(null);
  const [progress, setProgress] = useState('');
  const [partial, setPartial] = useState('');
  const [welcomes, setWelcomes] = useState<Record<string, string>>({});
  const sendFlight = useRef<string | null>(null);

  async function request<T>(path: string, credentials: string, body?: object, timeout = 10_000, update?: (event: ChatUpdate) => void): Promise<T> {
    const controller = new AbortController();
    const timer = window.setTimeout(() => controller.abort(), timeout);
    try {
      const response = await fetch('/customer-api' + path, {
        method: body === undefined ? 'GET' : 'POST',
        headers: { Authorization: credentials, ...(update ? { Accept: 'text/event-stream' } : {}), ...(body === undefined ? {} : { 'Content-Type': 'application/json' }) },
        ...(body === undefined ? {} : { body: JSON.stringify(body) }),
        signal: controller.signal,
        cache: 'no-store',
      });
      if (!response.ok) {
        if (response.status === 401) throw new CustomerRequestError('Please check your customer username and password.', response.status);
        if (response.status === 404) throw new CustomerRequestError('That order or conversation is not available to this account.', response.status);
        if (response.status === 403 || response.status === 503) {
          const body = await response.json().catch(() => null);
          if (body?.detail === 'Local assistant unavailable. Check the model and try again.') {
            throw new CustomerRequestError(body.detail, response.status);
          }
          if (body?.detail === 'Origin is not permitted') {
            throw new CustomerRequestError('This address is not enabled for the demo. Use the demo address in the setup instructions.', response.status);
          }
        }
        throw new CustomerRequestError('We could not finish that request. Please try again.', response.status);
      }
      return update ? await readChatReply<T>(response, update) : await response.json() as T;
    } finally { window.clearTimeout(timer); }
  }

  async function signIn(event: React.FormEvent) {
    event.preventDefault();
    const login = ++currentLogin.current;
    setBusy(true); setError('');
    try {
      // UTF-8 encoding keeps non-ASCII credentials from crashing the form.
      const bytes = new TextEncoder().encode(username + ':' + password);
      const credentials = 'Basic ' + btoa(Array.from(bytes, value => String.fromCharCode(value)).join(''));
      const customer = await request<CustomerSession>('/session', credentials);
      const owned = await request<CustomerOrder[]>('/orders', credentials);
      const key = 'decisionops-customer:' + customer.customer_id + ':conversation';
      let saved: CustomerConversation | null = null;
      const identity = localStorage.getItem(key);
      if (identity) {
        try { saved = await request<CustomerConversation>('/conversations/' + encodeURIComponent(identity), credentials); }
        catch (failure) {
          // Only a confirmed missing/foreign conversation permits a fresh thread.
          // A transient outage must preserve the original conversation for retry.
          if (failure instanceof CustomerRequestError && failure.status === 404) localStorage.removeItem(key);
          else throw failure;
        }
      }
      if (!saved) saved = await request<CustomerConversation>('/conversations', credentials, {});
      if (login !== currentLogin.current) return;
      localStorage.setItem(key, saved.id);
      setAuth(credentials); setSession(customer); setOrders(owned); setConversation(saved); setPassword('');
      setContextId(saved.selected_order_id);
    } catch (failure) {
      if (login === currentLogin.current) setError(failure instanceof Error ? failure.message : 'Sign-in failed.');
    } finally { if (login === currentLogin.current) setBusy(false); }
  }

  useEffect(() => {
    if (!auth || !conversation || busy) return;
    let cancelled = false;
    const identity = conversation.id;
    let refreshing = false;
    const refresh = async () => {
      if (refreshing) return;
      refreshing = true;
      try {
        const next = await request<CustomerConversation>('/conversations/' + encodeURIComponent(identity), auth);
        if (!cancelled) setConversation(next);
      } catch {
        if (!cancelled) setError('Updates are temporarily unavailable. Your conversation is saved; please try again shortly.');
      } finally { refreshing = false; }
    };
    const timer = window.setInterval(() => void refresh(), 2_000);
    return () => { cancelled = true; window.clearInterval(timer); };
  }, [auth, conversation?.id, busy]);

  useEffect(() => {
    if (!freshReply) return;
    const timer = window.setTimeout(() => setFreshReply(null), 1_000);
    return () => window.clearTimeout(timer);
  }, [freshReply]);

  async function select(order: CustomerOrder, parcel: string | null) {
    if (!auth || !conversation || busy) return;
    const login = currentLogin.current;
    setBusy(true); setError(''); setReturnCheck(null);
    try {
      const next = await request<CustomerConversation>('/conversations/' + conversation.id + '/select', auth,
        { order_id: order.id, shipment_id: parcel });
      if (login === currentLogin.current) setConversation(next);
    } catch (failure) { if (login === currentLogin.current) setError(failure instanceof Error ? failure.message : 'Selection failed.'); }
    finally { if (login === currentLogin.current) setBusy(false); }
  }

  function send(event: React.FormEvent) {
    event.preventDefault();
    const draft = message.trim();
    if (!auth || !conversation || busy || sendFlight.current || needsAttachment || !draft) return;
    const text = internalOrderReferences(draft);
    if (text === null) {
      setError('That order number is not available. Check the number in My orders.');
      return;
    }
    setMessage('');
    void sendTurn({
      id: crypto.randomUUID(), message: draft, text, conversationId: conversation.id,
      orderId: conversation.selected_order_id, shipmentId: conversation.selected_shipment_id, historyLength: conversation.messages.length,
    });
  }

  function canRetry(turn: DraftTurn) {
    return !needsAttachment && conversation?.id === turn.conversationId &&
      conversation.selected_order_id === turn.orderId && conversation.selected_shipment_id === turn.shipmentId;
  }

  async function sendTurn(turn: DraftTurn) {
    if (!auth || !conversation || busy || sendFlight.current || !canRetry(turn)) return;
    const login = currentLogin.current;
    const path = '/conversations/' + encodeURIComponent(turn.conversationId);
    sendFlight.current = turn.id;
    setPending(turn); setPartial(''); setProgress('');
    setFailed(previous => previous.filter(row => row.id !== turn.id));
    setBusy(true); setError(''); setReturnCheck(null);
    let sent = false;
    let welcome = '';
    try {
      const reply = await request<CustomerReply>(path + '/messages', auth,
        { message: turn.text, request_id: turn.id }, 30_000, event => {
          if (sendFlight.current !== turn.id) return;
          if (event.kind === 'progress') setProgress(event.text);
          else if (event.kind === 'text') setPartial(text => text + event.text);
          else welcome = event.text;
        });
      if (login !== currentLogin.current) return;
      sent = true;
      setPending(previous => previous?.id === turn.id ? null : previous);
      const recorded = conversation.messages[turn.historyLength];
      if (recorded?.message !== turn.text || recorded.response.text !== reply.text ||
          recorded.response.intent !== reply.intent || recorded.response.case_id !== reply.case_id) {
        if (welcome) setWelcomes(previous => ({ ...previous, [turn.conversationId + ':' + conversation.messages.length]: welcome }));
        setFreshReply({ conversationId: turn.conversationId, index: conversation.messages.length, message: turn.text });
        setConversation({ ...conversation, messages: [...conversation.messages, { message: turn.text, response: reply }] });
      }

      // The reply is already visible. Refresh case and order details separately.
      const next = await request<CustomerConversation>(path, auth);
      if (login !== currentLogin.current) return;
      setConversation(next);
      setContextId(next.selected_order_id);
      if (reply.intent === 'returns_help' && reply.return_order_id) {
        await loadReturnEligibility(reply.return_order_id, null, auth, login);
      }
    } catch {
      if (login !== currentLogin.current) return;
      if (sent) setError('Your message was sent. We could not refresh the details. Please try again shortly.');
      else setFailed(previous => [...previous, turn]);
    } finally {
      if (sendFlight.current === turn.id) {
        sendFlight.current = null;
        setPending(previous => previous?.id === turn.id ? null : previous);
        setBusy(false); setProgress(''); setPartial('');
      }
    }
  }

  async function loadReturnEligibility(orderId: string, variantId: string | null, credentials: string, login: number) {
    const params = new URLSearchParams({ order_id: orderId });
    if (variantId) params.set('variant_id', variantId);
    const result = await request<ReturnEligibility>('/returns/eligibility?' + params, credentials);
    const item = variantId ?? (result.items.length === 1 ? result.items[0].variant_id : null);
    if (login === currentLogin.current) {
      setReturnCheck(previous => ({
        item,
        result: variantId && previous?.result.order_id === orderId
          ? { ...result, items: previous.result.items }
          : result,
      }));
    }
  }

  async function checkReturn(orderId: string, variantId: string | null = null) {
    if (!auth || busy) return;
    const login = currentLogin.current;
    setBusy(true); setError('');
    try {
      await loadReturnEligibility(orderId, variantId, auth, login);
    } catch (failure) {
      if (login === currentLogin.current) setError(failure instanceof Error ? failure.message : 'Eligibility check failed.');
    } finally { if (login === currentLogin.current) setBusy(false); }
  }

  async function startReturn(orderId: string, item: string) {
    if (!auth || !session || !conversation || busy) return;
    const login = currentLogin.current;
    setBusy(true); setError(''); setNotice('');
    try {
      const path = '/conversations/' + encodeURIComponent(conversation.id);
      const saved = await request<ReturnCase>(path + '/returns', auth, { order_id: orderId, variant_id: item });
      if (login !== currentLogin.current) return;
      const original = saved.conversation_id ?? conversation.id;
      const next = await request<CustomerConversation>('/conversations/' + encodeURIComponent(original), auth);
      if (login === currentLogin.current) {
        if (original !== conversation.id) {
          localStorage.setItem('decisionops-customer:' + session.customer_id + ':conversation', original);
          setNotice('Opened the original conversation for this return.');
        }
        setConversation(next);
        setReturnCheck(null);
      }
    } catch (failure) {
      if (login === currentLogin.current) setError(failure instanceof Error ? failure.message : 'Return request failed.');
    } finally { if (login === currentLogin.current) setBusy(false); }
  }

  function signOut() {
    ++currentLogin.current;
    setAuth(null); setSession(null); setConversation(null); setOrders([]); setReturnCheck(null); setMessage(''); setPassword(''); setError(''); setNotice(''); setBusy(false);
    setTab('orders'); setDetailId(null); setChatOpen(false); setContextId(null); setDetached(false);
    sendFlight.current = null; setPending(null); setFailed([]); setFreshReply(null); setWelcomes({}); setPartial(''); setProgress('');
  }


  const detail = orders.find(order => order.id === detailId);
  const selected = orders.find(order => order.id === contextId);
  const splitPending = selected && selected.parcels.length > 1 && !conversation?.selected_shipment_id;
  const detailData = detail && orderDetails(detail.id, detail.lines);
  const returnOrders = orders.filter(order => order.id === 'RETURN' || order.id === 'RETURN-EXPIRED');
  const needsAttachment = Boolean(detached && conversation?.selected_order_id) ||
    Boolean(contextId && conversation?.selected_order_id !== contextId);

  function openSupport(order?: CustomerOrder, draft?: string, shipment?: string) {
    setChatOpen(true);
    if (draft !== undefined) setMessage(draft);
    if (!order) return;
    setContextId(order.id);
    setDetached(false);
    if (conversation?.selected_order_id !== order.id || (shipment && conversation.selected_shipment_id !== shipment)) {
      void select(order, shipment ?? (order.parcels.length === 1 ? order.parcels[0].shipment_id : null));
    }
  }

  function removeContext() {
    setContextId(null);
    setDetached(true);
    setReturnCheck(null);
  }

  function openOrder(order: CustomerOrder) {
    setTab('orders');
    setDetailId(order.id);
    if (chatOpen && !busy) openSupport(order);
  }

  function trackingAction(order: CustomerOrder, parcel: ParcelTracking) {
    const view = parcelPresentation(parcel);
    const hasCase = conversation?.cases.some(update => update.shipment_id === parcel.shipment_id);
    if (view.tone === 'lost' && hasCase) {
      return { label: 'See case', run: () => { setTab('cases'); setChatOpen(false); } };
    }
    const label = view.tone === 'lost' || view.tone === 'warning' || view.tone === 'unknown' ? 'Get help' : 'Track parcel';
    return { label, disabled: busy, run: () => openSupport(order, 'What is my delivery status?', parcel.shipment_id) };
  }

  function trackingReply(reply: CustomerReply) {
    if (reply.intent !== 'delivery_status' || !reply.shipment_id || !reply.status) return;
    const order = orders.find(row => row.parcels.some(parcel => parcel.shipment_id === reply.shipment_id));
    const parcel = order?.parcels.find(parcel => parcel.shipment_id === reply.shipment_id);
    if (!order || !parcel) return;
    // A saved chat answer uses its recorded status, not today's carrier result.
    return <ParcelTracker parcel={{ shipment_id: parcel.shipment_id, promised_at: parcel.promised_at, status: reply.status }}
      size="compact" action={{ label: 'Track parcel', run: () => {
        setTab('orders'); setDetailId(order.id); setChatOpen(false);
        requestAnimationFrame(() => document.getElementById('order-detail-title')?.focus());
      } }} />;
  }

  function toggleAssistant() {
    if (chatOpen) {
      setChatOpen(false);
      setFreshReply(null);
    } else {
      openSupport(tab === 'orders' && !detached ? detail : undefined);
    }
  }

  useEffect(() => {
    if (!session) return;
    function shortcut(event: KeyboardEvent) {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'j') {
        event.preventDefault();
        toggleAssistant();
      }
    }
    window.addEventListener('keydown', shortcut);
    return () => window.removeEventListener('keydown', shortcut);
  }, [session, chatOpen, tab, detached, detailId, busy, conversation?.selected_order_id]);

  const suggestions = !conversation?.messages.length && !pending && !failed.length && !needsAttachment ? [
    { label: 'Track a parcel', action: () => setMessage('What is my delivery status?') },
    { label: 'Report a missing parcel', action: () => setMessage('My parcel never arrived. Please report it missing.') },
    { label: 'Check return eligibility', action: () => setMessage('Can I return an item?') },
  ] : [];

  const returnCards = conversation?.returns?.map(update =>
    <article className="account-case" key={update.id}>
      <div><h3>{returnItemName(update.variant_id)}</h3><p>Order {orderNumber(update.order_id)} · Return {update.id}</p></div>
      <span className="account-badge" data-case-tone={returnStatusTone[update.status]}>{returnStatusLabels[update.status]}</span>
      <p><strong>Latest update</strong> · {returnCustomerUpdate(update.status)}</p>
      {update.authorization_id && <p>Authorization {update.authorization_id}</p>}
    </article>);

  return <div className="customer-portal">
    <header className="account-top">
      <div className="account-top-inner">
        <a className="account-brand" href="/customer"><span aria-hidden="true">M</span> Maison Paris</a>
        {session && <div className="account-profile">
          <AssistantToggle id="customer-ask" panelId="support-chat" open={chatOpen} toggle={toggleAssistant} />
          <button type="button" onClick={signOut}>Sign out</button>
        </div>}
      </div>
    </header>
    {!session ? <main className="account-login">
      <h1>Customer sign in</h1>
      {error && <p role="alert" className="customer-error">{error}</p>}
      <form onSubmit={event => void signIn(event)}>
        <label>Customer username<input autoComplete="username" value={username} onChange={event => setUsername(event.target.value)} required disabled={busy} /></label>
        <label>Password<input type="password" autoComplete="current-password" value={password} onChange={event => setPassword(event.target.value)} required disabled={busy} /></label>
        <button className="account-primary" disabled={busy} type="submit">{busy ? 'Signing in…' : 'Sign in'}</button>
      </form>
    </main> : <div className={"account-assistant-layout" + (chatOpen ? " assistant-open" : "")}>
      <main className="account-shell">
        <div className="account-title"><h1>My account</h1></div>
        <nav className="account-nav" aria-label="Account navigation">
          {(Object.keys(accountTabs) as AccountTab[]).map(key =>
            <button key={key} type="button" aria-current={tab === key ? 'page' : undefined}
              onClick={() => { setTab(key); if (key === 'orders') setDetailId(null); }}>
              {accountTabs[key]}
            </button>)}
        </nav>
        <div className="account-content">
          {error && !chatOpen && <p role="alert" className="customer-error">{error}</p>}
          {notice && <p role="status">{notice}</p>}
          {tab === 'orders' && !detail && <section aria-label="Your orders">
            <h2>My orders</h2>
            {!orders.length && <p>No orders are linked to this account.</p>}
            {[...orders].sort((a, b) => (orderDetails(b.id)?.number ?? 0) - (orderDetails(a.id)?.number ?? 0)).map(order => {
              const data = orderDetails(order.id, order.lines);
              return <article className="account-order" key={order.id}>
                <div className="account-order-meta"><div><h3>Order {orderNumber(order.id)}</h3>{data && <p>Placed {data.date}</p>}</div>
                  <span className="account-badge" data-case-tone={statusOf(order).tone}>{statusOf(order).label}</span></div>
                <div className="account-order-row">
                  <div className="account-items">{data?.items.map((item, index) => <div key={index} className="account-item">
                    {item.image ? <img src={item.image} alt="" width="56" height="56" /> : <span className="account-item-placeholder" aria-hidden="true">{item.name.split(" ").slice(0, 2).map(word => word.charAt(0)).join("").toUpperCase()}</span>}<span>{item.name}</span>
                  </div>)}</div>
                  <div className="account-total">{data && <strong>{currency.format(data.total)}</strong>}
                    <button type="button" aria-label={'Open order ' + orderNumber(order.id)} onClick={() => openOrder(order)}>View order</button>
                  </div>
                </div>
              </article>;
            })}
          </section>}
          {tab === 'orders' && detail && <section aria-label="Order details">
            <button type="button" className="account-back" onClick={() => setDetailId(null)}>← My orders</button>
            <h2 id="order-detail-title" tabIndex={-1}>Order {orderNumber(detail.id)}</h2>
            {detail.parcels.length > 0 && <div className="account-parcel-trackers">
              {detail.parcels.map(parcel => <ParcelTracker key={parcel.shipment_id}
                parcel={{ ...parcel, itemName: detailData?.items.length === 1 ? detailData.items[0].name : undefined,
                  checkingReplacement: conversation?.cases.some(update => update.shipment_id === parcel.shipment_id && !update.replacement_created) }}
                size="full" action={trackingAction(detail, parcel)} />)}
            </div>}
            <div className="account-order">
              <div className="account-order-meta"><span>{detailData ? 'Placed ' + detailData.date : 'Order items'}</span>
                <span className="account-badge" data-case-tone={statusOf(detail).tone}>{statusOf(detail).label}</span></div>
              {detailData?.items.map((item, index) => <div className="account-detail-item account-item" key={index}>
                {item.image ? <img src={item.image} alt="" width="56" height="56" /> : <span className="account-item-placeholder" aria-hidden="true">{item.name.split(" ").slice(0, 2).map(word => word.charAt(0)).join("").toUpperCase()}</span>}
                <span>{item.name}</span><strong>{currency.format(item.price)}</strong>
              </div>)}
              {detailData && <p className="account-detail-total">Total <strong>{currency.format(detailData.total)}</strong></p>}
            </div>
            <article className="account-order"><h3>Delivery address</h3>
                <address>{session.display_name}<br />{session.customer_id === 'camille' ? '12 rue des Tilleuls' : '28 rue des Ormes'}<br />
                  {detail.id === 'LYON' ? '69002 Lyon' : detail.id === 'OVERDUE' ? '59000 Lille' : detail.id === 'CONFLICT' ? '93200 Saint-Denis' : '75011 Paris'}<br />France</address>
            </article>
            <div className="account-actions">
              <button type="button" disabled={busy} onClick={() => openSupport(detail, 'Can I return an item?')}>Return an item</button>
              <button type="button" disabled={busy} onClick={() => openSupport(detail, 'My parcel never arrived. Please report it missing.')}>Report a problem</button>
            </div>
          </section>}
          {tab === 'returns' && <section aria-label="Returns and refunds">
            <h2>Returns &amp; refunds</h2>
            {returnOrders.length > 0 && <div className="account-order"><h3>Check a return</h3>
              {returnOrders.map(order => <div className="account-return-row" key={order.id}>
                <span>Order {orderNumber(order.id)} · {statusOf(order).label}</span>
                <button type="button" aria-label={'Return an item from ' + orderNumber(order.id)}
                  onClick={() => openSupport(order, 'Can I return an item?')}>Return an item</button>
              </div>)}
            </div>}
            {returnCards?.length ? returnCards : <p>No return requests yet.</p>}
          </section>}
          {tab === 'cases' && <section aria-label="Your case updates" aria-live="polite">
            <h2>My cases</h2>
            {!conversation?.cases.length && !conversation?.returns?.length && <p>No cases yet.</p>}
            {conversation?.cases.map(update => <article className="account-case" key={update.case_id}>
              <div><h3>Missing parcel</h3><p>Case {update.case_id} · Order {orderNumber(update.order_id)}</p></div>
              <span className="account-badge" data-case-tone={update.replacement_created ? "ok" : "warning"}>{update.replacement_created ? 'Replacement created' : update.status === 'received' ? 'Received' : 'In review'}</span>
              <p><strong>Latest update</strong> · {update.text}</p>
            </article>)}
            {returnCards}
          </section>}
          {tab === 'account' && <section aria-label="Account details">
            <h2>Account details</h2>
            <div className="account-order"><h3>{session.display_name}</h3><p>Username: {session.customer_id}</p></div>
          </section>}
        </div>
      </main>
      <SupportChatWidget open={chatOpen} restoreFocus={() => document.getElementById('customer-ask')?.focus()}
        onClose={() => { setChatOpen(false); setFreshReply(null); }} conversationId={conversation?.id}
        entries={[
          ...(conversation?.messages.map((entry, index) => ({
            message: customerOrderReferences(entry.message), reply: customerOrderReferences(entry.response.text),
            reference: entry.response.case_id, replyExtra: trackingReply(entry.response), welcome: welcomes[conversation.id + ':' + index],
            fresh: freshReply !== null && freshReply.conversationId === conversation.id &&
              freshReply.index === index && freshReply.message === entry.message,
          })) ?? []),
          ...failed.filter(row => row.conversationId === conversation?.id).map(row => ({
            id: row.id, message: row.message, retry: () => void sendTurn(row), retryDisabled: !canRetry(row),
          })),
          ...(pending ? [{ message: pending.message, fresh: true }] : []),
        ]}
        message={message} setMessage={setMessage} onSend={send} busy={busy || needsAttachment}
        pendingRequestId={pending?.id} progress={pending ? progress : ''} partialReply={pending ? partial : ''} waitingForReply={Boolean(sendFlight.current)}
        context={selected ? orderNumber(selected.id) : undefined} removeContext={removeContext} suggestions={suggestions}>
        {error && <div className="support-notice" role="alert">{error}</div>}
        {needsAttachment && <div className="support-notice">
          <p>Choose an order to continue this conversation.</p>
          <select aria-label="Attach order" value="" disabled={busy} onChange={event => {
            const order = orders.find(row => row.id === event.target.value);
            if (order) openSupport(order);
          }}><option value="">Choose an order</option>
          {orders.map(order => <option key={order.id} value={order.id}>{orderNumber(order.id)}</option>)}</select>
        </div>}
        {splitPending && !needsAttachment && <div className="support-notice" role="group" aria-label="Choose a parcel">
          <p>Which parcel do you mean?</p>
          {selected.parcels.map((parcel, index) => <button key={parcel.shipment_id} disabled={busy}
            aria-label={parcel.shipment_id} onClick={() => void select(selected, parcel.shipment_id)}>Parcel {index + 1}</button>)}
        </div>}
            {returnCheck && <section className="customer-parcels" aria-label="Return eligibility">
              <h3>Return eligibility</h3>
              <p>{orderNumber(returnCheck.result.order_id)}</p>
              {returnCheck.result.items.length > 1 && <label>
                Which item would you like to return?
                <select aria-label="Return item" disabled={busy} value={returnCheck.item ?? ''}
                  onChange={event => void checkReturn(returnCheck.result.order_id, event.target.value || null)}>
                  <option value="">Choose an item</option>
                  {returnCheck.result.items.map(item => <option key={item.variant_id} value={item.variant_id}>
                    {returnItemName(item.variant_id)}
                  </option>)}
                </select>
              </label>}
              {returnCheck.item && <p>One item · {returnItemName(returnCheck.item)}</p>}
              <p role="status">{returnReason(returnCheck.result.reason) ??
                (returnCheck.result.status === 'eligible' ? 'This item is eligible for a return request.' :
                 returnCheck.result.status === 'ineligible' ? 'This item does not qualify for a return under the shop policy.' :
                 returnCheck.result.status === 'review' ? 'The shop needs to check the records for this item.' :
                 'Choose one item to check.')}</p>
              {returnCheck.item && (returnCheck.result.status === 'eligible' || returnCheck.result.status === 'review') &&
                <button type="button" className="primary" disabled={busy}
                  onClick={() => { if (returnCheck.item) void startReturn(returnCheck.result.order_id, returnCheck.item); }}>
                  {returnCheck.result.status === 'review' ? 'Request return review' : 'Start return'}
                </button>}
            </section>}
      </SupportChatWidget>
    </div>}
  </div>;
}
