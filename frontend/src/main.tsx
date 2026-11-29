import React from "react";
import { createRoot } from "react-dom/client";
import "@fontsource-variable/inter/wght.css";
import "@fontsource-variable/inter-tight/wght.css";
import "@fontsource-variable/jetbrains-mono/wght.css";
import "./tokens.css";
import "./style.css";
import "./product.css";
import { CustomerPortal } from "./customer";
import { ShopifyWorkspace } from "./staff/shopify-workspace";
import { StaffWorkspace } from "./staff/workspace";

const path = window.location.pathname;
const isPilot = path === "/pilot" || path === "/pilot/";
const isCustomer = path.startsWith("/customer");
const requestedTheme = new URLSearchParams(window.location.search).get("theme");

const defaultTheme = "light";
document.documentElement.dataset.theme =
  requestedTheme === "light" || requestedTheme === "dark" ? requestedTheme : defaultTheme;

const root = createRoot(document.getElementById("root")!);

async function renderApplication() {
  if (!isPilot) {
    const mode = await fetch("/health", { cache: "no-store" })
      .then(response => response.json())
      .then(health => health?.mode)
      .catch(() => undefined);
    if (mode === "shopify_development_pilot") {
      window.location.replace("/pilot");
      return;
    }
  }
  root.render(
    <React.StrictMode>
      {isPilot ? <ShopifyWorkspace /> : isCustomer ? <CustomerPortal /> : <StaffWorkspace />}
    </React.StrictMode>,
  );
}

void renderApplication();
