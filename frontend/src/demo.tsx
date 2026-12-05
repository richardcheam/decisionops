import { useState } from "react";

export type DemoSession = {
  active: boolean;
  expires_at?: string;
  customers?: Record<string, string>;
  default_customer?: string;
};

async function changeDemo(method: "POST" | "DELETE") {
  const response = await fetch("/demo-api/session", {
    method,
    credentials: "same-origin",
    headers: { "Content-Type": "application/json" },
    body: "{}",
  });
  if (!response.ok) {
    const result = await response.json().catch(() => null);
    throw new Error(result?.detail ?? "The demo is temporarily unavailable. Try again shortly.");
  }
}

export function endDemo() {
  return changeDemo("DELETE");
}

export function DemoEntry({ session, destination }: { session: DemoSession; destination: string }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(location.hash === "#expired" ? "Your demo session has ended." : "");

  async function enter() {
    setBusy(true);
    setError("");
    try {
      await changeDemo("POST");
      location.assign(destination);
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Unable to start the demo.");
      setBusy(false);
    }
  }

  return <main className="public-demo-entry">
    <header><span>DecisionOps</span><a href="/status">System status</a></header>
    <section aria-labelledby="demo-title">
      <h1 id="demo-title">Resolve a delivery exception</h1>
      <p>Investigate a missing parcel, review the evidence, and see the update a customer receives at Maison Paris.</p>
      <button className="primary" disabled={busy} onClick={() => void enter()}>
        {busy ? "Preparing your store…" : session.active ? "Continue demo" : "Try demo"}
      </button>
      <p className="footnote">Your private demo expires automatically. Use fictional details in any message.</p>
      {error && <p className="error" role="alert">{error}</p>}
    </section>
  </main>;
}
