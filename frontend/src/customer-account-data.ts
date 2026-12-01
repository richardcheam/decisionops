const tote = { name: 'Canvas tote', image: '/account/tote.webp' };
const products: Record<string, { name: string; image: string }> = {
  'canvas-tote': tote,
  'demo-tote': tote,
  'leather-pouch': { name: 'Leather pouch', image: '/account/leather-pouch.webp' },
  'linen-shirt': { name: 'Linen shirt', image: '/account/linen-shirt.webp' },
};

export type AccountOrderLine = { variant_id: string; quantity: number; unit_price_minor: number };
export type PublicOrderNumber = { id: string; display_number?: string | null };

export function productName(variant: string) {
  return products[variant]?.name;
}

export function orderDetails(lines: AccountOrderLine[] = []) {
  const items = lines.flatMap(line => Array.from({ length: line.quantity }, () => ({
    name: productName(line.variant_id) ?? 'Order item',
    image: products[line.variant_id]?.image ?? '',
    price: line.unit_price_minor / 100,
  })));
  return { items, total: items.reduce((sum, item) => sum + item.price, 0) };
}

export const currency = new Intl.NumberFormat('en-IE', { style: 'currency', currency: 'EUR' });

export function orderNumbers(orders: PublicOrderNumber[]) {
  const byId = new Map(orders.flatMap(order => order.display_number ? [[order.id, order.display_number]] : []));
  return {
    orderNumber: (id: string) => byId.get(id) ?? id,
    customerOrderReferences(text: string) {
      return Array.from(byId).sort(([a], [b]) => b.length - a.length).reduce((copy, [id, number]) => {
        const literal = id.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
        return copy.replace(new RegExp(`(?<![\\w-])${literal}(?![\\w-])`, 'g'), number);
      }, text);
    },
  };
}
