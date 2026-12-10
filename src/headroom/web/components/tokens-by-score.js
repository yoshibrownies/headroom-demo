// Analytics component: Tokens per task by score. Complex tasks grouped by how many of the 7 points
// their prompt met, with the median tokens each band's tasks used. A band needs a few tasks before it
// shows a number. Not a controlled test: harder tasks may get both better prompts and more tokens.
// Data: GET /api/analytics/tokens-by-score (headroom/analytics/cost.py). Helpers come from window.Headroom.
{
const { esc, fmt } = window.Headroom;

window.Headroom.components["tokens-by-score"] = {
  css: `.ts-rows{display:flex;flex-direction:column;gap:14px}
.ts-top{display:flex;justify-content:space-between;gap:10px}.ts-top span{white-space:nowrap;font-variant-numeric:tabular-nums}
.ts-bar{height:10px;border-radius:5px;background:var(--card2);overflow:hidden;margin:6px 0 4px}.ts-bar i{display:block;height:100%;background:var(--new)}`,
  render(el, d) {
    const when = d.timeframe ? d.timeframe.label : "";
    if (d.empty) {
      el.innerHTML = `<section class="card empty"><h2>No scored tasks${when ? ": " + esc(when.toLowerCase()) : ""}</h2><p class="muted">Bigger tasks get a score; pick a longer timeframe or keep using Claude Code.</p></section>`;
      return when;
    }
    const coach = { held: "held by the coach", tip: "a tip", silent: "no note" };
    const top = Math.max(...d.bands.map((b) => b.median || 0), 1);
    const head = d.weak != null && d.strong != null
      ? `A 0-2 point task used ${fmt(d.weak)} tokens; a 5-7 point one used ${fmt(d.strong)}`
      : "Too few scored tasks in a band to compare yet";
    el.innerHTML = `<section class="card"><div><h2>${esc(head)}</h2>
      <p class="sub">Median tokens per task, ${d.tasks} bigger task${d.tasks === 1 ? "" : "s"}. A band shows a number from ${d.min_tasks} tasks.</p></div>
      <div class="ts-rows">${d.bands.map((b) => `<div>
        <div class="ts-top"><b>${esc(b.label)}</b><span>${b.median == null ? "too few" : esc(fmt(b.median)) + " tokens"} · ${b.tasks} task${b.tasks === 1 ? "" : "s"}</span></div>
        <div class="ts-bar"><i style="width:${b.median == null ? 0 : Math.max(Math.round(100 * b.median / top), 1)}%"></i></div>
        <div class="small muted">${esc(coach[b.coach] || "")}${b.median == null ? "" : ` · ${b.redo_share}% needed a redo · ${b.follow_ups} follow-up${b.follow_ups === 1 ? "" : "s"}`}</div>
      </div>`).join("")}</div>
      <p class="small muted">Not a controlled test: harder tasks can get both better prompts and more tokens.</p>
    </section>`;
    return when;
  },
};
}
