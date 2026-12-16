import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import type { Request } from "./api";
import { MODE_LINES, MODE_NAMES, activationProgress, agreementSentence, needsOverride, type Mode, type Statistics } from "./policy-words";

// The brakes: when one is reached the system lowers Automatic to a test run (never the other way round).
const BRAKES = [
  ["daily_count", "Approvals per day"],
  ["daily_total_minor", "Total per day in euro cents"],
  ["customer_daily_count", "Approvals per customer per day"],
  ["undo_pause_threshold", "Staff undos that pause it"],
  ["hourly_count", "Approvals per hour"],
] as const;
type Brake = typeof BRAKES[number][0];
type Rules = { actions: string[]; limit_minor: number; undo_minutes: number } & Partial<Record<Brake, number>>;
type Notice = { id: string; kind: string; details: { reason: string; version: number } };
const PAUSE_REASONS: Record<string, string> = {
  daily_count: "the daily count cap was reached",
  daily_total: "the daily value cap was reached",
  customer_cap: "one customer reached the daily cap",
  staff_undo_rate: "staff undid several automatic approvals",
  rate_spike: "automatic approvals came faster than usual",
};
type Dashboard = {
  policy: { version: number; mode: Mode; rules: Rules };
  shadow: { statistics: Statistics };
  notices?: Notice[];
};

const MODES: { value: Mode; label: string; line: string }[] = (["off", "shadow", "on"] as Mode[]).map(value => ({ value, label: MODE_NAMES[value], line: MODE_LINES[value] }));
const ACTIONS = [{ value: "replace", label: "Replacement" }, { value: "refund", label: "Refund" }];

export function PolicyPanel({ request, preset, onClose, onSaved }: { request: Request; preset?: Mode; onClose: () => void; onSaved: (mode: Mode) => void }) {
  const ref = useRef<HTMLDialogElement>(null);
  const [dashboard, setDashboard] = useState<Dashboard>();
  const [mode, setMode] = useState<Mode>("off");
  const [actions, setActions] = useState<string[]>([]);
  const [limit, setLimit] = useState("30");
  const [undo, setUndo] = useState("10");
  const [brakes, setBrakes] = useState<Record<string, string>>({});
  const [reason, setReason] = useState("");
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);

  useLayoutEffect(() => {
    const node = ref.current!;
    node.showModal();
    return () => node.close();
  }, []);
  async function load() {
    try {
      const current = await request<Dashboard>("/api/approval-policy");
      setDashboard(current);
      // A card may suggest a mode. The person still reviews the settings and saves.
      setMode(preset ?? current.policy.mode);
      setActions(current.policy.rules.actions);
      setLimit(String(current.policy.rules.limit_minor / 100));
      setUndo(String(current.policy.rules.undo_minutes));
      setBrakes(Object.fromEntries(BRAKES.filter(([key]) => current.policy.rules[key] !== undefined).map(([key]) => [key, String(current.policy.rules[key])])));
    } catch (failure) { setError((failure as Error).message); }
  }
  useEffect(() => { void load(); }, []);

  const brakeValues = Object.fromEntries(Object.entries(brakes).map(([key, value]) => [key, Number(value)]));
  const brakesValid = Object.values(brakeValues).every(value => Number.isInteger(value) && value >= 1);
  const euros = Number(limit.replace(",", "."));
  const minutes = Number(undo);
  const valid = brakesValid && actions.length > 0 && Number.isFinite(euros) && euros >= 0.01 && euros <= 30 && Number.isInteger(minutes) && minutes >= 1 && minutes <= 60;
  const stats = dashboard?.shadow.statistics;
  const needsReason = mode === "on" && dashboard?.policy.mode !== "on" && needsOverride(stats);

  async function save(event: React.FormEvent) {
    event.preventDefault();
    if (!dashboard || !valid) return;
    setSaving(true); setError(""); setSaved(false);
    try {
      await request("/api/approval-policy", {
        mode,
        // The brake caps travel with every save, so saving the limit never resets them to the defaults.
        rules: { ...brakeValues, actions, limit_minor: Math.round(euros * 100), undo_minutes: minutes },
        expected_version: dashboard.policy.version,
        override_reason: reason.trim() || null,
      });
      setReason("");
      setSaved(true);
      onSaved(mode);
      await load();
    } catch (failure) { setError((failure as Error).message); }
    finally { setSaving(false); }
  }

  return createPortal(<dialog ref={ref} id="cp-dialog" className="cp-dialog" aria-labelledby="cp-policy-title"
    onCancel={event => { event.preventDefault(); if (!saving) onClose(); }}>
    <form onSubmit={event => void save(event)}>
      <header className="cp-dialog-head">
        <h2 id="cp-policy-title">Approval policy</h2>
        <button type="button" className="cp-icon" aria-label="Close" disabled={saving} onClick={onClose}>×</button>
      </header>
      {!dashboard ? <p className="cp-muted">{error || "Loading…"}</p> : <>
        <div className="cp-segmented" role="radiogroup" aria-label="Mode">
          {MODES.map(option => <button key={option.value} type="button" role="radio" aria-checked={mode === option.value}
            className={mode === option.value ? "on" : ""} onClick={() => setMode(option.value)}>{option.label}</button>)}
        </div>
        <p className="cp-muted cp-mode-line">{MODES.find(option => option.value === mode)!.line}</p>
        <fieldset className="cp-fieldset"><legend>Actions it may approve</legend>
          {ACTIONS.map(action => <label className="cp-check" key={action.value}>
            <input type="checkbox" checked={actions.includes(action.value)} onChange={event => setActions(event.target.checked
              ? [...actions, action.value] : actions.filter(value => value !== action.value))} />
            {action.label}</label>)}
        </fieldset>
        <div className="cp-fields">
          <label className="cp-field">Limit per case
            <span className="cp-input"><span aria-hidden="true">€</span>
              <input inputMode="decimal" aria-label="Limit per case in euros" value={limit} onChange={event => setLimit(event.target.value)} /></span>
            <small>Up to €30.</small></label>
          <label className="cp-field">Undo window
            <span className="cp-input"><input inputMode="numeric" aria-label="Undo window in minutes" value={undo} onChange={event => setUndo(event.target.value)} />
              <span aria-hidden="true">min</span></span>
            <small>1 to 60 minutes.</small></label>
        </div>
        {Object.keys(brakes).length > 0 && <fieldset className="cp-fieldset"><legend>Brakes: Automatic pauses to a test run at these caps</legend>
          <div className="cp-fields">{BRAKES.filter(([key]) => brakes[key] !== undefined).map(([key, label]) =>
            <label className="cp-field" key={key}>{label}
              <span className="cp-input"><input inputMode="numeric" aria-label={label} value={brakes[key]}
                onChange={event => setBrakes({ ...brakes, [key]: event.target.value })} /></span></label>)}</div>
        </fieldset>}
        {dashboard.notices?.filter(notice => notice.kind === "approval_policy_paused").slice(0, 3).map(notice =>
          <p className="cp-error" role="alert" key={notice.id}>Automatic approval was paused to a test run (version {notice.details.version}): {PAUSE_REASONS[notice.details.reason] ?? notice.details.reason}. Only a manager can switch it back on.</p>)}
        {stats && <p className="cp-muted">{agreementSentence(stats)}</p>}
        {stats && <p className="cp-muted" data-testid="activation-progress">{activationProgress(stats)}</p>}
        {needsReason && <label className="cp-field">Manager override reason
          <textarea maxLength={500} required value={reason} onChange={event => setReason(event.target.value)}
            placeholder="Why switch to Automatic before enough clean test-run results?" /></label>}
        {error && <p className="cp-error" role="alert">{error}</p>}
        {saved && <p className="cp-saved" role="status">Saved. Version {dashboard.policy.version}.</p>}
      </>}
      <footer className="cp-dialog-foot">
        <button type="button" className="cp-btn" disabled={saving} onClick={onClose}>Close</button>
        <button type="submit" className="cp-btn primary" disabled={saving || !dashboard || !valid}>{saving ? "Saving…" : "Save"}</button>
      </footer>
    </form>
  </dialog>, document.body);
}
