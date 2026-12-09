import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";

test("demo is labeled, files are read-only and the audit log filters", async ({
  page,
}) => {
  await page.goto("/");
  await expect(page.getByText("Demo mode", { exact: true })).toBeVisible();
  await expect(
    page.getByText("Simulated model", { exact: true }),
  ).toBeVisible();
  await expect(
    page.getByRole("heading", { name: "Workspace inspection" }),
  ).toBeVisible();

  const context = page.getByRole("complementary", {
    name: "Context panel",
  });
  await context.getByRole("button", { name: "policy.py", exact: true }).click();
  await expect(
    context.getByRole("region", { name: "File preview" }),
  ).toContainText("max_read_lines = 80");
  await expect(
    context.getByRole("region", { name: "File preview" }),
  ).toBeInViewport({ ratio: 1 });
  await context.getByRole("button", { name: "Search", exact: true }).click();
  const search = context.getByRole("searchbox");
  await search.fill("no-such-result");
  await expect(context.getByText("No files found.")).toBeVisible();
  await search.fill("max_iterations");
  await expect(
    context.getByRole("button", { name: "src/qce/policy.py" }),
  ).toBeVisible();
  await context.getByRole("button", { name: "Git", exact: true }).click();
  await expect(
    context.getByText("No changes in the sample repository."),
  ).toBeVisible();

  await page.getByRole("button", { name: "Audit log" }).click();
  await page.getByLabel("Decision").selectOption("denied");
  await expect(page.getByRole("row")).toHaveCount(2);
  await expect(page.getByText(".env · Sensitive file")).toBeVisible();
  await page.getByLabel("Decision").selectOption("repeated");
  await expect(page.getByText("No events for this filter.")).toBeVisible();
});

test("new conversation, keyboard send, answer and code copy", async ({
  context,
  page,
}) => {
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  await page.goto("/");
  await page.getByRole("button", { name: "New conversation" }).click();
  await expect(
    page.getByRole("heading", { name: "A new conversation" }),
  ).toBeVisible();
  const input = page.getByRole("textbox", {
    name: "Message to Qwen Coder Evolved",
  });
  await input.fill("Describe this project");
  await input.press("Shift+Enter");
  await input.press("a");
  await expect(input).toHaveValue("Describe this project\na");
  await input.press("Enter");
  await expect(page.getByRole("status")).toContainText(
    "Simulated answer in progress",
  );
  await expect(page.getByText("Demo answer.", { exact: true })).toBeVisible();
  await expect(
    page.getByRole("list", { name: "Simulated actions" }).getByRole("listitem"),
  ).toHaveCount(2);
  await page.getByRole("button", { name: "Copy code" }).click();
  await expect(page.getByText("Copied", { exact: true })).toBeVisible();
  expect(await page.evaluate(() => navigator.clipboard.readText())).toContain(
    "from .policy import Limits",
  );
});

test("demo cancellation and unavailable-model scenario", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("button", { name: "sandbox" }).click();
  const input = page.getByRole("textbox", {
    name: "Message to Qwen Coder Evolved",
  });
  await input.fill("Demo inspection");
  await input.press("Enter");
  await page.getByRole("button", { name: "Stop the simulation" }).click();
  await expect(page.getByRole("status")).toHaveCount(0);
  await expect(
    page.getByRole("article", { name: "Message from Qwen Coder Evolved" }),
  ).toHaveCount(0);
  await page.getByRole("button", { name: "Settings", exact: true }).click();
  await page.getByLabel("Demo scenario").selectOption("unavailable");
  await page.getByRole("button", { name: /Demo inspection/ }).click();
  await input.fill("Another message");
  await input.press("Enter");
  await expect(page.getByRole("alert")).toContainText(
    "Model unavailable in this scenario",
  );
  await expect(
    page.getByRole("article", { name: "Message from Qwen Coder Evolved" }),
  ).toHaveCount(0);
});

test("navigation and context stay accessible in a small window", async ({
  page,
}) => {
  await page.setViewportSize({ width: 640, height: 540 });
  await page.goto("/");
  await page.keyboard.press("Tab");
  const sidebarToggle = page.getByRole("button", {
    name: "Show or hide navigation",
  });
  await expect(sidebarToggle).toBeFocused();
  await sidebarToggle.press("Enter");
  await expect(
    page.getByRole("complementary", { name: "Main navigation" }),
  ).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(sidebarToggle).toHaveAttribute("aria-expanded", "false");
  await expect(sidebarToggle).toBeFocused();
  const contextToggle = page.getByRole("button", {
    name: "Show or hide context",
  });
  await contextToggle.press("Enter");
  await expect(
    page.getByRole("heading", { name: "Context", exact: true }),
  ).toBeVisible();
  await page.getByRole("button", { name: "Close context" }).press("Enter");
  await expect(contextToggle).toHaveAttribute("aria-expanded", "false");
  await expect(contextToggle).toBeFocused();
  await expect(
    page.getByRole("textbox", { name: "Message to Qwen Coder Evolved" }),
  ).toBeInViewport();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(
    640,
  );
});

test("automated accessibility audit of the main screen", async ({ page }) => {
  await page.goto("/");
  const result = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21aa"])
    .analyze();
  expect(result.violations).toEqual([]);
});

test("external Markdown stays text and loads no remote resources", async ({
  page,
}) => {
  const outgoing: string[] = [];
  await page.route("https://example.invalid/**", (route) => {
    outgoing.push(route.request().url());
    return route.abort();
  });
  await page.goto("/tests/markdown.html");
  await expect(page.getByText("Safe text")).toBeVisible();
  await expect(
    page.locator("main script, main iframe, main img, main a"),
  ).toHaveCount(0);
  await expect(page.locator("pre")).toContainText(
    "<img src=x onerror=alert(1)>",
  );
  expect(await page.evaluate(() => "markdownExecuted" in window)).toBe(false);
  expect(outgoing).toEqual([]);
});
