// Presentation data for the fictional shop. The order API supplies ownership and parcel status.
const tote = { name: 'Canvas tote', image: '/account/tote.webp', price: 29 };
const pouch = { name: 'Leather pouch', image: '', price: 29 };
const records: Record<string, { number: number; date: string }> = {
  LYON: { number: 10482, date: '12 Nov' },
  CONFLICT: { number: 10479, date: '10 Nov' },
  OVERDUE: { number: 10486, date: '13 Nov' },
  RETURN: { number: 10491, date: '9 Nov' },
  'RETURN-EXPIRED': { number: 10358, date: '8 Oct' },
  SPLIT: { number: 10475, date: '8 Nov' },
  ONTIME: { number: 10471, date: '5 Nov' },
  SAINTDENIS: { number: 10470, date: '4 Nov' },
  NONRECEIPT: { number: 10472, date: '6 Nov' },
  HISTORY: { number: 10476, date: '8 Nov' },
  REPLACED: { number: 10477, date: '9 Nov' },
  OUTAGE: { number: 10481, date: '11 Nov' },
  FLIGHT: { number: 10488, date: '14 Nov' },
};
export function orderNumber(id: string) {
  return records[id] ? '#FR-' + records[id].number : id;
}
export function orderDetails(id: string) {
  const items = id === 'RETURN' ? [tote, pouch] : id === 'SPLIT' ? [tote, tote] : [tote];
  return records[id] ? { ...records[id], items, total: items.reduce((sum, item) => sum + item.price, 0) } : null;
}
export const currency = new Intl.NumberFormat('en-IE', { style: 'currency', currency: 'EUR' });

export function customerOrderReferences(text: string) {
  return Object.keys(records).sort((a, b) => b.length - a.length).reduce(
    (copy, id) => copy.replace(new RegExp(`(?<![\\w-])${id}(?![\\w-])`, 'g'), orderNumber(id)),
    text,
  );
}

const orderIdsByNumber = new Map(Object.entries(records).map(([id, row]) => [String(row.number), id]));

export function internalOrderReferences(text: string) {
  let unknown = false;
  const message = text.replace(/#FR-(\d+)\b/gi, (reference, number: string) => {
    const id = orderIdsByNumber.get(number);
    if (!id) unknown = true;
    return id ?? reference;
  });
  return unknown ? null : message;
}
