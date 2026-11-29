import { createHmac } from "node:crypto";
import { expect, test, type BrowserContext, type Page } from "@playwright/test";

const cases = "/pilot-api/shopify/acceptance-shop/cases";
const order = "gid://shopify/Order/12";
const line = "gid://shopify/FulfillmentLineItem/34";
const shop = "acceptance-shop.myshopify.com";

async function post(page: Page, path: string, body: object) {
  return page.evaluate(async ({ path, body }) => {
    const response = await fetch(path, {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
    });
    return { status: response.status, value: await response.json() };
  }, { path, body });
}

async function shopifyOAuth(context: BrowserContext, origin: string, secret: string) {
  await context.route("**/*", async route => {
    const url = new URL(route.request().url());
    if (url.origin === origin) return route.continue();
    if (url.origin !== `https://${shop}` || url.pathname !== "/admin/oauth/authorize") {
      return route.abort();
    }
    const callback = origin + "/pilot-api/shopify/callback";
    expect(url.searchParams.get("redirect_uri")).toBe(callback);
    const state = url.searchParams.get("state");
    if (!state) throw new Error("The Shopify OAuth redirect needs a pilot state token");
    const params = new URLSearchParams({
      code: "local-shopify-code", shop, state, timestamp: String(Math.floor(Date.now() / 1000)),
    });
    params.sort();
    params.set("hmac", createHmac("sha256", secret).update(params.toString()).digest("hex"));
    return route.fulfill({ status: 302, headers: { location: `${callback}?${params}` } });
  });
}

test("the real Shopify pilot verifies an ambiguous accepted write without resending", async ({ browser }) => {
  test.skip(process.env.COMMERCE_SHOPIFY_LOCAL_BROWSER !== "1", "Use scripts/commerce_shopify_browser.py");
  const baseURL = process.env.COMMERCE_WEB_URL;
  const secret = process.env.COMMERCE_SHOPIFY_CLIENT_SECRET;
  const password = process.env.COMMERCE_SHOPIFY_LOCAL_APPROVER_PASSWORD;
  if (!baseURL || !secret || !password) throw new Error("Missing local Shopify browser fixtures");
  const manager = await browser.newContext({ baseURL, ignoreHTTPSErrors: true });
  const staff = await browser.newContext({ baseURL, ignoreHTTPSErrors: true });
  try {
    await shopifyOAuth(manager, baseURL, secret);
    await shopifyOAuth(staff, baseURL, secret);
    const approver = await manager.newPage();
    await approver.goto("/pilot");
    await approver.getByLabel("Email").fill("approver@example.test");
    await approver.getByLabel("Password").fill(password);
    await approver.getByRole("button", { name: "Sign in" }).click();
    await approver.getByLabel("Shopify domain").fill(shop);
    expect((await manager.cookies()).find(cookie => cookie.name === "__Host-decisionops-pilot"))
      .toMatchObject({ secure: true, httpOnly: true });
    await approver.getByRole("button", { name: "Connect Shopify" }).click();
    await expect(approver.getByText(`${shop} is connected`)).toBeVisible();
    await approver.getByRole("button", { name: "Resync test orders" }).click();
    await expect(approver.getByRole("heading", { name: "#12" })).toBeVisible();

    await approver.getByLabel("Staff email").fill("agent@example.test");
    await approver.getByRole("button", { name: "Create invitation" }).click();
    const invitation = approver.getByLabel("One-time invitation link");
    await expect(invitation).toBeVisible();
    const agent = await staff.newPage();
    await agent.goto(await invitation.inputValue());
    await agent.getByLabel("Password").fill("fictional-local-shopify-support");
    await agent.getByRole("button", { name: "Accept invitation" }).click();
    await agent.getByRole("button", { name: "Open return case for Blue tote" }).click();
    const proposalResponse = agent.waitForResponse(response =>
      new URL(response.url()).pathname.endsWith("/propose") && response.request().method() === "POST");
    await agent.getByRole("button", { name: "Submit return proposal" }).click();
    const proposalResult = await proposalResponse;
    expect(proposalResult.ok()).toBe(true);
    const proposal = await proposalResult.json();
    await expect(agent.getByRole("article", { name: "Selected Shopify return" }).getByRole("status"))
      .toHaveText("Proposed");
    await expect(agent.getByRole("button", { name: "Approve return proposal" })).toHaveCount(0);
    const path = cases + "/" + proposal.id;
    const binding = { proposal_hash: proposal.proposal_hash };
    expect(binding.proposal_hash).toMatch(/^[0-9a-f]{64}$/);
    expect((await post(agent, `${path}/approve`, binding)).status).toBe(403);
    expect((await post(agent, `${path}/confirm`, binding)).status).toBe(403);
    expect((await post(approver, `${path}/confirm`, binding)).status).toBe(409);

    await approver.getByRole("button", { name: "Refresh return cases" }).click();
    await approver.getByRole("button", { name: "#12 · Blue tote · Proposed" }).click();
    const caseStatus = approver.getByRole("article", { name: "Selected Shopify return" }).getByRole("status");
    await approver.getByRole("button", { name: "Approve return proposal" }).click();
    const dialog = approver.getByRole("dialog");
    await expect(dialog).toContainText("Order #12 · Blue tote · Quantity 1");
    await expect(dialog).toContainText(`Order ID ${order}`);
    await expect(dialog).toContainText(`Fulfillment line ${line}`);
    await expect(dialog).toContainText(binding.proposal_hash);
    await dialog.getByRole("button", { name: "Confirm approval" }).click();
    await expect(caseStatus).toHaveText("Approved");
    await approver.getByRole("button", { name: "Create Shopify return" }).click();
    await expect(dialog).toContainText(binding.proposal_hash);
    await dialog.getByRole("button", { name: "Confirm creation" }).click();
    await expect(caseStatus).toHaveText("Needs review");
    await expect(approver.getByRole("button", { name: "Create Shopify return" })).toHaveCount(0);
    expect(await post(approver, `${path}/confirm`, binding)).toMatchObject({
      status: 200, value: { status: "needs_review", dispatched: true, external_return_id: null },
    });
    await approver.getByRole("button", { name: "Check Shopify for a saved return" }).click();
    await expect(approver.getByText("Verified Shopify return gid://shopify/Return/56")).toBeVisible();

    await approver.reload();
    await approver.getByRole("button", { name: "#12 · Blue tote · Verified" }).click();
    await expect(approver.getByText("Verified Shopify return gid://shopify/Return/56")).toBeVisible();
  } finally {
    await Promise.all([manager.close(), staff.close()]);
  }
});
