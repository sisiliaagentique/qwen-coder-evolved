import { createRoot } from "react-dom/client";
import { SafeMarkdown } from "../src/SafeMarkdown";

const hostile = [
  "**Safe text**",
  "",
  "<script>window.markdownExecuted = true</script>",
  "",
  '<iframe src="https://example.invalid/iframe"></iframe>',
  "",
  '<img src="https://example.invalid/html" onerror="window.markdownExecuted = true">',
  "",
  "![external image](https://example.invalid/image)",
  "",
  "[External link](https://example.invalid/link) [Hostile link](javascript:alert%281%29)",
  "",
  "```text",
  "<img src=x onerror=alert(1)>",
  "```",
].join("\n");

createRoot(document.getElementById("root")!).render(
  <SafeMarkdown text={hostile} />,
);
