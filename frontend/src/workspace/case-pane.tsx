import {
  euros,
  type Card, type CaseView, type ConflictCard, type EvidenceCard, type InvestigationCard, type ProposalCard, type QueueRow, type Request,
} from "../copilot/api";
import { Cite, Draft, Proposal, Tag, itemName } from "../copilot/cards";
import { Chip } from "./queue";
import { ConflictView } from "./conflict-view";
import { Icon } from "./icons";
import { openedAgo } from "./time";

type Props = {
  request: Request;
  row: QueueRow;
  view: CaseView | null;
  error: string | null;
  retry: () => void;
  changes: { names: Set<string>; since: string } | null;
  refresh: (caseId: string) => Promise<Card[]>;
  ask: (text: string) => void;
  now: number;
};

const find = <T extends Card["type"]>(cards: Card[], type: T) => cards.find(card => card.type === type) as Extract<Card, { type: T }> | undefined;
const first = (name: string | null) => (name ?? "").split(" ")[0];
const day = (iso: string) => new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "short", timeZone: "Europe/Paris" }).format(new Date(iso));

function Tile({ icon, title, rows, flag, name, changed }: { icon: string; title: string; rows: [string, string][]; flag?: string; name: string; changed: boolean }) {
  return <section className={"ws-tile" + (changed ? " changed" : "")} aria-label={title} data-tile={name}>
    <h3><Icon name={icon} />{title}{changed && <span className="ws-new">New</span>}{flag && <span className="ws-flag">{flag}</span>}</h3>
    <dl>{rows.map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}</dl>
  </section>;
}

function Eligibility({ evidence, investigation, changed }: { evidence?: EvidenceCard; investigation?: InvestigationCard; changed: boolean }) {
  const facts = evidence?.facts ?? [];
  const met = facts.filter(fact => fact.value === true).length;
  const total = facts.length || investigation?.conditions || 0;
  return <section className={"ws-card ws-elig" + (changed ? " changed" : "")} aria-label="Eligibility" data-tile="eligibility">
    <h3><Icon name="shield" />Eligibility{changed && <span className="ws-new">New</span>}
      {facts.length > 0 && <span className={"ws-met" + (met === total ? " all" : "")}>{met} of {total} met</span>}</h3>
    {facts.length > 0
      ? <><p className="ws-sub"><Icon name="code" size={13} />{total} conditions, checked in code{evidence && !evidence.evidence_current && !evidence.recorded_at_creation ? " · refresh before relying on them" : ""}</p>
        <ul className="ws-conditions">{facts.map(fact => <li key={fact.name} className={fact.value === true ? "ok" : fact.value === false ? "no" : "unknown"}>
          <span className="mark" aria-hidden="true"><Icon name={fact.value === true ? "check" : fact.value === false ? "x" : "clock"} size={14} /></span>
          {fact.name}{fact.value === null && <small> not checked yet</small>}</li>)}</ul></>
      : investigation?.steps.length
        ? <ul className="ws-conditions steps">{investigation.steps.map(step => <li key={step.text} className={step.state === "done" ? "ok" : "running"}>
          <span className="mark"><Icon name={step.state === "done" ? "check" : "spinner"} size={14} /></span>{step.text}</li>)}</ul>
        : <p className="ws-sub">Not checked yet.</p>}
  </section>;
}

function Decision({ evidence, investigation, row, ask }: { evidence?: EvidenceCard; investigation?: InvestigationCard; row: QueueRow; ask: (text: string) => void }) {
  const failed = (evidence?.facts ?? []).filter(fact => fact.value === false).map(fact => fact.name);
  const unknown = (evidence?.facts ?? []).filter(fact => fact.value === null).map(fact => fact.name);
  if (investigation?.state === "running") return <section className="ws-card ws-wait" aria-label="Waiting for the checks">
    <h3><Icon name="spinner" />Waiting for the checks</h3>
    <p>A proposal appears here when every condition is checked. You approve it here, never in the chat.</p></section>;
  if (!investigation || investigation.state === "not_started") return <section className="ws-card ws-wait" aria-label="No proposal yet">
    <h3>No proposal yet</h3>
    <p>Ask the Copilot to investigate, or check the conditions yourself. Any proposal waits here until you approve it.</p>
    <button className="cp-btn" onClick={() => ask(`Investigate ${row.order}`)}>Ask the Copilot to investigate</button></section>;
  return <section className="ws-card ws-needs" aria-label="Needs you">
    <h3><Icon name="user" />{failed.length ? `${failed[0]}: needs you` : unknown.length ? "Some checks are missing" : "Needs you"}</h3>
    <p>{failed.length
      ? `${failed.length === 1 ? "One condition" : failed.length + " conditions"} did not pass (${failed.join(", ")}). No proposal is prepared when a condition fails. The decision is yours.`
      : unknown.length ? `${unknown.join(", ")} ${unknown.length === 1 ? "has" : "have"} not been checked yet, so no proposal is prepared.`
        : "The investigation finished without a proposal. The decision is yours."}</p>
    <button className="cp-btn" onClick={() => ask(`Why does ${row.order} need me?`)}>Ask the Copilot why</button></section>;
}

export function CasePane({ request, row, view, error, retry, changes, refresh, ask, now }: Props) {
  const cards = view?.cards ?? [];
  const evidence = find(cards, "evidence"), investigation = find(cards, "investigation"), proposal = find(cards, "proposal") as ProposalCard | undefined;
  const conflict = find(cards, "conflict") as ConflictCard | undefined;
  const changed = (name: string) => !!changes?.names.has(name);
  const carrier = evidence?.carrier && !Array.isArray(evidence.carrier) ? evidence.carrier : null;
  const item = evidence?.items[0];
  const created = !!proposal?.created;
  return <article className="ws-case" aria-label={"Case " + row.order}>
    <header className="ws-case-head">
      <div>
        <h1>{row.order} <span className="ws-kind">{row.kind}</span></h1>
        <p className="ws-sub">{[row.customer, row.city, row.item, row.amount_minor !== null ? euros(row.amount_minor, row.currency ?? "EUR") : null].filter(Boolean).join(" · ")}</p>
      </div>
      <div className="ws-case-state"><Chip chip={row.chip} /><span>{openedAgo(row.opened_at, now)}</span></div>
    </header>
    {error && <div className="ws-banner bad" role="alert">{error}<button className="cp-btn small" onClick={retry}>Retry</button></div>}
    {!view && !error && <p className="ws-sub" role="status">Loading the case…</p>}
    {changes && changes.names.size > 0 && <div className="ws-banner info" role="status"><Icon name="clock" size={15} />
      {changes.names.size} thing{changes.names.size === 1 ? "" : "s"} changed since {changes.since}. They are highlighted below.</div>}
    {created && <div className="ws-banner good" role="status"><Icon name="check" size={15} />
      Resolved. {proposal!.action === "refund" ? "A refund was recorded" : `A replacement${item ? " " + itemName(item.variant) : ""} is on its way`}{first(row.customer) ? ` to ${first(row.customer)}` : ""}.</div>}
    {conflict && <div className="ws-banner warn" role="status"><Icon name="alert" size={15} />The sources disagree. A person decides this case.</div>}
    {view && <>
      {conflict ? <ConflictView card={conflict} request={request} refreshCase={() => void refresh(row.case_id)} /> : <>
        <div className="ws-tiles">
          {evidence && <Tile name="order" icon="order" title="Order" changed={false} rows={[
            ["Item", item ? `${itemName(item.variant)}${item.quantity > 1 ? " × " + item.quantity : ""}` : "—"],
            ["Price", item ? euros(item.unit_price_minor * item.quantity, evidence.currency) : "—"],
            ["Ship to", evidence.city ?? "—"]]} />}
          {evidence && <Tile name="carrier" icon="carrier" title="Carrier" changed={changed("carrier")} rows={[
            ["Status", carrier ? `${carrier.status[0].toUpperCase() + carrier.status.slice(1)}, ${day(carrier.at)}` : "Not read by the investigation yet"],
            ["Source", carrier ? "Verified carrier event" : "—"],
            ["Stock", item?.available != null ? (item.available > 0 ? `${item.available} available` : "Out of stock") : "Not checked yet"]]} />}
        </div>
        <div className="ws-main">
          <Eligibility evidence={evidence} investigation={investigation} changed={changed("eligibility")} />
          {proposal
            ? <section className={"ws-card ws-proposal" + (changed("proposal") ? " changed" : "")} aria-label="Proposal" data-tile="proposal">
              <p className="ws-eyebrow"><Icon name="robot" size={15} /><span>Proposed after the investigation</span>{changed("proposal") && <span className="ws-new">New</span>}
                {item && <b className="ws-amount">{euros(item.unit_price_minor * item.quantity, evidence!.currency)}</b>}</p>
              <Proposal card={proposal} request={request} refresh={refresh} />
              {evidence?.citation && <Cite citation={evidence.citation} />}
            </section>
            : <Decision evidence={evidence} investigation={investigation} row={row} ask={ask} />}
        </div>
      </>}
      {(view.drafts ?? []).length > 0 && <div className="ws-drafts">
        {(view.drafts ?? []).map(draft => <div key={draft.kind + draft.content_hash} className="ws-draft">
          <p className="ws-eyebrow">{draft.kind === "carrier_claim" ? "Carrier claim" : "Customer reply"}
            <Tag tone="green">{draft.source === "fixed template" || draft.kind === "carrier_claim" ? "Built by code from the case's records" : "Draft"}</Tag></p>
          <Draft card={draft} request={request} /></div>)}
      </div>}
    </>}
  </article>;
}
