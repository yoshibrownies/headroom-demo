// Analytics component: Startup weight. What each chat reads before you type (CLAUDE.md, tools,
// skills, memory), taken from the first reply's input, and what re-reading it on every reply cost.
// Data: GET /api/analytics/startup-weight (headroom/analytics/cost.py). Helpers come from window.Headroom.
{
const { esc, fmt } = window.Headroom;

window.Headroom.components["startup-weight"] = {
  css: `.sw-rows{display:flex;flex-direction:column;gap:14px}
.sw-top{display:flex;justify-content:space-between;gap:10px}.sw-top span{white-space:nowrap;font-variant-numeric:tabular-nums}
.sw-bar{height:10px;border-radius:5px;background:var(--card2);overflow:hidden;margin:6px 0 4px}.sw-bar i{display:block;height:100%;background:var(--new)}
.sw-tip{background:var(--card2);border-radius:12px;padding:12px 14px}`,
  render(el, d) {
    const when = d.timeframe ? d.timeframe.label : "";
    if (d.empty) {
      el.innerHTML = `<section class="card empty"><h2>No chats started${when ? ": " + esc(when.toLowerCase()) : ""}</h2><p class="muted">${d.continued ? `${d.continued} chat${d.continued === 1 ? "" : "s"} continued an earlier one, so ${d.continued === 1 ? "it isn't" : "they aren't"} counted. ` : ""}Use Claude Code for a while, or pick a longer timeframe.</p></section>`;
      return when;
    }
    const top = Math.max(...d.projects.map((p) => p.median), 1);
    el.innerHTML = `<section class="card"><div><h2>A chat starts with about ${esc(fmt(d.median))} tokens before you type</h2>
      <p class="sub">${d.chats} chat${d.chats === 1 ? "" : "s"}. Every reply re-reads it: ${d.share}% of their tokens went to that.${d.continued ? ` ${d.continued} chat${d.continued === 1 ? "" : "s"} that continued an earlier one (forked or resumed) ${d.continued === 1 ? "is" : "are"} left out.` : ""}</p></div>
      ${d.projects.length ? `<div class="sw-rows">${d.projects.map((p) => `<div>
        <div class="sw-top"><b>${esc(p.project)}</b><span>${esc(fmt(p.median))} tokens · ${p.chats} chat${p.chats === 1 ? "" : "s"}</span></div>
        <div class="sw-bar"><i style="width:${Math.max(Math.round(100 * p.median / top), 1)}%"></i></div>
      </div>`).join("")}</div>` : ""}
      <p class="sw-tip"><b>Try:</b> keep CLAUDE.md short and turn off tools and skills a project doesn't use. Everything loaded at the start is paid for on every reply.</p>
    </section>`;
    return when;
  },
};
}
