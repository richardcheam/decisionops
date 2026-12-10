import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import type { Request } from "./api";

type Mode = "off" | "shadow" | "on";
type Rules = { actions: string[]; limit_minor: number; undo_minutes: number };
type Dashboard = {
  policy: { version: number; mode: Mode; rules: Rules };
  shadow: { statistics: { reviewed: number; agreed: number; unsafe: number } };
};

const MODES: { value: Mode; label: string; line: string }[] = [
  { value: "off", label: "Off", line: "Every proposal waits for a person." },
  { value: "shadow", label: "Shadow", line: "The policy only recommends, so you can compare it with your decisions." },
  { value: "on", label: "On", line: "The policy approves eligible cases within its limits, after the undo window." },
];
const ACTIONS = [{ value: "replace", label: "Replacement" }, { value: "refund", label: "Refund" }];

export function PolicyPanel({ request, preset, onClose, onSaved }: { request: Request; preset?: Mode; onClose: () => void; onSaved: (mode: Mode) => void }) {
  const ref = useRef<HTMLDialogElement>(null);
  const [dashboard, setDashboard] = useState<Dashboard>();
  const [mode, setMode] = useState<Mode>("off");
  const [actions, setActions] = useState<string[]>([]);
  const [limit, setLimit] = useState("30");
  const [undo, setUndo] = useState("10");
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
    } catch (failure) { setError((failure as Error).message); }
  }
  useEffect(() => { void load(); }, []);

  const euros = Number(limit.replace(",", "."));
  const minutes = Number(undo);
  const valid = actions.length > 0 && Number.isFinite(euros) && euros >= 0.01 && euros <= 30 && Number.isInteger(minutes) && minutes >= 1 && minutes <= 60;
  const stats = dashboard?.shadow.statistics;
  const needsReason = mode === "on" && dashboard?.policy.mode !== "on" && (!stats?.reviewed || stats.unsafe > 0);

  async function save(event: React.FormEvent) {
    event.preventDefault();
    if (!dashboard || !valid) return;
    setSaving(true); setError(""); setSaved(false);
    try {
      await request("/api/approval-policy", {
        mode,
        rules: { actions, limit_minor: Math.round(euros * 100), undo_minutes: minutes },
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
        {stats && <p className="cp-muted">Shadow so far: the policy agreed with staff on {stats.agreed} of {stats.reviewed} reviewed cases{stats.unsafe ? `, and ${stats.unsafe} would have been unsafe` : ""}.</p>}
        {needsReason && <label className="cp-field">Manager override reason
          <textarea maxLength={500} required value={reason} onChange={event => setReason(event.target.value)}
            placeholder="Why turn it On before clean Shadow results?" /></label>}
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
