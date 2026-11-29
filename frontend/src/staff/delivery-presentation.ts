// Display names for existing fictional orders. Case and order IDs stay bound on the server.
const camilleOrders = new Set(["LYON", "CONFLICT", "HISTORY", "ONTIME", "NONRECEIPT", "SPLIT", "RETURN", "RETURN-EXPIRED"]);
const alexOrders = new Set(["OVERDUE", "OUTAGE", "FLIGHT", "REPLACED", "SAINTDENIS"]);

export function customerForOrder(id: string) {
  if (camilleOrders.has(id)) return "Camille Martin";
  if (alexOrders.has(id)) return "Alex Bernard";
  return "Customer unavailable";
}

const shipmentCities: Record<string, string> = {
  LYON: "Lyon", CONFLICT: "Saint-Denis", OVERDUE: "Lille", SPLIT: "Nantes",
  HISTORY: "Paris", ONTIME: "Paris", NONRECEIPT: "Marseille", OUTAGE: "Lille",
  FLIGHT: "Nantes", REPLACED: "Marseille", SAINTDENIS: "Saint-Denis",
};
export function cityForOrder(id: string) { return shipmentCities[id]; }
