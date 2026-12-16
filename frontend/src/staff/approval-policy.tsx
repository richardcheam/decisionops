import { useEffect, useState } from "react";
import { Dialog } from "./dialog";

type Mode = "off" | "shadow" | "on";
type Caps = {daily_count: number; daily_total_minor: number; customer_daily_count: number; undo_pause_threshold: number; hourly_count: number};
type Rules = {actions: string[]; limit_minor: number; undo_minutes: number} & Partial<Caps>;
type Notice = {id: string; kind: string; created_at: string; details: {reason: string; version: number}};
const PAUSE_REASONS: Record<string, string> = {
  daily_count: "the daily count cap was reached",
  daily_total: "the daily value cap was reached",
  customer_cap: "one customer reached the daily cap",
  staff_undo_rate: "staff undid several automatic approvals",
  rate_spike: "automatic approvals came faster than usual",
};
type Policy = {version: number; mode: Mode; rules: Rules};
type Dashboard = {
  policy: Policy;
  notices?: Notice[];
  shadow: {
    statistics: {reviewed: number; agreed: number; unsafe: number; agreement: number | null; interval_95: number[] | null};
    overrides: {id: string; display_number: string | null; details: {code: string; note: string | null}}[];
    observations: {proposal_id: string | null; case_id: string; generation: number; version: number; policy: string; human: string | null; reason: string; reviewer: string | null; human_reason: string | null}[];
  };
};

export function ApprovalPolicyPanel({request, onClose}: {
  request: <T>(path: string, body?: unknown) => Promise<T>;
  onClose: () => void;
}) {
  const [dashboard, setDashboard] = useState<Dashboard>();
  const [mode, setMode] = useState<Mode>("off");
  const [rules, setRules] = useState<Rules>();
  const [override, setOverride] = useState("");
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  async function load() {
    try {
      const current = await request<Dashboard>("/api/approval-policy");
      setDashboard(current);
      setMode(current.policy.mode);
      setRules(current.policy.rules);
    } catch (failure) {
      setError((failure as Error).message);
    }
  }
  useEffect(() => { void load(); }, []);
  const stats = dashboard?.shadow.statistics;
  const percent = (value: number) => new Intl.NumberFormat("en", {style: "percent", maximumFractionDigits: 1}).format(value);
  return <Dialog labelledBy="approval-policy-title" busy={saving} onClose={onClose}>
    <h2 id="approval-policy-title">Approval policy</h2>
    {!dashboard || !rules ? <p>{error || "Loading…"}</p> : <form onSubmit={event => {
      event.preventDefault();
      setSaving(true);
      setError("");
      void request("/api/approval-policy", { mode, rules, expected_version: dashboard.policy.version,
        override_reason: override.trim() || null }).then(() => { setOverride(""); return load(); })
        .catch(failure => setError(failure.message)).finally(() => setSaving(false));
    }}>
      <p>Current mode · {dashboard.policy.mode} · Version {dashboard.policy.version}</p>
      <label>Mode <select value={mode} onChange={event => setMode(event.target.value as Mode)}>
        <option value="off">Manual</option><option value="shadow">Test run (no actions)</option><option value="on">Automatic</option>
      </select></label>
      <fieldset><legend>Actions</legend>
        {["replace", "refund"].map(action => <label key={action}>
          <input type="checkbox" checked={rules.actions.includes(action)} onChange={event =>
            setRules({...rules, actions: event.target.checked
              ? [...rules.actions, action] : rules.actions.filter(current => current !== action)})} /> {action === "replace" ? "Replacement" : "Refund"}
        </label>)}
      </fieldset>
      <label>Amount limit in euro cents <input type="number" min={1} max={3000} required value={rules.limit_minor} onChange={event => setRules({...rules, limit_minor: Number(event.target.value)})} /></label>
      <label>Undo window in minutes <input type="number" min={1} max={60} required value={rules.undo_minutes} onChange={event => setRules({...rules, undo_minutes: Number(event.target.value)})} /></label>
      {rules.daily_count !== undefined && <fieldset><legend>Brakes: automatic approval pauses to a test run at these caps</legend>
        {([["daily_count", "Approvals per day"], ["daily_total_minor", "Total per day in euro cents"],
          ["customer_daily_count", "Approvals per customer per day"], ["undo_pause_threshold", "Staff undos that pause it"], ["hourly_count", "Approvals per hour"]] as const).map(([key, label]) =>
          <label key={key}>{label} <input type="number" min={1} required value={rules[key]} onChange={event => setRules({...rules, [key]: Number(event.target.value)})} /></label>)}
      </fieldset>}
      {mode === "on" && <label>Manager override reason, if needed <textarea maxLength={500} value={override} onChange={event => setOverride(event.target.value)} /></label>}
      {dashboard.notices?.filter(notice => notice.kind === "approval_policy_paused").slice(0, 3).map(notice =>
        <p role="alert" key={notice.id}>Automatic approval was paused to a test run (version {notice.details.version}): {PAUSE_REASONS[notice.details.reason] ?? notice.details.reason}. Only a manager can switch it back on.</p>)}
      {stats && <section>
        <h3>Test run results</h3>
        <p>{stats.agreed} of {stats.reviewed} reviewed decisions agreed
          {stats.agreement !== null && " · " + percent(stats.agreement)}.</p>
        {stats.interval_95 && <p>95% confidence interval · {stats.interval_95.map(percent).join(" to ")}</p>}
        <p>{stats.unsafe} potential approvals were rejected by staff.</p>
        <ul>{dashboard.shadow.observations.filter(row => row.human && (row.policy === "would_approve") !== (row.human === "approve")).map(row =>
          <li key={`${row.case_id}:${row.generation}:${row.version}`}>{row.reviewer ?? "Staff"} · {row.human}{row.human_reason && " · " + row.human_reason} · Policy: {row.reason.replaceAll("_", " ")}</li>)}</ul>
      </section>}
      {dashboard.shadow.overrides.length > 0 && <section>
        <h3>Recent staff overrides</h3>
        <ul>{dashboard.shadow.overrides.map(row => <li key={row.id}>
          {[row.display_number, row.details.code.replaceAll("_", " "), row.details.note].filter(Boolean).join(" · ")}
        </li>)}</ul>
      </section>}
      {error && <p role="alert">{error}</p>}
      <button className="primary" type="submit" disabled={saving || !rules.actions.length}>{saving ? "Saving…" : "Save policy"}</button>
    </form>}
  </Dialog>;
}
