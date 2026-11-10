import { createRoot } from "react-dom/client";
import { SafeMarkdown } from "../src/SafeMarkdown";

const hostile = [
  "**Texte sûr**",
  "",
  "<script>window.markdownExecuted = true</script>",
  "",
  '<iframe src="https://example.invalid/iframe"></iframe>',
  "",
  '<img src="https://example.invalid/html" onerror="window.markdownExecuted = true">',
  "",
  "![image externe](https://example.invalid/image)",
  "",
  "[Lien externe](https://example.invalid/link) [Lien hostile](javascript:alert%281%29)",
  "",
  "```text",
  "<img src=x onerror=alert(1)>",
  "```",
].join("\n");

createRoot(document.getElementById("root")!).render(
  <SafeMarkdown text={hostile} />,
);
