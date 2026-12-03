import {useEffect, useState} from "react";
import {Dialog} from "./dialog";

type Request = <T>(path: string, body?: unknown) => Promise<T>;
type Metrics = {
  detected_before_contact: number;
  resolved: number;
  auto_resolved: number;
  auto_resolved_share: number | null;
  median_resolution_seconds: number | null;
  claims_filed: number;
  claims_accepted: number;
  recovered_minor: number;
};
type Insights = {
  summary: {text: string};
  groups: {week: string; city: string; carrier: string; parcels: number; lost_rate: string; damaged_rate: string}[];
  alerts: {city: string; carrier: string; kind: string}[];
};
type Claim = {
  draft: {
    summary: string; kind: "loss" | "damage"; content_hash: string;
    order_number: string | null; amount_minor: number; currency: string;
  } | null;
  receipt: { reference: string; status: "accepted" | "rejected" | "needs_information"; recovered_minor: number } | null;
};

function euros(minor: number, currency = "EUR") {
  return new Intl.NumberFormat("en", {style: "currency", currency}).format(minor / 100);
}

export function OperationsPanel({request, onClose, onSweep}: {
  request: Request; onClose: () => void; onSweep: () => Promise<unknown>;
}) {
  const [insights, setInsights] = useState<Insights>();
  const [loadingInsights, setLoadingInsights] = useState(false);
  const [metrics, setMetrics] = useState<Metrics>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  async function load() {
    setMetrics(await request<Metrics>("/api/operations"));
  }
  useEffect(() => { void load().catch(failure => setError(failure.message)); }, []);
  return <Dialog labelledBy="operations-title" busy={busy} onClose={onClose}>
    <h2 id="operations-title">Delivery operations</h2>
    {metrics && <dl>
      <dt>Problems found before a customer report</dt><dd>{metrics.detected_before_contact}</dd>
      <dt>Resolved by the approval policy</dt><dd>{metrics.auto_resolved} of {metrics.resolved}
        {metrics.auto_resolved_share !== null && ` · ${Math.round(metrics.auto_resolved_share * 100)}%`}</dd>
      <dt>Median time to resolution</dt><dd>{metrics.median_resolution_seconds === null
        ? "No resolutions yet" : `${Math.round(metrics.median_resolution_seconds / 60)} min`}</dd>
      <dt>Carrier claims accepted</dt><dd>{metrics.claims_accepted} of {metrics.claims_filed}</dd>
      <dt>Recovered from the fictional carrier</dt><dd>{euros(metrics.recovered_minor)}</dd>
    </dl>}
    <section>
      <h3>Loss and damage by dispatch week</h3>
      <button className="quiet" type="button" disabled={loadingInsights} onClick={() => {
        setLoadingInsights(true); setError("");
        void request<Insights>("/api/operations/insights").then(setInsights)
          .catch(failure => setError(failure.message)).finally(() => setLoadingInsights(false));
      }}>{loadingInsights ? "Reading records…" : "View weekly insights"}</button>
      {insights && <>
        <p>{insights.summary.text}</p>
        {insights.alerts.length > 0 && <ul>{insights.alerts.map(alert =>
          <li key={`${alert.carrier}:${alert.city}:${alert.kind}`}>{alert.city} · Elevated {alert.kind === "lost" ? "loss" : "damage"} rate</li>
        )}</ul>}
        <details><summary>Show dispatch groups</summary>
          <table>
            <thead><tr><th>Week</th><th>City · carrier</th><th>Parcels</th><th>Lost</th><th>Damage</th></tr></thead>
            <tbody>{insights.groups.map(row => <tr key={`${row.week}:${row.city}:${row.carrier}`}>
              <td>{row.week}</td><td>{row.city} · {row.carrier}</td>
              <td>{row.parcels}</td><td>{row.lost_rate}</td><td>{row.damaged_rate}</td>
            </tr>)}</tbody>
          </table>
        </details>
      </>}
    </section>
    {error && <p role="alert">{error}</p>}
    {notice && <p role="status">{notice}</p>}
    <button className="primary" type="button" disabled={busy} onClick={() => {
      setBusy(true); setError(""); setNotice("");
      void request<{cases: number}>("/api/operations/sweep", {}).then(async result => {
        setNotice(result.cases ? `Queued ${result.cases} for investigation.` : "No new cases to investigate.");
        await onSweep();
        await load();
      }).catch(failure => setError(failure.message)).finally(() => setBusy(false));
    }}>{busy ? "Sweeping…" : "Run sweep now"}</button>
  </Dialog>;
}

export function CarrierClaimPanel({request, caseId, onClose}: {
  request: Request; caseId: string; onClose: () => void;
}) {
  const [claim, setClaim] = useState<Claim>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const path = "/api/cases/" + encodeURIComponent(caseId) + "/carrier-claim";
  async function load() { setClaim(await request<Claim>(path)); }
  useEffect(() => { void load().catch(failure => setError(failure.message)); }, [path]);
  const draft = claim?.draft;
  const receipt = claim?.receipt;
  return <Dialog labelledBy="carrier-claim-title" busy={busy} onClose={onClose}>
    <h2 id="carrier-claim-title">Carrier claim</h2>
    {!claim && !error && <p>Loading claim…</p>}
    {claim && !draft && <p>There is no verified loss or damage to file for this case.</p>}
    {draft && <>
      <p>{draft.summary}</p>
      <p>{[draft.order_number, euros(draft.amount_minor, draft.currency)].filter(Boolean).join(" · ")}</p>
      {receipt ? <p role="status">{{
        accepted: "Accepted", rejected: "Rejected", needs_information: "Carrier needs more information",
      }[receipt.status]} · {euros(receipt.recovered_minor)} recovered · {receipt.reference}</p>
        : <button className="primary" type="button" disabled={busy} onClick={() => {
          setBusy(true); setError("");
          void request<Claim>(path, {content_hash: draft.content_hash}).then(setClaim)
            .catch(failure => setError(failure.message)).finally(() => setBusy(false));
        }}>{busy ? "Filing…" : "File claim with fictional carrier"}</button>}
    </>}
    {error && <p role="alert">{error} <button type="button" className="quiet" onClick={() => {
      setError("");
      void load().catch(failure => setError(failure.message));
    }}>Refresh claim</button></p>}
  </Dialog>;
}
