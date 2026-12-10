// Analytics component: Limit hits. How often Claude Code said a usage limit was reached, counted
// as hits, not records (PLAN.md 1.3). Data: GET /api/analytics/limit-hits
// (headroom/analytics/limits.py over the store's limit_hits table). Helpers come from window.Headroom.
{
const { esc } = window.Headroom;

window.Headroom.components["limit-hits"] = {
  render(el, d) {
    const when = d.timeframe ? d.timeframe.label : "";
    if (!d.hits) {
      el.innerHTML = `<section class="card empty"><h2>No limit hits${when ? ": " + esc(when.toLowerCase()) : ""}</h2><p class="muted">Claude Code did not report reaching a usage limit in this timeframe.</p></section>`;
      return when;
    }
    const limits = Object.entries(d.by_limit || {}).map(([name, n]) => `<li>${esc(name)}: ${n}</li>`).join("");
    el.innerHTML = `<section class="card"><div><h2>${d.hits} limit hit${d.hits === 1 ? "" : "s"}</h2><p class="sub">From ${d.records} Claude Code record${d.records === 1 ? "" : "s"}.</p></div>
      <ul>${limits}</ul>
      <p>To hit it less: split big tasks, start fresh chats, or try <code>/caveman</code> for shorter replies.</p>
      <p class="small muted">${esc(d.rule || "")}</p>
    </section>`;
    return when;
  },
};
}
