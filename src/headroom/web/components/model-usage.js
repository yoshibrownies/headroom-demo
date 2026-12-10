// Analytics component: Model usage. Which models did the work, and their share of the tokens
// (cached and new together), helpers included. Data: GET /api/analytics/model-usage
// (headroom/analytics/usage.py over turns.model and agent_turns.model). Helpers come from window.Headroom.
{
const { esc, fmt } = window.Headroom;

window.Headroom.components["model-usage"] = {
  css: `.mu-rows{display:flex;flex-direction:column;gap:14px}
.mu-top{display:flex;justify-content:space-between;gap:10px}.mu-top span{white-space:nowrap;font-variant-numeric:tabular-nums}
.mu-bar{height:10px;border-radius:5px;background:var(--card2);overflow:hidden;margin:6px 0 4px}.mu-bar i{display:block;height:100%;background:var(--new)}`,
  render(el, d) {
    const when = d.timeframe ? d.timeframe.label : "";
    if (d.empty) {
      el.innerHTML = `<section class="card empty"><h2>No replies${when ? ": " + esc(when.toLowerCase()) : ""}</h2><p class="muted">Use Claude Code for a while, or pick a longer timeframe.</p></section>`;
      return when;
    }
    const top = d.models[0];
    el.innerHTML = `<section class="card"><div><h2>${esc(top.model)} did ${top.share}% of the work</h2>
      <p class="sub">${fmt(d.total)} tokens across ${d.models.length} model${d.models.length === 1 ? "" : "s"}. A big model on small tasks costs more of your limit.</p></div>
      <div class="mu-rows">${d.models.map((m) => `<div>
        <div class="mu-top"><b>${esc(m.model)}</b><span>${fmt(m.tokens)} · ${m.share}%</span></div>
        <div class="mu-bar"><i style="width:${Math.max(m.share, 1)}%"></i></div>
        <div class="small muted">${m.replies.toLocaleString()} replies${m.helper_share ? ` · ${m.helper_share}% by helpers` : ""}</div>
      </div>`).join("")}</div></section>`;
    return when;
  },
};
}
