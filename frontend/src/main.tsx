import React, { useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import "@fontsource-variable/inter/wght.css";
import "@fontsource-variable/inter-tight/wght.css";
import "@fontsource-variable/jetbrains-mono/wght.css";
import "./tokens.css";
import "./style.css";
import "./product.css";
import { CustomerPortal } from "./customer";
import { StaffWorkspace } from "./staff/workspace";
import { DemoEntry, type DemoSession } from "./demo";
import { Copilot } from "./copilot/copilot";

const path = window.location.pathname.replace(/\/+$/, "") || "/";
const isCustomer = path === "/customer";
const isClassic = path === "/staff/classic";
const STAFF_PATHS = ["/staff", "/copilot", "/staff/classic"];
const requestedTheme = new URLSearchParams(window.location.search).get("theme");

const defaultTheme = "light";
document.documentElement.dataset.theme =
  requestedTheme === "light" || requestedTheme === "dark" ? requestedTheme : defaultTheme;

function App() {
  const [demo, setDemo] = useState<DemoSession | null>();
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    async function configure() {
      try {
        const response = await fetch("/demo-api/session", { signal: controller.signal, cache: "no-store" });
        if (response.status === 404 || response.ok && !response.headers.get("content-type")?.includes("application/json")) {
          setDemo(null);
          return;
        }
        if (!response.ok) throw new Error("Workspace unavailable");
        setDemo(await response.json() as DemoSession);
      } catch {
        if (!controller.signal.aborted) setFailed(true);
      }
    }
    void configure();
    return () => controller.abort();
  }, []);

  if (failed) return <main className="login"><p role="alert">The workspace is temporarily unavailable.</p><button className="primary" onClick={() => location.reload()}>Try again</button></main>;
  if (demo === undefined) return <main className="login"><p role="status">Loading workspace…</p></main>;
  if (demo && (!demo.active || (!isCustomer && !STAFF_PATHS.includes(path)))) {
    return <DemoEntry session={demo} destination={isCustomer || STAFF_PATHS.includes(path) ? location.pathname + location.search : "/copilot"} />;
  }
  if (isCustomer) return <CustomerPortal demo={demo ?? undefined} />;
  // The classic workspace is frozen at /staff/classic and is not linked from navigation.
  if (isClassic) return <StaffWorkspace demo={demo ?? undefined} />;
  return <Copilot demo={!!demo} />;
}

createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>,
);
