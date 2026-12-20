import { createRoot } from "react-dom/client";
import ShipBuilder from "./ShipBuilder";

const host = document.createElement("div");
const shadow = host.attachShadow({ mode: "open" });
const styles = document.createElement("link");
styles.rel = "stylesheet";
styles.href = "/static/atelier-aleryos/assets/index-CKjTZWsH.css";
const theme = document.createElement("style");
theme.textContent = `
  :host { display: block; color: var(--text-primary); font-family: var(--font-ui); }
  .atelier-content { min-width: 0; overflow-wrap: anywhere; }
  input, select, textarea { font: inherit; border-radius: var(--r-field); }
  button { font-family: var(--font-ui); }
  :focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
`;
const content = document.createElement("div");
shadow.append(styles, theme, content);
const root = createRoot(content);

export function afficher(panel, rubrique) {
  panel.append(host);
  root.render(<ShipBuilder activeTab={rubrique} />);
}
