// Analytics component: Holds. What people did after the mod held a prompt: edited and improved it,
// sent it as it was, or left it (PLAN.md 1.3). Data: GET /api/analytics/holds
// (headroom/analytics/holds.py over the mod's own logs). Helpers come from window.Headroom.
{
const { esc, pct } = window.Headroom;

window.Headroom.components["holds"] = {
  css: `.hd-figs{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px}
@media(max-width:640px){.hd-figs{grid-template-columns:minmax(0,1fr)}}
.hd-fig{background:var(--card2);border-radius:12px;padding:14px}.hd-fig .v{font-family:var(--font-mono);font-size:28px}
.hd-fig .what{font-size:14px;color:var(--muted)}`,
  render(el, d) {
    const when = d.timeframe ? d.timeframe.label : "";
    if (!d.holds) {
      el.innerHTML = `<section class="card empty"><h2>No holds${when ? ": " + esc(when.toLowerCase()) : ""}</h2><p class="muted">The mod holds a complex task that meets fewer than 3 of the 7 points. None was held in this timeframe.</p></section>`;
      return when;
    }
    const fig = (v, what) => `<div class="hd-fig"><div class="v">${v}</div><div class="what">${what}</div></div>`;
    const top = (d.missing_at_hold || [])[0];
    el.innerHTML = `<section class="card"><div><h2>${d.holds} hold${d.holds === 1 ? "" : "s"}</h2><p class="sub">In ${d.chats} chat${d.chats === 1 ? "" : "s"}.</p></div>
      <div class="hd-figs">
        ${fig(pct(d.improved, d.holds), `edited and improved (${d.improved} of ${d.holds})`)}
        ${fig(pct(d.sent_unchanged, d.holds), `sent as it was (${d.sent_unchanged})`)}
        ${fig(pct(d.unanswered + d.dismissed, d.holds), `left or dismissed (${d.unanswered + d.dismissed})`)}
      </div>
      ${top ? `<p>Missing most often when held: <b>${esc(top[0])}</b>. Add it before you press Enter.</p>` : ""}
      ${d.average_gain !== null ? `<p class="small muted">An edited prompt gained ${d.average_gain} points out of 10 on average.</p>` : ""}
    </section>`;
    return when;
  },
};
}
