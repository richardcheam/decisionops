import { useState } from "react";
import type { Queue, QueueRow } from "../copilot/api";
import { Icon } from "./icons";
import { age } from "./time";

const CHIP_CLASS: Record<QueueRow["chip"], string> = {
  "Needs you": "needs", Investigating: "working", "Proposal ready": "ready", Waiting: "waiting", Resolved: "done",
};

export function Chip({ chip }: { chip: QueueRow["chip"] }) {
  return <span className={"ws-chip " + CHIP_CLASS[chip]}>
    {chip === "Resolved" && <Icon name="check" size={13} />}
    {chip === "Waiting" && <Icon name="clock" size={13} />}
    {chip === "Needs you" && <i aria-hidden="true" className="dot" />}
    {chip === "Investigating" && <Icon name="spinner" size={13} />}
    {chip === "Proposal ready" && <i aria-hidden="true" className="dot" />}
    {chip}</span>;
}

export function QueuePane({ queue, selected, onSelect, now }: { queue: Queue | null; selected: string | null; onSelect: (row: QueueRow) => void; now: number }) {
  const [filter, setFilter] = useState<string | null>(null);
  const needle = (filter ?? "").trim().toLowerCase();
  const rows = (queue?.cases ?? []).filter(row => !needle || `${row.order} ${row.customer ?? ""} ${row.city} ${row.item ?? ""}`.toLowerCase().includes(needle));
  const kinds = Array.from(new Set(rows.map(row => row.kind)));
  return <nav className="ws-queue" aria-label="Queue">
    <div className="ws-queue-head">
      <h2>Queue</h2>
      <span className="ws-count">{queue ? `${queue.open} open` : "…"}</span>
      <button className="ws-iconbtn" aria-label="Search the queue" aria-pressed={filter !== null} onClick={() => setFilter(filter === null ? "" : null)}><Icon name="search" /></button>
    </div>
    {filter !== null && <input className="ws-search" autoFocus aria-label="Filter the queue" placeholder="Order, customer or city" value={filter} onChange={event => setFilter(event.target.value)} />}
    {queue && !rows.length && <p className="ws-empty">{needle ? "No case matches." : "Nothing is open. New exceptions appear here."}</p>}
    {kinds.map(kind => {
      const group = rows.filter(row => row.kind === kind);
      return <section key={kind} aria-label={kind}>
        <h3 className="ws-group">{kind} · {group.filter(row => row.chip !== "Resolved").length}</h3>
        <ul>{group.map(row => <li key={row.case_id}>
          <button className={"ws-row" + (row.case_id === selected ? " selected" : "") + (row.chip === "Resolved" ? " resolved" : "")}
            aria-current={row.case_id === selected ? "true" : undefined} data-case={row.order} onClick={() => onSelect(row)}>
            <span className="ws-row-top"><b>{row.order}</b> <span>{(row.customer ?? "").split(" ")[0]}</span><span className="ws-age">{age(row.opened_at, now)}</span></span>
            <span className="ws-row-bottom"><span className="ws-note">{row.note}</span><Chip chip={row.chip} /></span>
          </button>
        </li>)}</ul>
      </section>;
    })}
  </nav>;
}
