import { useState, type CSSProperties } from "react";
import "./parcel-tracker.css";

const steps = ["Shipped", "In transit", "Out for delivery", "Delivered"];
const zone = "Europe/Paris";
const dayFormat = new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "short", timeZone: zone });
const clockFormat = new Intl.DateTimeFormat("en-GB", { hour: "2-digit", minute: "2-digit", timeZone: zone });
const calendarFormat = new Intl.DateTimeFormat("en-CA", { year: "numeric", month: "2-digit", day: "2-digit", timeZone: zone });

export type ParcelTracking = {
  shipment_id: string;
  status?: string | null;
  promised_at?: string | null;
  carrier_events?: { status: string; event_at: string; verified: boolean }[];
  conflict?: boolean;
  itemName?: string;
  checkingReplacement?: boolean;
  // What the shop has done about a lost parcel, from the case record (the same source as the order's status tag).
  resolution?: ParcelResolution | null;
};
export type ParcelResolution = "replacement_created" | "replacement_shipped" | "refund_issued" | "voucher_issued";

// The banner for a lost parcel that the shop has since resolved. The step stays "Marked lost".
const RESOLVED: Record<ParcelResolution, { status: string; detail: string }> = {
  replacement_created: { status: "A replacement is being prepared", detail: "We’ll update you when it ships." },
  replacement_shipped: { status: "A replacement is on its way", detail: "Your replacement has shipped." },
  refund_issued: { status: "Refund issued", detail: "The shop has refunded this parcel." },
  voucher_issued: { status: "Voucher issued", detail: "The shop has issued a voucher for this parcel." },
};

function statusToStep(status?: string | null) {
  switch (status?.trim().toLowerCase().replace(/[ -]+/g, "_")) {
    case "dispatched":
    case "shipped": return 0;
    case "in_transit":
    case "lost": return 1;
    case "out_for_delivery": return 2;
    case "delivered": return 3;
    default: return null;
  }
}

function dateValue(value?: string | null) {
  const epoch = value ? Date.parse(value) : NaN;
  return Number.isFinite(epoch) ? new Date(epoch) : null;
}

function calendarDay(date: Date) {
  const parts = calendarFormat.formatToParts(date);
  const get = (name: string) => Number(parts.find(part => part.type === name)?.value);
  return Date.UTC(get("year"), get("month") - 1, get("day")) / 86_400_000;
}

export function parcelPresentation(parcel: ParcelTracking, now = new Date()) {
  const events = (parcel.carrier_events ?? []).map(event => ({ ...event, date: dateValue(event.event_at) }))
    .filter(event => event.verified && event.date !== null && statusToStep(event.status) !== null)
    .sort((a, b) => b.date!.getTime() - a.date!.getTime());
  const lost = events.find(event => event.status === "lost");
  const delivered = events.find(event => statusToStep(event.status) === 3);
  const status = parcel.status ?? events[0]?.status;
  const promised = dateValue(parcel.promised_at);
  const lastProgress = events.find(event => event.status !== "lost" && statusToStep(event.status) !== 3 &&
    (!lost || event.date! <= lost.date!));
  const step = statusToStep(status);
  const item = parcel.itemName ? "Your " + parcel.itemName : "Your parcel";

  if (parcel.conflict || (lost && delivered) || status === "carrier_conflict") return {
    step: delivered ? 3 : step, tone: "warning", lost: false, icon: "?",
    status: "Carriers disagree", sentence: "The carrier’s tracking updates disagree.",
    detail: "Check with the shop before relying on the tracking status.",
  };
  if (status === "lost" || (parcel.status == null && lost)) {
    const resolved = parcel.resolution ? RESOLVED[parcel.resolution] : null;
    return {
      step: statusToStep(lastProgress?.status) ?? 1, tone: resolved ? "ok" : "lost", lost: true, icon: resolved ? "✓" : "×",
      status: "Marked lost" + (lost?.date ? " · " + dayFormat.format(lost.date) : ""),
      sentence: resolved ? resolved.status + "." : "The carrier marked this parcel lost.",
      detail: resolved ? resolved.detail
        : parcel.checkingReplacement ? "We’re checking if it can be replaced." : "The shop can check whether it can be replaced.",
    };
  }
  if (step === 3 || (parcel.status == null && delivered)) return {
    step: 3, tone: "delivered", lost: false, icon: "✓",
    status: "Delivered" + (delivered?.date ? " · " + dayFormat.format(delivered.date) + ", " + clockFormat.format(delivered.date) : ""),
    sentence: item + " was delivered.", detail: "Delivery confirmed by the carrier.",
  };
  if (promised && promised < now) {
    const late = Math.max(0, calendarDay(now) - calendarDay(promised));
    const duration = late === 0 ? "Late today" : late + (late === 1 ? " day late" : " days late");
    return { step, tone: "warning", lost: false, icon: "?", status: (step === null ? "" : steps[step] + " · ") + duration,
      sentence: item + " is overdue.", detail: "Promised " + dayFormat.format(promised) + ". Late doesn’t mean lost yet." };
  }
  if (step === null) return { step, tone: "unknown", lost: false, icon: "?", status: "Tracking update unavailable",
    sentence: "We’re waiting for a carrier update.", detail: "Delivery time unavailable." };

  const today = promised && calendarDay(promised) === calendarDay(now);
  return {
    step, tone: "progress", lost: false, icon: "truck", status: steps[step],
    sentence: promised ? item + (today ? " is due today." : " is due " + dayFormat.format(promised) + ".") :
      item + " is on its way.",
    detail: promised ? (today ? "Today" : dayFormat.format(promised)) + ", before " + clockFormat.format(promised) :
      "Delivery time unavailable.",
  };
}

function TrackerGlyph({ glyph }: { glyph: string }) {
  if (glyph !== "truck") return <span>{glyph}</span>;
  return <svg viewBox="0 0 18 14" fill="none" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round">
    <path d="M1 2h9v8H1zM10 5h4l2.5 3V10H10" />
    <circle cx="4.5" cy="11" r="1.5" fill="white" />
    <circle cx="13" cy="11" r="1.5" fill="white" />
  </svg>;
}

export function ParcelTracker({ parcel, size, action }: {
  parcel: ParcelTracking; size: "full" | "compact";
  action?: { label: string; run: () => void; disabled?: boolean };
}) {
  const [copyMessage, setCopyMessage] = useState("");
  const [animate, setAnimate] = useState(true);
  const view = parcelPresentation(parcel);
  const marker = view.step === null ? 0 : (view.step + 0.5) * 25;
  const fill = view.tone === "delivered" ? 100 : marker;
  const id = parcel.shipment_id;
  const shortened = id.length > 22 ? id.slice(0, 10) + "…" + id.slice(-7) : id;
  const actionButton = action && <button type="button" className="parcel-tracker-action" onClick={action.run}
    disabled={action.disabled}>{action.label}</button>;

  async function copyParcel() {
    try {
      await navigator.clipboard.writeText(id);
      setCopyMessage("Copied");
    } catch {
      setCopyMessage("Could not copy");
    }
  }

  return <section className="parcel-tracker" data-size={size} data-tone={view.tone} data-lost={view.lost || undefined} aria-label="Parcel tracking"
    style={{ "--parcel-marker": marker + "%", "--parcel-fill": fill + "%" } as CSSProperties}>
    {size === "full" && <div className="parcel-tracker-reference">
      <span>Parcel <code title={id}>{shortened}</code></span>
      <button type="button" aria-label="Copy parcel number" title="Copy parcel number" onClick={() => void copyParcel()}>⧉</button>
      <small role="status">{copyMessage}</small>
    </div>}
    <div className="parcel-tracker-graphic">
      <div className="parcel-tracker-track" aria-hidden="true">
        <span data-animate={animate || undefined} onAnimationEnd={() => setAnimate(false)} />
      </div>
      {view.step !== null && <span className="parcel-tracker-marker" aria-hidden="true"><TrackerGlyph glyph={view.icon} /></span>}
    </div>
    <ol className="parcel-tracker-steps" aria-label="Delivery steps">
      {steps.map((label, index) => <li key={label} aria-current={view.step === index ? "step" : undefined}
        data-skipped={view.lost && view.step !== null && index > view.step ? true : undefined}>{view.lost && view.step === index ? "Marked lost" : label}</li>)}
    </ol>
    <span className="support-sr">{view.step === null ? view.status :
      "Step " + (view.step + 1) + " of 4: " + view.status.replace(" · ", ", ")}</span>
    <div className="parcel-tracker-summary">
      <strong>{view.step === null && <span aria-hidden="true">? </span>}{view.status}</strong>{size === "compact" && actionButton}
    </div>
    {size === "full" && <>
      <p>{view.sentence}</p>
      <div className="parcel-tracker-info">
        <div><span>{view.tone === "progress" ? "Arrives" : "Delivery update"}</span><strong>{view.detail}</strong></div>
        {actionButton}
      </div>
    </>}
  </section>;
}
