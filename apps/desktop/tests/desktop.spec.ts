import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";

test("démo identifiée, fichiers en lecture seule et audit filtrable", async ({
  page,
}) => {
  await page.goto("/");
  await expect(page.getByText("Mode démo", { exact: true })).toBeVisible();
  await expect(page.getByText("Modèle simulé", { exact: true })).toBeVisible();
  await expect(
    page.getByRole("heading", { name: "Inspection du workspace" }),
  ).toBeVisible();

  const context = page.getByRole("complementary", {
    name: "Panneau de contexte",
  });
  await context.getByRole("button", { name: "policy.py", exact: true }).click();
  await expect(
    context.getByRole("region", { name: "Aperçu du fichier" }),
  ).toContainText("max_read_lines = 80");
  await expect(
    context.getByRole("region", { name: "Aperçu du fichier" }),
  ).toBeInViewport({ ratio: 1 });
  await context.getByRole("button", { name: "Recherche", exact: true }).click();
  const search = context.getByRole("searchbox");
  await search.fill("aucun-résultat");
  await expect(context.getByText("Aucun fichier trouvé.")).toBeVisible();
  await search.fill("max_iterations");
  await expect(
    context.getByRole("button", { name: "src/qce/policy.py" }),
  ).toBeVisible();
  await context.getByRole("button", { name: "Git", exact: true }).click();
  await expect(
    context.getByText("Aucun changement dans le dépôt fictif."),
  ).toBeVisible();

  await page.getByRole("button", { name: "Journal d’audit" }).click();
  await page.getByLabel("Décision").selectOption("refusé");
  await expect(page.getByRole("row")).toHaveCount(2);
  await expect(page.getByText(".env · Fichier sensible")).toBeVisible();
  await page.getByLabel("Décision").selectOption("répété");
  await expect(page.getByText("Aucun événement pour ce filtre.")).toBeVisible();
});

test("nouvelle conversation, envoi clavier, réponse et copie de code", async ({
  context,
  page,
}) => {
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  await page.goto("/");
  await page.getByRole("button", { name: "Nouvelle conversation" }).click();
  await expect(
    page.getByRole("heading", { name: "Une nouvelle conversation" }),
  ).toBeVisible();
  const input = page.getByRole("textbox", {
    name: "Message à Qwen Coder Evolved",
  });
  await input.fill("Présente ce projet");
  await input.press("Shift+Enter");
  await input.press("a");
  await expect(input).toHaveValue("Présente ce projet\na");
  await input.press("Enter");
  await expect(page.getByRole("status")).toContainText(
    "Réponse simulée en cours",
  );
  await expect(
    page.getByText("Réponse de démonstration.", { exact: true }),
  ).toBeVisible();
  await expect(
    page.getByRole("list", { name: "Actions simulées" }).getByRole("listitem"),
  ).toHaveCount(2);
  await page.getByRole("button", { name: "Copier le code" }).click();
  await expect(page.getByText("Copié", { exact: true })).toBeVisible();
  expect(await page.evaluate(() => navigator.clipboard.readText())).toContain(
    "from .policy import Limits",
  );
});

test("annulation de la démo et scénario modèle indisponible", async ({
  page,
}) => {
  await page.goto("/");
  await page.getByRole("button", { name: "bac-a-sable" }).click();
  const input = page.getByRole("textbox", {
    name: "Message à Qwen Coder Evolved",
  });
  await input.fill("Inspection de la démo");
  await input.press("Enter");
  await page.getByRole("button", { name: "Arrêter la simulation" }).click();
  await expect(page.getByRole("status")).toHaveCount(0);
  await expect(
    page.getByRole("article", { name: "Message de Qwen Coder Evolved" }),
  ).toHaveCount(0);
  await page.getByRole("button", { name: "Paramètres", exact: true }).click();
  await page.getByLabel("Scénario de démo").selectOption("unavailable");
  await page.getByRole("button", { name: /Inspection de la démo/ }).click();
  await input.fill("Un autre message");
  await input.press("Enter");
  await expect(page.getByRole("alert")).toContainText(
    "Modèle indisponible dans ce scénario",
  );
  await expect(
    page.getByRole("article", { name: "Message de Qwen Coder Evolved" }),
  ).toHaveCount(0);
});

test("navigation et contexte accessibles dans une petite fenêtre", async ({
  page,
}) => {
  await page.setViewportSize({ width: 640, height: 540 });
  await page.goto("/");
  await page.keyboard.press("Tab");
  const sidebarToggle = page.getByRole("button", {
    name: "Afficher ou masquer la navigation",
  });
  await expect(sidebarToggle).toBeFocused();
  await sidebarToggle.press("Enter");
  await expect(
    page.getByRole("complementary", { name: "Navigation principale" }),
  ).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(sidebarToggle).toHaveAttribute("aria-expanded", "false");
  await expect(sidebarToggle).toBeFocused();
  const contextToggle = page.getByRole("button", {
    name: "Afficher ou masquer le contexte",
  });
  await contextToggle.press("Enter");
  await expect(
    page.getByRole("heading", { name: "Contexte", exact: true }),
  ).toBeVisible();
  await page.getByRole("button", { name: "Fermer le contexte" }).press("Enter");
  await expect(contextToggle).toHaveAttribute("aria-expanded", "false");
  await expect(contextToggle).toBeFocused();
  await expect(
    page.getByRole("textbox", { name: "Message à Qwen Coder Evolved" }),
  ).toBeInViewport();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(
    640,
  );
});

test("audit d’accessibilité automatisé de l’écran principal", async ({
  page,
}) => {
  await page.goto("/");
  const result = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21aa"])
    .analyze();
  expect(result.violations).toEqual([]);
});

test("le Markdown externe reste du texte et ne charge aucune ressource distante", async ({
  page,
}) => {
  const outgoing: string[] = [];
  await page.route("https://example.invalid/**", (route) => {
    outgoing.push(route.request().url());
    return route.abort();
  });
  await page.goto("/tests/markdown.html");
  await expect(page.getByText("Texte sûr")).toBeVisible();
  await expect(
    page.locator("main script, main iframe, main img, main a"),
  ).toHaveCount(0);
  await expect(page.locator("pre")).toContainText(
    "<img src=x onerror=alert(1)>",
  );
  expect(await page.evaluate(() => "markdownExecuted" in window)).toBe(false);
  expect(outgoing).toEqual([]);
});
