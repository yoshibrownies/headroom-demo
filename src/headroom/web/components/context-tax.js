// Analytics component: Context tax. When a new task starts in an old chat, everything from the tasks
// before it is re-read on each of its replies. Counts what the later tasks carried, past the chat's
// own startup. Data: GET /api/analytics/context-tax (headroom/analytics/cost.py). Helpers come from window.Headroom.
{
const { esc, fmt } = window.Headroom;

window.Headroom.components["context-tax"] = {
  css: `.ct-rows{display:flex;flex-direction:column;gap:14px}
.ct-top{display:flex;justify-content:space-between;gap:10px}.ct-top span{white-space:nowrap;font-variant-numeric:tabular-nums}
.ct-bar{height:10px;border-radius:5px;background:var(--card2);overflow:hidden;margin:6px 0 4px}.ct-bar i{display:block;height:100%;background:var(--new)}
.ct-tip{background:var(--card2);border-radius:12px;padding:12px 14px}`,
  render(el, d) {
    const when = d.timeframe ? d.timeframe.label : "";
    if (d.empty) {
      el.innerHTML = `<section class="card empty"><h2>No new task in an old chat${when ? ": " + esc(when.toLowerCase()) : ""}</h2><p class="muted">No task in this timeframe followed earlier work in the same chat.</p></section>`;
      return when;
    }
    const top = Math.max(...d.projects.map((p) => p.tax), 1);
    el.innerHTML = `<section class="card"><div><h2>${d.share}% of your tokens re-read earlier tasks</h2>
      <p class="sub">${d.tasks} task${d.tasks === 1 ? "" : "s"} started in a chat that already had work in it; a typical one carried ${esc(fmt(d.median_carried))} tokens.${d.big ? ` ${d.big} carried over ${esc(fmt(d.big_at))}.` : ""}</p></div>
      ${d.projects.length ? `<div class="ct-rows">${d.projects.map((p) => `<div>
        <div class="ct-top"><b>${esc(p.project)}</b><span>${esc(fmt(p.tax))} tokens</span></div>
        <div class="ct-bar"><i style="width:${Math.max(Math.round(100 * p.tax / top), 1)}%"></i></div>
      </div>`).join("")}</div>` : ""}
      <p class="ct-tip"><b>Try:</b> when you switch to a new task, /clear first. If you need the old work, ask for a short handoff note and paste it after.</p>
    </section>`;
    return when;
  },
};
}
