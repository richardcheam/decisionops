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
const evidence = { type: 'evidence', case_id: 'CASE-1', order: 'FR-10501', customer: 'Camille Martin', city: 'Lyon', currency: 'EUR',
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
const batch = { type: 'batch', batch_id: 'BATCH-SHADOW', policy: policy('shadow'), agreement: { reviewed: 18, agreed: 18, unsafe: 0 }, ...groups,
  ready: [ready(1, true), ready(2, true), ready(3, true), ready(4, false, 'value outside policy')], needs_you: [blocked] };
const batchOff = { type: 'batch', batch_id: 'BATCH-OFF', policy: policy('off'), agreement: { reviewed: 0, agreed: 0, unsafe: 0 }, ...groups,
  ready: [ready(1, false), ready(2, false), ready(3, false), ready(4, false)], incomplete: [incompleteRow], needs_you: [blocked] };
const batchOn = { type: 'batch', batch_id: 'BATCH-ON', policy: policy('on'), agreement: { reviewed: 18, agreed: 18, unsafe: 0 }, ...groups, finished: false,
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
export const REPLIES: Record<string, unknown> = {
  'Investigate FR-10502': reply('Investigation started. The order and shipment specialists read the records in parallel.', [incomplete, unchecked]),
  'What needs my attention today?': reply('14 delivery exceptions are open. 3 were detected before the customer contacted us.', [attention],
    ['Investigate FR-10501', 'Handle the simple lost-parcel cases', 'Why is FR-10508 different?']),
  'Investigate FR-10501': reply('Investigation started. The order and shipment specialists read the records in parallel.', [investigation, evidence, proposal]),
  'Handle the simple lost-parcel cases': reply('Checking 4 lost parcels. The approval policy is in Shadow, so it only recommends.', [batch],
    ['Reply to the customers and file the carrier claim']),
  'Handle them with the policy Off': reply('Checked 7 lost parcels. The approval policy is Off, so every proposal needs you.', [batchOff]),
  'Handle them with the policy On': reply('The approval policy is On. It approves what is within its limits and waits for the undo window.', [batchOn]),
  'Why is FR-10508 different?': reply('The records for FR-10508 disagree, so this case needs you.', [conflict], ['Reply to the customers']),
  'Reply to the customers and file the carrier claim': reply('1 reply drafted from fixed templates. Nothing is sent until you press Send.', drafts),
  'What does the policy say about lost parcels?': reply(null, [{ type: 'policy', citations: [citation] }]),
};

export async function mockApi(page: Page) {
  const json = (route: Route, body: unknown, status = 200) => route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) });
  await page.route('**/demo-api/session', route => route.fulfill({ status: 404, body: '' }));
  await page.route('**/api/**', async route => {
    const url = new URL(route.request().url());
    const path = url.pathname;
    if (path === '/api/copilot/context') return json(route, { username: 'operator', role: 'approver', store_name: 'Maison Paris', policy_mode: 'shadow', trace_url: 'https://example.invalid/trace' });
    if (path === '/api/conversations') return json(route, { id: 'CHAT-1', selected_case_id: null }, 201);
    if (path.endsWith('/copilot')) {
      const message = route.request().postDataJSON().message as string;
      if (message === 'Break something') return json(route, { detail: 'unavailable' }, 503);
      return json(route, REPLIES[message] ?? reply('I can show what needs attention.', []));
    }
    if (path.startsWith('/api/copilot/cases/')) return json(route, { activity,
      cards: path.includes('CASE-2') ? [incomplete, unchecked] : [investigation, evidence, proposal] });
    if (path === '/api/cases/CASE-8/ask-customer-photo') return json(route, { status: 'sent' });
    if (path.startsWith('/api/copilot/batches/')) return json(route, batches[path.split('/').pop()!]);
    if (path === '/api/approval-policy') return json(route, { policy: { version: 2, mode: 'shadow', rules: { actions: ['replace', 'refund'], limit_minor: 3000, undo_minutes: 10 } },
      shadow: { statistics: { reviewed: 18, agreed: 18, unsafe: 0 } } });
    return json(route, { detail: 'not mocked' }, 404);
  });
}
