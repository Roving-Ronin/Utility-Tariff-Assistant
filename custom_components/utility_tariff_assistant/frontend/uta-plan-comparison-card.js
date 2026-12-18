// Utility Tariff Assistant: plan comparison card. Your readings priced on each of your plans (this bill so far and
// the last bill), from sensor.uta_grid_cheapest_plan. Served by the integration and loaded on every dashboard.
// Plain JavaScript, no build step. Plan names are user text: the DOM is built with text nodes, never innerHTML.

const ENTITY = "sensor.uta_grid_cheapest_plan";

const STYLE = `
  ha-card { padding: 16px 18px; }
  .hd { display: flex; align-items: baseline; justify-content: space-between; gap: 12px; }
  .title { font-size: 16px; font-weight: 500; }
  .sub { font-size: 12px; color: var(--secondary-text-color); }
  .save { font-size: 13px; padding: 3px 10px; border-radius: 999px; white-space: nowrap;
          background: var(--success-color, #3b6d11); color: #fff; }
  .grid { display: grid; grid-template-columns: minmax(0, 1fr) repeat(var(--cols), 88px); gap: 8px;
          align-items: center; }
  .row { padding: 10px 0; border-top: 1px solid var(--divider-color); font-size: 13px; cursor: pointer; }
  .row.head { font-size: 11px; color: var(--secondary-text-color); border-top: none; padding: 8px 0 4px;
              cursor: default; }
  .name { display: flex; align-items: center; gap: 6px; min-width: 0; }
  .name .t { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .num { text-align: right; font-variant-numeric: tabular-nums; white-space: nowrap; }
  .pill { font-size: 11px; padding: 2px 8px; border-radius: 999px; white-space: nowrap; flex: none; color: #fff; }
  .pill.best { background: var(--success-color, #3b6d11); }
  .pill.use { background: var(--info-color, #185fa5); }
  .pill.actual { background: var(--primary-color, #534ab7); }
  .row.actual { cursor: default; }
  .used { font-size: 11px; color: var(--secondary-text-color); margin-top: 3px; white-space: nowrap;
          overflow: hidden; text-overflow: ellipsis; }
  .bar i.actual { background: var(--primary-color, #534ab7); }
  .lo { color: var(--success-color, #3b6d11); }
  .hi { color: var(--error-color, #a32d2d); }
  .bar { height: 4px; border-radius: 2px; background: var(--secondary-background-color); margin-top: 6px;
         overflow: hidden; }
  .bar i { display: block; height: 100%; background: var(--disabled-text-color); }
  .bar i.best { background: var(--success-color, #3b6d11); }
  .bar i.use { background: var(--info-color, #185fa5); }
  .warn { color: var(--warning-color, #ba7517); flex: none; }
  .foot { font-size: 11px; color: var(--secondary-text-color); margin-top: 10px; }
  .empty { color: var(--secondary-text-color); font-size: 13px; padding: 8px 0; }
`;

function el(tag, cls, text) {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text !== undefined && text !== null) node.textContent = String(text);
  return node;
}

function money(value) {
  return value === null || value === undefined ? "–" : `$${Number(value).toFixed(2)}`;
}

function diff(value) {
  if (value === null || value === undefined || Math.abs(value) < 0.005) return ["–", ""];
  return [`${value < 0 ? "−" : "+"}$${Math.abs(value).toFixed(2)}`, value < 0 ? "lo" : "hi"];
}

class UtaPlanComparisonCard extends HTMLElement {
  setConfig(config) {
    this._config = { show_last_bill: true, show_bars: true, show_actual: true, sort: "this_bill", ...config };
    this._key = null;
    if (this._hass) this._render();
  }

  set hass(hass) {
    this._hass = hass;
    const state = hass.states[this._config?.entity || ENTITY];
    const key = state ? `${state.state}|${state.last_updated}` : "none";
    if (key !== this._key) {
      this._key = key;
      this._render();
    }
  }

  getCardSize() {
    return 4;
  }

  static getStubConfig() {
    return {};
  }

  static getConfigForm() {
    return {
      schema: [
        { name: "title", selector: { text: {} } },
        { name: "show_actual", selector: { boolean: {} } },
        { name: "show_last_bill", selector: { boolean: {} } },
        { name: "show_bars", selector: { boolean: {} } },
        { name: "sort", selector: { select: { mode: "dropdown", options: [
          { value: "this_bill", label: "This bill" }, { value: "last_bill", label: "Last bill" }] } } },
      ],
      computeLabel: (s) => ({ title: "Title", show_last_bill: "Show last bill", show_actual: "Show Active Tariff's actual figure", show_bars: "Show bars",
                              sort: "Sort by" })[s.name],
    };
  }

  _render() {
    if (!this._config || !this._hass) return;
    if (!this.shadowRoot) this.attachShadow({ mode: "open" });
    const root = this.shadowRoot;
    root.replaceChildren();
    const style = el("style");
    style.textContent = STYLE;
    const card = el("ha-card");
    root.append(style, card);

    const state = this._hass.states[this._config.entity || ENTITY];
    const plans = [...((state && state.attributes.plans) || [])];
    const showLast = this._config.show_last_bill !== false;
    const sortKey = this._config.sort === "last_bill" ? "last_bill" : "this_bill";
    plans.sort((a, b) => (a[sortKey] ?? Infinity) - (b[sortKey] ?? Infinity));
    const cheapest = state ? state.state : null;

    const hd = el("div", "hd");
    const left = el("div");
    left.append(el("div", "title", this._config.title || "Plan comparison"));
    const saving = state && state.attributes.saving_this_bill;
    const inUse = plans.find((p) => p.in_use);
    if (inUse && inUse.start) left.append(el("div", "sub", `This bill from ${inUse.start}`));
    hd.append(left);
    if (saving && saving > 0.005) hd.append(el("span", "save", `Save ${money(saving)} this bill`));
    card.append(hd);

    if (!plans.length) {
      card.append(el("div", "empty",
        "No estimates yet: set Active Tariff's grid energy sensors, then add the plans you want to compare."));
      return;
    }

    const cols = showLast ? 3 : 2;
    const head = el("div", "grid row head");
    head.style.setProperty("--cols", cols);
    head.append(el("div", "", "Plan"), el("div", "num", "This bill"));
    if (showLast) head.append(el("div", "num", "Last bill"));
    head.append(el("div", "num", "vs in use"));
    card.append(head);

    const actual = this._config.show_actual !== false && state ? state.attributes.actual : null;
    const dearest = Math.max(...plans.map((p) => p.this_bill || 0), (actual && actual.this_bill) || 0, 0.01);
    if (actual) card.append(this._actualRow(actual, inUse, cols, showLast, dearest));
    for (const plan of plans) {
      const row = el("div", "grid row");
      row.style.setProperty("--cols", cols);
      row.title = plan.plan;
      const best = plan.plan === cheapest;
      const cell = el("div");
      const name = el("div", "name");
      name.append(el("span", "t", plan.plan));
      if (plan.complete === false) {
        const warn = el("span", "warn", "⚠");
        warn.title = "Not every day of this bill was counted";
        name.append(warn);
      }
      if (best) name.append(el("span", "pill best", "Cheapest"));
      if (plan.in_use) name.append(el("span", "pill use", "In use"));
      cell.append(name);
      if (this._config.show_bars !== false) {
        const bar = el("div", "bar");
        const fill = el("i", best ? "best" : plan.in_use ? "use" : "");
        fill.style.width = `${Math.max(2, Math.round((100 * (plan.this_bill || 0)) / dearest))}%`;
        bar.append(fill);
        cell.append(bar);
      }
      row.append(cell, el("div", "num", money(plan.this_bill)));
      if (showLast) row.append(el("div", "num", money(plan.last_bill)));
      const [text, cls] = plan.in_use ? ["–", ""] : diff(plan.vs_in_use);
      row.append(el("div", `num ${cls}`, text));
      if (plan.entity_id) {
        row.addEventListener("click", () => {
          this.dispatchEvent(new CustomEvent("hass-more-info", {
            detail: { entityId: plan.entity_id }, bubbles: true, composed: true }));
        });
      }
      card.append(row);
    }
    card.append(el("div", "foot",
      "Your readings priced on each plan: supply, usage, control loads and demand, less feed-in. " +
      (actual ? "Actual: what Active Tariff counted, on whichever plan was in use each day. " : "") +
      "Discounts aren't included."));
  }

  _actualRow(actual, inUse, cols, showLast, dearest) {
    // What Active Tariff counted, on the plan in use each day: differs from the plan rows after a switch mid-bill
    const row = el("div", "grid row actual");
    row.style.setProperty("--cols", cols);
    const cell = el("div");
    const name = el("div", "name");
    name.append(el("span", "t", "Active Tariff"));
    if (actual.complete === false) {
      const warn = el("span", "warn", "⚠");
      warn.title = "Active Tariff wasn't counting from the first day of this bill";
      name.append(warn);
    }
    name.append(el("span", "pill actual", "Actual"));
    cell.append(name);
    const used = actual.plans_used || [];
    if (used.length > 1) {
      const text = used.map((u) => `${u.plan || "No plan"} from ${u.from}`).join(" · ");
      const line = el("div", "used", text);
      line.title = text;
      cell.append(line);
    }
    if (this._config.show_bars !== false) {
      const bar = el("div", "bar");
      const fill = el("i", "actual");
      fill.style.width = `${Math.max(2, Math.round((100 * (actual.this_bill || 0)) / dearest))}%`;
      bar.append(fill);
      cell.append(bar);
    }
    row.append(cell, el("div", "num", money(actual.this_bill)));
    if (showLast) {
      const last = el("div", "num", money(actual.last_bill));
      const before = actual.plans_used_last_bill || [];
      if (before.length > 1) last.title = before.map((u) => `${u.plan || "No plan"} from ${u.from}`).join(" · ");
      row.append(last);
    }
    const [text, cls] = inUse ? diff(actual.this_bill - inUse.this_bill) : ["–", ""];
    row.append(el("div", `num ${cls}`, text));
    return row;
  }
}

if (!customElements.get("uta-plan-comparison-card")) {
  customElements.define("uta-plan-comparison-card", UtaPlanComparisonCard);
  window.customCards = window.customCards || [];
  window.customCards.push({
    type: "uta-plan-comparison-card",
    name: "Plan comparison",
    description: "Utility Tariff Assistant: your usage priced on each of your plans, cheapest first.",
    preview: false,
    documentationURL: "https://github.com/Roving-Ronin/Utility-Tariff-Assistant#plan-comparison",
  });
}
