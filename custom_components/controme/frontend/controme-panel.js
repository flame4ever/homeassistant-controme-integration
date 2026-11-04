// Controme dashboard panel, replaced by the real views in the next commits.
const Base = globalThis.HTMLElement ?? class {};

class ContromePanel extends Base {}

if (globalThis.customElements && !customElements.get("controme-panel")) {
  customElements.define("controme-panel", ContromePanel);
}
