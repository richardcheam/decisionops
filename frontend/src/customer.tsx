import React, { useEffect, useRef, useState } from 'react';
import './customer.css';
import { orderNumbers, orderDetails, currency, type PublicOrderNumber, type AccountOrderLine } from './customer-account-data';
import { readChatReply, type ChatUpdate } from './chat-stream';
import type { DemoSession } from './demo';
import { ParcelTracker, parcelPresentation, type ParcelResolution, type ParcelTracking } from './parcel-tracker';
import { AssistantToggle, SupportChatWidget } from './support-chat-widget';

type CustomerSession = { customer_id: string; display_name: string; store_id: string; role: 'customer'; structured_intake?: boolean };
type Parcel = ParcelTracking;
type CustomerOrder = PublicOrderNumber & { parcels: Parcel[]; lines?: AccountOrderLine[] };
type CustomerReply = { intent: string; text: string; shipment_id?: string; status?: string; case_id?: string; parcels?: Parcel[] };
const resolutionStatusLabels: Record<string, string> = {
  replacement_created: "Replacement created",
  refund_recorded: "Refund recorded",
  voucher_issued: "Voucher issued",
  recheck_scheduled: "Follow-up check scheduled",
};
type CaseUpdate = { case_id: string; order_id: string; shipment_id: string; status: string; text: string; conflict_question?: string; photo_requested?: boolean; replacement_created: boolean; shipped: boolean };
type CustomerConversation = {
  id: string;
  selected_order_id: string | null;
  selected_shipment_id: string | null;
  messages: { message: string; response: CustomerReply; support_message_id?: string }[];
  cases: CaseUpdate[];
};

type Update = { id: string; case_id: string; order_id: string; kind: 'message' | 'status';
  title: string; body: string; created_at: string; read_at: string | null };
type Updates = { items: Update[]; unread: number };
const updateTime = new Intl.DateTimeFormat('en-GB', { timeZone: 'Europe/Paris', hour: '2-digit', minute: '2-digit' });

type DraftTurn = { id: string; message: string; text: string; conversationId: string; orderId: string | null; shipmentId: string | null; historyLength: number };

const accountTabs = { orders: 'My orders', cases: 'My cases', account: 'Account details' };
type AccountTab = keyof typeof accountTabs;

// What the shop did about a case, from the case record. The order's status tag and the parcel tracker both read this,
// so they cannot disagree.
function resolutionOf(update: CaseUpdate): ParcelResolution | null {
  if (update.replacement_created) return update.shipped ? 'replacement_shipped' : 'replacement_created';
  if (update.status === 'refund_recorded') return 'refund_issued';
  if (update.status === 'voucher_issued') return 'voucher_issued';
  return null;
}
function parcelResolution(cases: CaseUpdate[] = [], shipmentId: string): ParcelResolution | null {
  const found = cases.filter(update => update.shipment_id === shipmentId).map(resolutionOf).filter((value): value is ParcelResolution => value !== null);
  return found.find(value => value === 'replacement_shipped') ?? found[0] ?? null;
}

function statusOf(order: CustomerOrder, cases: CaseUpdate[] = []) {
  const relevant = cases.filter(update => update.order_id === order.id);
  if (relevant.some(update => resolutionOf(update) === 'replacement_shipped')) return { label: 'Replacement on its way', tone: 'ok' };
  if (relevant.some(update => resolutionOf(update) === 'replacement_created')) return { label: 'Replacement being prepared', tone: 'ok' };
  const resolved = relevant.find(update => resolutionStatusLabels[update.status]);
  if (resolved) return { label: resolutionStatusLabels[resolved.status], tone: 'ok' };
  if (relevant.some(update => update.status === 'in_review')) return { label: 'We’re looking into it', tone: 'warning' };
  const statuses = order.parcels.map(parcel => parcel.status);
  if (statuses.length && statuses.every(status => status === 'delivered')) return { label: 'Delivered', tone: 'ok' };
  if (statuses.some(status => status === 'lost')) return { label: 'We’re looking into it', tone: 'warning' };
  if (statuses.some(status => status === 'unknown')) return { label: 'Checking your tracking', tone: 'warning' };
  if (statuses.some(status => status === 'in_transit' || status === 'shipped')) return { label: 'Shipped', tone: 'neutral' };
  return { label: 'Processing', tone: 'neutral' };
}

class CustomerRequestError extends Error {
  constructor(message: string, readonly status: number) { super(message); }
}

/** Authentication and ownership are resolved by the server; this component only presents its allowlisted customer views. */
export function CustomerPortal({ demo }: { demo?: DemoSession }) {
  const demoOpened = useRef(false);
  const requestedCustomer = new URLSearchParams(location.search).get('as');
  const demoCustomer = requestedCustomer && Object.keys(demo?.customers ?? {}).includes(requestedCustomer) ? requestedCustomer : demo?.default_customer;
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [auth, setAuth] = useState<string | null>(null);
  const [session, setSession] = useState<CustomerSession | null>(null);
  const [orders, setOrders] = useState<CustomerOrder[]>([]);
  const { orderNumber, customerOrderReferences } = orderNumbers(orders);
  const [conversation, setConversation] = useState<CustomerConversation | null>(null);
  const [message, setMessage] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const currentLogin = useRef(0);
  const [tab, setTab] = useState<AccountTab>('orders');
  const [intake, setIntake] = useState<{id: string; phase: string; question?: string; case_id?: string; order_number?: string; parcel_number?: number; claim_type?: string} | null>(null);
  const [intakeText, setIntakeText] = useState('');
  const [intakeOrder, setIntakeOrder] = useState<string | null>(null);
  const [intakeBusy, setIntakeBusy] = useState(false);
  const [intakeError, setIntakeError] = useState('');
  const intakeRetry = useRef<{key: string; id: string} | null>(null);
  const [photos, setPhotos] = useState<{id: string; kind: string; name: string}[]>([]);
  const [photoKind, setPhotoKind] = useState('damage');
  const [photoBusy, setPhotoBusy] = useState(false);
  async function attachPhoto(file: File | undefined) {
    if (!file || !auth || !conversation || !intake || photoBusy) return;
    if (file.size > 5_000_000) { setIntakeError('The photo is larger than 5 MB.'); return; }
    const login = currentLogin.current;
    setPhotoBusy(true); setIntakeError('');
    try {
      const encoded = await new Promise<string>((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(String(reader.result).split(',')[1] ?? '');
        reader.onerror = () => reject(new Error('The photo could not be read.'));
        reader.readAsDataURL(file);
      });
      const saved = await request<{id: string; kind: string}>(
        '/conversations/' + encodeURIComponent(conversation.id) + '/intake/' + encodeURIComponent(intake.id) + '/photos',
        auth, { kind: photoKind, encoded }, 30_000,
      );
      if (currentLogin.current === login) setPhotos(current => current.some(p => p.id === saved.id) ? current : [...current, { ...saved, name: file.name }]);
    } catch (failure) {
      if (currentLogin.current === login) setIntakeError((failure as Error).message);
    } finally { if (currentLogin.current === login) setPhotoBusy(false); }
  }
  function intakeKey(order: CustomerOrder) {
    return 'decisionops-intake:' + conversation?.id + ':' + order.id;
  }
  async function openIntake(order: CustomerOrder) {
    if (!auth || !conversation || intakeBusy) return;
    setIntakeOrder(intakeOrder === order.id ? null : order.id);
    setIntake(null); setIntakeText(''); setIntakeError(''); setPhotos([]);
    if (intakeOrder === order.id) return;
    const key = intakeKey(order);
    const saved = sessionStorage.getItem(key);
    const pendingRequest = sessionStorage.getItem(key + ':request');
    if (!saved && !pendingRequest) return;
    const login = currentLogin.current;
    setIntakeBusy(true);
    try {
      const draft = await request<NonNullable<typeof intake>>(
        '/conversations/' + encodeURIComponent(conversation.id) + '/intake/' +
          (saved ? encodeURIComponent(saved) : 'requests/' + encodeURIComponent(pendingRequest!)), auth,
      );
      if (currentLogin.current !== login) return;
      if (['clarify', 'confirm'].includes(draft.phase)) sessionStorage.setItem(key, draft.id);
      else sessionStorage.removeItem(key);
      sessionStorage.removeItem(key + ':request');
      setIntake(draft);
    } catch (failure) {
      if (currentLogin.current !== login) return;
      if (failure instanceof CustomerRequestError && failure.status === 404) sessionStorage.removeItem(intakeKey(order));
      else setIntakeError((failure as Error).message);
    } finally { if (currentLogin.current === login) setIntakeBusy(false); }
  }
  async function advanceIntake(order: CustomerOrder) {
    if (!auth || !conversation || intakeBusy) return;
    const submitting = intake?.phase === 'confirm';
    if (!submitting && !intakeText.trim()) return;
    const base = '/conversations/' + encodeURIComponent(conversation.id) + '/intake';
    const path = intake ? base + '/' + encodeURIComponent(intake.id) + (submitting ? '/submit' : '/answer') : base;
    const message = !intake && order.display_number ? order.display_number + ' · ' + intakeText.trim() : intakeText.trim();
    const key = JSON.stringify([path, submitting ? null : message]);
    const pendingKey = intakeKey(order) + ':request';
    if (intakeRetry.current?.key !== key) {
      intakeRetry.current = {
        key,
        id: (!intake && sessionStorage.getItem(pendingKey)) || crypto.randomUUID(),
      };
    }
    if (!intake) sessionStorage.setItem(pendingKey, intakeRetry.current.id);
    const login = currentLogin.current;
    setIntakeBusy(true);
    setIntakeError('');
    try {
      const result = await request<NonNullable<typeof intake>>(path, auth, {
        request_id: intakeRetry.current.id, ...(submitting ? {} : {message}),
      }, 18_000);
      if (currentLogin.current !== login) return;
      if (['clarify', 'confirm'].includes(result.phase)) sessionStorage.setItem(intakeKey(order), result.id);
      else sessionStorage.removeItem(intakeKey(order));
      sessionStorage.removeItem(pendingKey);
      intakeRetry.current = null;
      setIntake(result);
      setIntakeText('');
    } catch (failure) {
      if (currentLogin.current === login) setIntakeError((failure as Error).message);
    } finally {
      if (currentLogin.current === login) setIntakeBusy(false);
    }
  }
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
        headers: { ...(demo && demoCustomer ? { 'X-DecisionOps-Customer': demoCustomer } : { Authorization: credentials }), ...(update ? { Accept: 'text/event-stream' } : {}), ...(body === undefined ? {} : { 'Content-Type': 'application/json' }) },
        ...(body === undefined ? {} : { body: JSON.stringify(body) }),
        signal: controller.signal,
        cache: 'no-store',
      });
      if (!response.ok) {
        if (demo && response.status === 401) location.replace('/#expired');
        if (demo && response.status === 429) throw new CustomerRequestError('Too many demo requests. Try again shortly.', 429);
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
        if (response.status === 422) {
          const body = await response.json().catch(() => null);
          if (typeof body?.detail === 'string') throw new CustomerRequestError(body.detail, 422);
        }
        throw new CustomerRequestError('We could not finish that request. Please try again.', response.status);
      }
      return update ? await readChatReply<T>(response, update) : await response.json() as T;
    } finally { window.clearTimeout(timer); }
  }

  async function addCasePhoto(caseId: string, file: File | undefined, kind: string) {
    if (!file || !auth || busy) return;
    if (file.size > 5_000_000) { setError('The photo is larger than 5 MB.'); return; }
    setBusy(true); setError('');
    try {
      const encoded = await new Promise<string>((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(String(reader.result).split(',')[1] ?? '');
        reader.onerror = () => reject(new Error('The photo could not be read.'));
        reader.readAsDataURL(file);
      });
      await request('/cases/' + encodeURIComponent(caseId) + '/photos', auth, { kind, encoded }, 30_000);
      setConversation(previous => previous && {
        ...previous, cases: previous.cases.map(item => item.case_id === caseId ? { ...item, photo_requested: false } : item),
      });
    } catch (failure) { setError((failure as Error).message); } finally { setBusy(false); }
  }

  async function answerConflict(event: React.FormEvent<HTMLFormElement>, caseId: string) {
    event.preventDefault();
    if (!auth || !conversation || busy) return;
    const answer = new FormData(event.currentTarget).get("answer")?.toString().trim();
    if (!answer) return;
    setBusy(true);
    setError("");
    try {
      await request("/cases/" + encodeURIComponent(caseId) + "/conflict-answer", auth, { answer });
      setConversation(previous => previous && {
        ...previous, cases: previous.cases.map(item => item.case_id === caseId
          ? { ...item, conflict_question: undefined } : item),
      });
    } catch (failure) {
      setError((failure as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function openAccount(credentials: string) {
    const login = ++currentLogin.current;
    setBusy(true); setError('');
    try {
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

  function signIn(event: React.FormEvent) {
    event.preventDefault();
    const bytes = new TextEncoder().encode(username + ':' + password);
    void openAccount('Basic ' + btoa(Array.from(bytes, value => String.fromCharCode(value)).join('')));
  }
  useEffect(() => {
    if (demo && !demoOpened.current) {
      demoOpened.current = true;
      void openAccount('sandbox');
    }
  }, [demo]);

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

  const [updates, setUpdates] = useState<Updates>({items: [], unread: 0});
  const [updateToast, setUpdateToast] = useState<Update | null>(null);
  const updatesMenu = useRef<HTMLDetailsElement>(null);
  const knownUpdates = useRef<Set<string> | null>(null);
  const updateRevision = useRef(0);

  useEffect(() => {
    knownUpdates.current = null;
    setUpdates({items: [], unread: 0});
    setUpdateToast(null);
    if (!auth) return;
    let disposed = false;
    let loading = false;
    async function poll() {
      if (loading) return;
      loading = true;
      const revision = updateRevision.current;
      try {
        const feed = await request<Updates>('/notifications', auth!);
        if (disposed || revision !== updateRevision.current) return;
        const previous = knownUpdates.current;
        const latest = previous && feed.items.find(item => !item.read_at && !previous.has(item.id));
        knownUpdates.current = new Set(feed.items.map(item => item.id));
        setUpdates(feed);
        if (latest) setUpdateToast(latest);
      } catch {
        // A temporary update-feed outage does not block the order page.
      } finally { loading = false; }
    }
    void poll();
    const timer = window.setInterval(() => void poll(), 5_000);
    return () => { disposed = true; window.clearInterval(timer); };
  }, [auth]);

  async function readUpdates(update?: Update) {
    if (!auth) return;
    const login = currentLogin.current;
    try {
      updateRevision.current += 1;
      const feed = await request<Updates>('/notifications/read', auth, update ? {ids: [update.id]} : {all: true});
      if (login !== currentLogin.current) return;
      updateRevision.current += 1;
      setUpdates(feed);
      if (!update || updateToast?.id === update.id) setUpdateToast(null);
      if (update) {
        updatesMenu.current?.removeAttribute('open');
        const order = orders.find(item => item.id === update.order_id);
        if (order) openOrder(order);
        if (update.kind === 'message') setChatOpen(true);
      }
    } catch { if (login === currentLogin.current) setError('We couldn’t mark the update as read. Try again.'); }
  }

  async function select(order: CustomerOrder, parcel: string | null) {
    if (!auth || !conversation || busy) return;
    const login = currentLogin.current;
    setBusy(true); setError('');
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
    setMessage('');
    void sendTurn({
      id: crypto.randomUUID(), message: draft, text: draft, conversationId: conversation.id,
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
    setBusy(true); setError('');
    let sent = false;
    let welcome = '';
    try {
      const reply = await request<CustomerReply>(path + '/messages', auth,
        { message: turn.text, request_id: turn.id }, 30_000, event => {
          if (sendFlight.current !== turn.id) return;
          if (event.kind === 'progress') setProgress(event.text);
          else if (event.kind === 'text') setPartial(text => text + event.text);
          else if (event.kind === 'welcome') welcome = event.text;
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

  function signOut() {
    setIntakeOrder(null); setIntake(null); setIntakeText(""); setIntakeError(""); setIntakeBusy(false);
    intakeRetry.current = null;
    ++currentLogin.current;
    setAuth(null); setSession(null); setConversation(null); setOrders([]); setMessage(''); setPassword(''); setError(''); setBusy(false);
    setTab('orders'); setDetailId(null); setChatOpen(false); setContextId(null); setDetached(false);
    sendFlight.current = null; setPending(null); setFailed([]); setFreshReply(null); setWelcomes({}); setPartial(''); setProgress('');
  }


  const detail = orders.find(order => order.id === detailId);
  const selected = orders.find(order => order.id === contextId);
  const splitPending = selected && selected.parcels.length > 1 && !conversation?.selected_shipment_id;
  const detailData = detail && orderDetails(detail.lines);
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
  }

  function openOrder(order: CustomerOrder) {
    setTab('orders');
    setDetailId(order.id);
    if (chatOpen && !busy) openSupport(order);
  }

  function trackingAction(order: CustomerOrder, parcel: ParcelTracking) {
    const view = parcelPresentation(parcel);
    const hasCase = conversation?.cases.some(update => update.shipment_id === parcel.shipment_id);
    if (view.lost && hasCase) {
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

  const suggestions = (!conversation?.messages.length || conversation.messages.at(-1)?.response.intent === 'clarify') && !pending && !failed.length && !needsAttachment ? [
    { label: 'Track a parcel', action: () => setMessage('What is my delivery status?') },
    { label: 'Report a missing parcel', action: () => setMessage('My parcel never arrived. Please report it missing.') },
  ] : [];

  return <div className="customer-portal">
    <header className="account-top">
      <div className="account-top-inner">
        <a className="account-brand" href="/customer"><span aria-hidden="true">M</span> Maison Paris</a>
        {session && <div className="account-profile">
          <AssistantToggle id="customer-ask" panelId="support-chat" open={chatOpen} toggle={toggleAssistant} unread={updates.unread} />
          <details className="customer-updates" ref={updatesMenu}>
            <summary aria-label={`Updates, ${updates.unread} unread`}>
              <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" aria-hidden="true">
                <path d="M5 18h14l-2-3V9a5 5 0 0 0-10 0v6l-2 3Zm5 3h4" />
              </svg>
              {updates.unread > 0 && <span className="customer-update-count">{updates.unread}</span>}
            </summary>
            <section aria-label="Updates">
              <h2>Updates</h2>
              {!updates.items.length && <p>No updates yet.</p>}
              <ul>{updates.items.map(item => {
                const order = orders.find(order => order.id === item.order_id);
                const names = orderDetails(order?.lines).items.map(line => line.name);
                return <li key={item.id}><button type="button" data-unread={!item.read_at || undefined} onClick={() => void readUpdates(item)}>
                  <strong>{[orderNumber(item.order_id), ...new Set(names)].join(' · ')}</strong>
                  <span>{item.body}</span>
                  <small>Maison Paris team · {updateTime.format(new Date(item.created_at))}</small>
                </button></li>;
              })}</ul>
              {!!updates.unread && <button type="button" onClick={() => void readUpdates()}>Mark all as read</button>}
            </section>
          </details>
          {demo ? <a href="/staff">Staff workspace</a> : <button type="button" onClick={signOut}>Sign out</button>}
        </div>}
      </div>
    </header>
    {!session && demo ? <main className="account-login">
      {error ? <><p role="alert" className="customer-error">{error}</p><button className="account-primary" onClick={() => void openAccount('sandbox')}>Try again</button></> : <p role="status">Opening your customer account…</p>}
    </main> : !session ? <main className="account-login">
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
              {accountTabs[key]}{key === "cases" && updates.unread > 0 && <span className="customer-update-count" aria-hidden="true">{updates.unread}</span>}
            </button>)}
        </nav>
        <div className="account-content">
          {error && !chatOpen && <p role="alert" className="customer-error">{error}</p>}
          {tab === 'orders' && !detail && <section aria-label="Your orders">
            <h2>My orders</h2>
            {!orders.length && <p>No orders are linked to this account.</p>}
            {[...orders].sort((a, b) => (b.display_number ?? "").localeCompare(a.display_number ?? "")).map(order => {
              const data = orderDetails(order.lines);
              const update = updates.items.find(item => item.order_id === order.id && !item.read_at);
              return <article className="account-order" key={order.id}>
                <div className="account-order-meta"><div><h3>Order {orderNumber(order.id)}</h3></div>
                  <span className="account-badge" data-case-tone={statusOf(order, conversation?.cases).tone}>{statusOf(order, conversation?.cases).label}</span></div>
                {update && <div className="customer-order-update">
                  <div><strong>New update</strong><p>{update.body}</p></div>
                  <button type="button" onClick={() => void readUpdates(update)}>Read</button>
                </div>}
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
                  checkingReplacement: conversation?.cases.some(update => update.shipment_id === parcel.shipment_id && !resolutionStatusLabels[update.status]),
                  resolution: parcelResolution(conversation?.cases, parcel.shipment_id) }}
                size="full" action={trackingAction(detail, parcel)} />)}
            </div>}
            <div className="account-order">
              <div className="account-order-meta"><span>Order items</span>
                <span className="account-badge" data-case-tone={statusOf(detail, conversation?.cases).tone}>{statusOf(detail, conversation?.cases).label}</span></div>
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
              <button type="button" disabled={busy} onClick={() => openSupport(detail, 'My parcel never arrived. Please report it missing.')}>Report a problem</button>
              {session.structured_intake && <button type="button" onClick={() => void openIntake(detail)}>Describe a delivery problem</button>}
            </div>
            {session.structured_intake && intakeOrder === detail.id && <form onSubmit={event => {
              event.preventDefault(); void advanceIntake(detail);
            }}>
              {(!intake || intake.phase === 'clarify') && <label>{intake?.question ?? 'What happened to your delivery?'}
                <textarea maxLength={1700} rows={3} value={intakeText}
                  onChange={event => setIntakeText(event.target.value)} />
              </label>}
              {intake?.phase === 'confirm' && <p>
                {intake.order_number && <span>Order {intake.order_number} · </span>}
                {intake.parcel_number && <span>Parcel {intake.parcel_number} · </span>}
                {({not_received: 'Parcel not received', damaged: 'Damaged item', wrong_item: 'Wrong item',
                  missing_item: 'Missing item', very_late: 'Very late parcel'} as Record<string, string>)[intake.claim_type ?? ''] || 'Delivery problem'}
              </p>}
              {intake?.phase === 'confirm' && <fieldset className="photo-attach">
                <legend>Add photos (optional, up to 3)</legend>
                <label>What the photo shows <select value={photoKind} onChange={event => setPhotoKind(event.target.value)}>
                  <option value="damage">Damage</option><option value="wrong_item">Wrong item</option><option value="label">Parcel label</option>
                </select></label>
                <label>Photo <input type="file" accept="image/jpeg,image/png,image/webp" data-testid="report-photo"
                  disabled={photoBusy || photos.length >= 3}
                  onChange={event => { const file = event.target.files?.[0]; event.target.value = ''; void attachPhoto(file); }} /></label>
                {photos.length > 0 && <ul aria-label="Attached photos">{photos.map(photo => <li key={photo.id}>{photo.name} · {photo.kind.replace('_', ' ')}</li>)}</ul>}
                <p className="muted">Photos are checked automatically and shown to the shop team. Location data is removed.</p>
              </fieldset>}
              {intake?.phase === 'filed' && <p role="status">Report received · {intake.case_id}</p>}
              {intake?.phase.startsWith('staff_read') && <p role="status">The shop team needs to read your report.</p>}
              {intake?.phase === 'ignore' && <p role="status">We couldn’t identify a delivery problem in that message.</p>}
              {intakeError && <p role="alert">{intakeError}</p>}
              {(!intake || ['clarify', 'confirm'].includes(intake.phase)) && <button type="submit"
                disabled={intakeBusy || (intake?.phase !== 'confirm' && !intakeText.trim())}>
                {intakeBusy ? 'Checking…' : intake?.phase === 'confirm' ? 'Submit report' : 'Continue'}
              </button>}
            </form>}
          </section>}
          {tab === 'cases' && <section aria-label="Your case updates" aria-live="polite">
            <h2>My cases</h2>
            {!conversation?.cases.length && <p>No cases yet.</p>}
            {conversation?.cases.map(update => <article className="account-case" key={update.case_id}>
              <div><h3>Missing parcel</h3><p>Case {update.case_id} · Order {orderNumber(update.order_id)}</p></div>
              <span className="account-badge" data-case-tone={resolutionStatusLabels[update.status] ? "ok" : "warning"}>{resolutionStatusLabels[update.status] ?? (update.status === 'received' ? 'Received' : 'In review')}</span>
              <p><strong>Latest update</strong> · {update.text}</p>
              {update.photo_requested && <fieldset className="photo-attach">
                <legend>The shop asked for a photo</legend>
                <label>What the photo shows <select name="case-photo-kind" defaultValue="damage" id={'kind-' + update.case_id}>
                  <option value="damage">Damage</option><option value="wrong_item">Wrong item</option><option value="label">Parcel label</option>
                </select></label>
                <label>Add a photo <input type="file" accept="image/jpeg,image/png,image/webp" data-testid="case-photo" disabled={busy}
                  onChange={event => { const file = event.target.files?.[0]; const kind = (document.getElementById('kind-' + update.case_id) as HTMLSelectElement).value; event.target.value = ''; void addCasePhoto(update.case_id, file, kind); }} /></label>
                <p className="muted">Location data is removed from photos.</p>
              </fieldset>}
              {update.conflict_question && <form onSubmit={event => void answerConflict(event, update.case_id)}>
                <label>{update.conflict_question}<textarea name="answer" required maxLength={1000} rows={2} /></label>
                <button type="submit" disabled={busy}>Send answer</button>
              </form>}
            </article>)}
          </section>}
          {tab === 'account' && <section aria-label="Account details">
            <h2>Account details</h2>
            <div className="account-order"><h3>{session.display_name}</h3><p>Username: {session.customer_id}</p></div>
          </section>}
        </div>
      </main>
      {updateToast && <aside className="customer-update-toast" role="status">
        {updateToast.kind === 'message' ? 'New message from Maison Paris' : 'New update from Maison Paris'} about order {orderNumber(updateToast.order_id)}
        <button type="button" onClick={() => void readUpdates(updateToast)}>View</button>
        <button type="button" aria-label="Dismiss update" onClick={() => setUpdateToast(null)}>×</button>
      </aside>}
      <SupportChatWidget open={chatOpen} restoreFocus={() => document.getElementById('customer-ask')?.focus()}
        onClose={() => { setChatOpen(false); setFreshReply(null); }} conversationId={conversation?.id}
        entries={[
          ...(conversation?.messages.map((entry, index) => ({
            id: entry.support_message_id, message: customerOrderReferences(entry.message), reply: customerOrderReferences(entry.response.text),
            replyLabel: entry.response.intent === "staff_reply" ? "From the Maison Paris team" : undefined,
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
      </SupportChatWidget>
    </div>}
  </div>;
}
