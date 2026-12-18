import type { Page, Route } from '@playwright/test';

// Fictional, fixed data covering every card type. Numbers here are test inputs, not results.
const citation = {
  clause_id: 'demo-store.en.v100.replacement.3.1', section: '3.1', title: 'Confirmed loss replacement',
  document_title: 'Replacement and returns policy', version: 100, effective_from: '2024-01-01',
  text: 'Maison Paris may replace items from a paid, fully shipped order when current carrier evidence confirms that the parcel was lost. Stock must be available.',
};
export const investigation = { type: 'investigation', case_id: 'CASE-1', order: 'FR-10501', state: 'finished', met: 7, conditions: 7, steps: [
  { text: 'Order specialist read compensation history, payment', state: 'done', parallel: true },
  { text: 'Shipment specialist read fulfilment, carrier loss', state: 'done', parallel: true },
  { text: 'Rules checked stock and store policy', state: 'done', parallel: false },
] };
export const evidence = { type: 'evidence', case_id: 'CASE-1', order: 'FR-10501', customer: 'Camille Martin', city: 'Lyon', currency: 'EUR',
  items: [{ variant: 'linen-shirt', quantity: 1, unit_price_minor: 5900, available: 12 }],
  carrier: { status: 'lost', at: '2026-12-07T09:30:00+00:00', verified: true }, evidence_current: true,
  facts: ['Paid', 'Shipped', 'Loss confirmed by carrier', 'Quantities valid', 'No previous compensation', 'In stock', 'Store policy permits'].map(name => ({ name, value: true })),
  citation };
export const proposal = { type: 'proposal', case_id: 'CASE-1', order: 'FR-10501', action: 'replace', items: { 'linen-shirt': 1 }, status: 'awaiting_review',
  generation: 1, proposal_id: 'PROP-1', content_hash: 'a'.repeat(64), approved_by: null, approved_at: null, operation_id: null,
  created: false, undo_due_at: null, can_approve: true };
// Fictional fixture values for layout only.
export const activity = { case_id: 'CASE-1', order: 'FR-10501', state: 'finished', cost_recorded: true, model_calls: 6, pending_calls: 0, cost_usd: '$0.0004', steps: [
  { who: 'Coordinator', what: 'opened the case', meta: 'rules', state: 'done' },
  { who: 'Order specialist', what: '3 read-only tools', meta: 'Nova Micro · 0.9 s · $0.0002', state: 'done' },
  { who: 'Shipment specialist', what: '2 read-only tools', meta: 'Nova Micro · 0.8 s · $0.0002', state: 'done' },
  { who: 'Join', what: '7 of 7 conditions met', meta: 'rules', state: 'done' },
  { who: 'Waiting for you', what: 'approve, then confirm', meta: null, state: 'waiting' },
] };
const ready = (n: number, forecast: boolean, note = 'within limits') => ({ case_id: `C${n}`, order: `FR-1050${n}`, note, action: 'replace',
  generation: 1, proposal_id: `PROP-${n}`, content_hash: String(n).repeat(64), forecast });
const policy = (mode: string) => ({ mode, version: 2, limit_minor: 3000 });
const groups = { candidates: [], approved: [], created: [], incomplete: [], needs_you: [], in_progress: [], finished: true };
const incompleteRow = { case_id: 'C9', order: 'FR-10509', note: 'The refund and replacement history needs checking.', unverified: ['No previous compensation'], changed: [] };
const blocked = { case_id: 'C7', order: 'FR-10507', note: 'Compensation has already been recorded.' };
const batch = { type: 'batch', batch_id: 'BATCH-SHADOW', policy: policy('shadow'), agreement: { reviewed: 18, agreed: 18, unsafe: 0, text: 'In the test run, the policy agreed with your team on 18 of 18 cases. It would have approved 0 cases your team rejected.' }, ...groups,
  ready: [ready(1, true), ready(2, true), ready(3, true), ready(4, false, 'value outside policy')], needs_you: [blocked] };
const batchOff = { type: 'batch', batch_id: 'BATCH-OFF', policy: policy('off'), agreement: { reviewed: 0, agreed: 0, unsafe: 0, text: 'The test run has no reviewed cases to compare with yet.' }, ...groups,
  ready: [ready(1, false), ready(2, false), ready(3, false), ready(4, false)], incomplete: [incompleteRow], needs_you: [blocked] };
const batchOn = { type: 'batch', batch_id: 'BATCH-ON', policy: policy('on'), agreement: { reviewed: 18, agreed: 18, unsafe: 0, text: 'In the test run, the policy agreed with your team on 18 of 18 cases. It would have approved 0 cases your team rejected.' }, ...groups, finished: false,
  ready: [ready(4, false, 'value outside policy')],
  approved: [{ case_id: 'C2', order: 'FR-10502', note: 'Approved by the policy', by: 'policy', action: 'replace', operation_id: 'OP-2', undo_due_at: '2026-12-09T10:07:30Z', creating: false }],
  created: [{ case_id: 'C1', order: 'FR-10501', note: 'Replacement recorded', by: 'policy' }],
  incomplete: [{ case_id: 'C3', order: 'FR-10503', note: 'The delivery case needs staff review.', unverified: [], changed: ['In stock'] }], needs_you: [blocked] };
const batches: Record<string, unknown> = { 'BATCH-SHADOW': batch, 'BATCH-OFF': batchOff, 'BATCH-ON': batchOn };
const conflict = { type: 'conflict', case_id: 'CASE-8', order: 'FR-10508', unresolved: 'The sources disagree about whether the parcel arrived.',
  suggestion: 'Reconcile the carrier records before promising a replacement.', draft_question: 'Do you have a locker, pickup point or neighbour who might have accepted your parcel?',
  sources: [{ source: 'Carrier scan', says: 'delivered' }, { source: 'Carrier scan', says: 'lost' }, { source: 'Proof of delivery', says: 'Signed at the reception desk' }],
  findings: [{ source: 'Carrier note', field: 'Delivered to', value: 'reception desk', confidence: 0.91, needs_staff_review: false, label: 'model-read', quote: null },
    { source: 'Customer photo (parcel label)', field: 'Address read from the photo', value: '9 rue des Lilas, Saint-Denis', confidence: 0.88, needs_staff_review: false, label: 'model-read', quote: null },
    { source: 'Customer photo (parcel label)', field: 'Address against the order', value: 'same as the order address', confidence: null, needs_staff_review: false, label: 'code-verified', quote: null },
    { source: 'Carrier photo (proof of delivery)', field: 'Address read from the photo', value: '17 rue des Bleuets, Saint-Denis', confidence: 0.9, needs_staff_review: false, label: 'model-read', quote: null },
    { source: 'Carrier photo (proof of delivery)', field: 'Address against the order', value: 'different from the order address (9 rue des Lilas)', confidence: null, needs_staff_review: true, label: 'code-verified', quote: null },
    { source: 'Carrier photo (proof of delivery)', field: 'Signature present', value: true, confidence: 0.58, needs_staff_review: true, label: 'model-read', quote: null },
    { source: 'Carrier proof of delivery', field: 'Delivery location', value: 'Reception desk, Saint-Denis', confidence: null, needs_staff_review: false, label: 'carrier record', quote: null }],
  verify: ['Which record is right about whether the parcel arrived', 'An address in a photo differs from the order address', 'Model-read findings below the confidence threshold'] };
const drafts = [
  { type: 'draft', kind: 'customer_reply', case_id: 'CASE-8', order: 'FR-10508', customer: 'Yanis', text: conflict.draft_question, conflict_question: true, can_send: true },
  { type: 'draft', kind: 'carrier_claim', case_id: 'CASE-1', order: 'FR-10501', text: 'The carrier confirmed the parcel was lost.', amount_minor: 5900, currency: 'EUR', content_hash: 'b'.repeat(64), filed: false },
];
const reply = (text: string | null, cards: unknown[], suggestions: string[] = []) => ({ text, tools: [], chooser: 'rules', cards, suggestions,
  activity: [{ who: 'Copilot', what: 'chose a read tool', meta: 'rules', state: 'done' }] });
const attention = { type: 'attention', total: 14, detected_before_contact: 3, groups: [
  { label: 'Lost', count: 6 }, { label: 'Late', count: 4 }, { label: 'Not received', count: 2 }, { label: 'Evidence conflict', count: 1 }, { label: 'Other', count: 1 }],
  oldest: { case_id: 'CASE-1', order: 'FR-10501', city: 'Lyon', opened_at: '2026-12-07T08:00:00+00:00' }, cases: [] };

const incomplete = { ...investigation, case_id: 'CASE-2', order: 'FR-10502', met: 5, steps: [
  { text: 'Order specialist read payment', state: 'done', parallel: true },
  { text: 'Shipment specialist read fulfilment, carrier loss', state: 'done', parallel: true },
], unverified: ['No previous compensation', 'In stock'], can_check_missing: true };
const unchecked = { ...evidence, case_id: 'CASE-2', order: 'FR-10502', customer: 'Lucas Bernard', city: 'Nantes',
  items: [{ variant: 'wool-scarf', quantity: 1, unit_price_minor: 4500, available: null }], stock_checked: false, carrier_checked: true,
  facts: evidence.facts.map(fact => ({ ...fact, value: ['No previous compensation', 'In stock'].includes(fact.name) ? null : true })) };
const capabilities = { type: 'capabilities', title: 'What I can do', lines: [
  'Show what needs attention, grouped by kind.',
  'Investigate an order: I read the records and the carrier, check the conditions and prepare an exact proposal for you to approve.',
  'Draft customer replies and carrier claims for you to send or file.'],
  examples: [{ label: 'See what needs attention', message: 'What needs my attention today?' }, { label: 'Investigate FR-10501', message: 'Investigate FR-10501' },
    { label: 'How agent keys work', message: 'How do agent keys work?' }],
  note: 'I cannot approve, confirm or send anything: those are buttons you press.' };
const helpKeys = (screen: boolean) => ({ type: 'help', topic: 'agent_keys', title: 'Agent keys for MCP clients', notice: screen ? null : 'Only a manager can issue keys or change integrations; ask one to open this.',
  paragraphs: ['An agent key lets an assistant you already use, such as Claude Code or Claude Desktop, read your cases and drafts through the agent MCP server.',
    'A key can never approve, confirm, execute, escalate or send: those tools do not exist.'],
  links: [...(screen ? [{ kind: 'screen', label: 'Open Integrations', action: 'integrations' }] : []), { kind: 'doc', label: 'MCP clients guide', href: 'https://example.invalid/mcp-clients.md' }] });
const replyDrafts = [
  { type: 'draft', kind: 'customer_reply', case_id: 'CASE-1', order: 'FR-10501', customer: 'Camille', source: 'fixed template', text: 'Your replacement is on its way. We are sorry for the trouble.', can_send: true, content_hash: 'c'.repeat(64) },
  { type: 'draft', kind: 'customer_reply', case_id: 'CASE-3', order: 'FR-10503', customer: 'Chloé', source: 'fixed template', text: 'Your replacement is on its way. We are sorry for the trouble.', can_send: true, content_hash: 'd'.repeat(64) },
  { type: 'draft', kind: 'customer_reply', case_id: 'CASE-9', order: 'FR-10509', customer: 'Camille', source: 'fixed template', text: 'We are looking into your parcel and will write again by tomorrow.', can_send: true, content_hash: 'e'.repeat(64) },
];
export const REPLIES: Record<string, unknown> = {
  'Draft the replies': reply('3 replies drafted from fixed templates. Nothing is sent until you press Send.',
    [...replyDrafts, { type: 'send_all', count: 3, items: replyDrafts.map(({ case_id, order, content_hash }) => ({ case_id, order, content_hash })) }]),
  'What can you do for me?': reply('Here is what I can do. Pick an example or type your own.', [capabilities], ['What needs my attention today?']),
  'How do agent keys work?': reply('Here is the short version.', [helpKeys(true)], ['What needs my attention today?']),
  'Staff: how do agent keys work?': reply('Here is the short version.', [helpKeys(false)]),
  'Investigate FR-10502': reply('Investigation started. The order and shipment specialists read the records in parallel.', [incomplete, unchecked]),
  'What needs my attention today?': reply('14 delivery exceptions are open. 3 were detected before the customer contacted us.', [attention],
    ['Investigate FR-10501', 'Handle the simple lost-parcel cases', 'Why is FR-10508 different?']),
  'Investigate FR-10501': reply('Investigation started. The order and shipment specialists read the records in parallel.', [investigation, evidence, proposal]),
  'Handle the simple lost-parcel cases': reply('Checking 4 lost parcels. The approval policy is a test run, so it takes no action.', [batch],
    ['Reply to the customers and file the carrier claim']),
  'Handle them with the policy Off': reply('Checked 7 lost parcels. The approval policy is Manual: staff decide every case, so every proposal needs you.', [batchOff]),
  'Handle them with the policy On': reply('The approval policy is Automatic. It approves what is within its limits and waits for the undo window.', [batchOn]),
  'Why is FR-10508 different?': reply('The records for FR-10508 disagree, so this case needs you.', [conflict], ['Reply to the customers']),
  'Reply to the customers and file the carrier claim': reply('1 reply drafted from fixed templates. Nothing is sent until you press Send.', drafts),
  'What does the policy say about lost parcels?': reply(null, [{ type: 'policy', citations: [citation] }]),
};

// The workspace queue as the read model returns it (fictional rows; the live app reads them from the records).
const row = (n: number, order: string, customer: string, city: string, kind: string, chip: string, note: string, item: string, amount: number) => ({
  case_id: `CASE-${n}`, order, customer, city, kind, chip, note, item, amount_minor: amount, currency: 'EUR', opened_at: '2026-12-09T08:00:00+00:00' });
export const queueRows = [
  row(1, 'FR-10501', 'Camille Martin', 'Lyon', 'Lost', 'Needs you', 'Carrier says lost', 'Linen shirt', 5900),
  row(2, 'FR-10502', 'Lucas Bernard', 'Nantes', 'Lost', 'Investigating', 'Carrier says lost', 'Wool scarf', 4500),
  row(3, 'FR-10503', 'Chloé Dubois', 'Lille', 'Lost', 'Proposal ready', 'Carrier says lost', 'Canvas tote', 2900),
  row(6, 'FR-10506', 'Lucas Petit', 'Rennes', 'Late', 'Waiting', '1 day past promise', 'Linen shirt', 3900),
  row(5, 'FR-10505', 'Inès Moreau', 'Toulouse', 'Not received', 'Needs you', 'Customer says not received', 'Wool scarf', 4500),
  row(8, 'FR-10508', 'Yanis Roux', 'Saint-Denis', 'Evidence conflict', 'Needs you', 'Sources disagree', 'Linen shirt', 3900),
  { ...row(4, 'FR-10504', 'Hugo Girard', 'Marseille', 'Lost', 'Resolved', 'Carrier says lost', 'Canvas tote', 2900) },
];
export const queue = { open: 6, groups: [{ label: 'Lost', count: 3 }, { label: 'Late', count: 1 }, { label: 'Not received', count: 1 }, { label: 'Evidence conflict', count: 1 }], cases: queueRows };
const resolved = { ...proposal, status: 'approved', approved_by: 'operator', approved_at: '2026-12-09T09:50:00+00:00', operation_id: 'OP-1', created: true };
const customerReply = { type: 'draft', kind: 'customer_reply', case_id: 'CASE-1', order: 'FR-10501', customer: 'Camille', source: 'fixed template',
  text: 'Your replacement is on its way. We are sorry for the trouble.', can_send: true, content_hash: 'c'.repeat(64) };
const claimDraft = { type: 'draft', kind: 'carrier_claim', case_id: 'CASE-1', order: 'FR-10501', source: 'fixed template', text: 'The carrier confirmed the parcel was lost.',
  amount_minor: 5900, currency: 'EUR', content_hash: 'b'.repeat(64), filed: false };

export async function mockApi(page: Page) {
  const json = (route: Route, body: unknown, status = 200) => route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) });
  await page.route('**/demo-api/session', route => route.fulfill({ status: 404, body: '' }));
  await page.route('**/api/**', async route => {
    const url = new URL(route.request().url());
    const path = url.pathname;
    if (path === '/api/copilot/context') return json(route, { username: 'operator', role: 'approver', store_name: 'Maison Paris', policy_mode: 'shadow', trace_url: 'https://example.invalid/trace', integrations: true });
    if (path === '/api/conversations') return json(route, { id: 'CHAT-1', selected_case_id: null }, 201);
    if (path.endsWith('/copilot')) {
      const message = route.request().postDataJSON().message as string;
      if (message === 'Break something') return json(route, { detail: 'unavailable' }, 503);
      return json(route, REPLIES[message] ?? reply('I can show what needs attention.', []));
    }
    if (path === '/api/copilot/queue') return json(route, queue);
    if (path.startsWith('/api/copilot/cases/')) {
      if (path.includes('CASE-4')) return json(route, { activity, cards: [investigation, evidence, resolved], drafts: [customerReply, claimDraft] });
      if (path.includes('CASE-8')) return json(route, { activity, cards: [conflict], drafts: [] });
      return json(route, { activity, drafts: [],
        cards: path.includes('CASE-2') ? [incomplete, unchecked] : [investigation, evidence, proposal] });
    }
    if (path === '/api/cases/CASE-8/ask-customer-photo') return json(route, { status: 'sent' });
    if (path === '/api/cases/CASE-8/escalate') return json(route, { status: 'escalated' });
    if (path === '/api/copilot/send-drafts') return json(route, { results: route.request().postDataJSON().drafts.map((d: { case_id: string }) => ({ case_id: d.case_id, status: 'sent' })) });
    if (path.startsWith('/api/copilot/batches/')) return json(route, batches[path.split('/').pop()!]);
    if (path === '/api/approval-policy') return json(route, { policy: { version: 2, mode: 'shadow', rules: { actions: ['replace', 'refund'], limit_minor: 3000, undo_minutes: 10 } },
      shadow: { statistics: { reviewed: 18, agreed: 18, unsafe: 0, minimum_reviewed: 50 } } });
    return json(route, { detail: 'not mocked' }, 404);
  });
}

// A small stateful stand-in for the integrations routes. Fictional values; secrets are fake.
export async function mockIntegrations(page: Page, { manager = true } = {}) {
  const json = (route: Route, body: unknown, status = 200) => route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) });
  const agents: Record<string, unknown>[] = [
    { id: 'KEY-1a2b3c4d', label: 'Claude Code on my laptop', scopes: ['read'], daily_investigations: 10, calls_per_minute: 60, created_by: 'operator', created_at: '2026-12-08T09:00:00+00:00', revoked_at: null },
    { id: 'KEY-5e6f7a8b', label: 'Old test key', scopes: ['read', 'investigate'], daily_investigations: 5, calls_per_minute: 60, created_by: 'operator', created_at: '2026-12-01T09:00:00+00:00', revoked_at: '2026-12-02T09:00:00+00:00' },
  ];
  const intake: Record<string, unknown>[] = [{ id: 'ik_0123456789ab', label: 'Helpdesk', created_by: 'operator', created_at: '2026-12-08T09:30:00+00:00', revoked_at: null }];
  let settings = { webhook_url: 'https://helpdesk.example.invalid/hooks/decisionops', auto_investigate: false, auto_daily_cap: 10, webhook_secret: 'whsec_FICTIONAL0000' };
  const deliveries = [
    { id: 'D3', event: 'proposal.ready', status: 'pending', attempts: 1, max_attempts: 8, last_error: 'HTTP 503', created_at: '2026-12-09T09:58:00+00:00', delivered_at: null },
    { id: 'D2', event: 'case.opened', status: 'delivered', attempts: 1, max_attempts: 8, last_error: null, created_at: '2026-12-09T09:40:00+00:00', delivered_at: '2026-12-09T09:40:01+00:00' },
    { id: 'D1', event: 'case.needs_triage', status: 'failed', attempts: 8, max_attempts: 8, last_error: 'connection refused', created_at: '2026-12-08T17:00:00+00:00', delivered_at: null },
  ];
  const calls: string[] = [];
  await page.route('**/api/copilot/context', route => json(route, { username: manager ? 'operator' : 'agent', role: manager ? 'approver' : 'staff', store_name: 'Maison Paris', policy_mode: 'shadow', trace_url: null, integrations: manager }));
  await page.route(url => /^\/api\/(agent-keys|integrations)/.test(url.pathname), async route => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    calls.push(`${request.method()} ${path}`);
    if (!manager) return json(route, { detail: 'forbidden' }, 403);
    if (path === '/api/agent-keys' && request.method() === 'GET') return json(route, { keys: agents });
    if (path === '/api/agent-keys') {
      const body = request.postDataJSON();
      agents.push({ id: 'KEY-9c8d7e6f', label: body.label, scopes: body.can_investigate ? ['read', 'investigate'] : ['read'], daily_investigations: body.daily_investigations, calls_per_minute: 60, created_by: 'operator', created_at: '2026-12-09T10:00:00+00:00', revoked_at: null });
      return json(route, { id: 'KEY-9c8d7e6f', label: body.label, secret: 'dok_FICTIONAL_secret_shown_once_0000' }, 201);
    }
    const revoke = path.match(/^\/api\/agent-keys\/([^/]+)\/revoke$/);
    if (revoke) { const key = agents.find(k => k.id === revoke[1])!; key.revoked_at = '2026-12-09T10:01:00+00:00'; return json(route, { id: key.id, revoked: true }); }
    const scope = path.match(/^\/api\/agent-keys\/([^/]+)\/scope$/);
    if (scope) { const key = agents.find(k => k.id === scope[1])!; key.scopes = request.postDataJSON().can_investigate ? ['read', 'investigate'] : ['read']; return json(route, { id: key.id }); }
    if (path === '/api/integrations/keys' && request.method() === 'GET') return json(route, { keys: intake });
    if (path === '/api/integrations/keys') {
      intake.push({ id: 'ik_aaaaaaaaaaaa', label: request.postDataJSON().label, created_by: 'operator', created_at: '2026-12-09T10:00:00+00:00', revoked_at: null });
      return json(route, { id: 'ik_aaaaaaaaaaaa', label: request.postDataJSON().label, signing_secret: 'isk_FICTIONAL_signing_secret_0000' }, 201);
    }
    const intakeRevoke = path.match(/^\/api\/integrations\/keys\/([^/]+)\/revoke$/);
    if (intakeRevoke) { (intake.find(k => k.id === intakeRevoke[1])!).revoked_at = '2026-12-09T10:01:00+00:00'; return json(route, { revoked: true }); }
    if (path === '/api/integrations/settings' && request.method() === 'GET') return json(route, settings);
    if (path === '/api/integrations/settings') { settings = { ...settings, ...request.postDataJSON() }; return json(route, settings); }
    if (path === '/api/integrations/deliveries') return json(route, { deliveries });
    return json(route, { detail: 'not mocked' }, 404);
  });
  return calls;
}
