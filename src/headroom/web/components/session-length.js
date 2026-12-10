// Analytics component: Session length. How long chats run, counting only active time (a break of
// more than 30 minutes between replies is left out), and how much of the tokens went to long
// chats. Data: GET /api/analytics/session-length (headroom/analytics/usage.py). Helpers come from window.Headroom.
{
const { esc, fmt } = window.Headroom;

window.Headroom.components["session-length"] = {
  css: `.sl-rows{display:flex;flex-direction:column;gap:14px}
.sl-top{display:flex;justify-content:space-between;gap:10px}.sl-top span{white-space:nowrap;font-variant-numeric:tabular-nums}
.sl-bar{height:10px;border-radius:5px;background:var(--card2);overflow:hidden;margin:6px 0 4px}.sl-bar i{display:block;height:100%;background:var(--new)}
.sl-tip{background:var(--card2);border-radius:12px;padding:12px 14px}`,
  render(el, d) {
    const when = d.timeframe ? d.timeframe.label : "";
    if (d.empty) {
      el.innerHTML = `<section class="card empty"><h2>No chats${when ? ": " + esc(when.toLowerCase()) : ""}</h2><p class="muted">Use Claude Code for a while, or pick a longer timeframe.</p></section>`;
      return when;
    }
    const hours = d.long_hours;
    const head = d.long_chats
      ? `${d.long_share}% of your tokens went to ${d.long_chats} chat${d.long_chats === 1 ? "" : "s"} over ${hours} hours`
      : `No chat ran over ${hours} hours`;
    el.innerHTML = `<section class="card"><div><h2>${esc(head)}</h2>
      <p class="sub">${d.chats} chat${d.chats === 1 ? "" : "s"}; a typical one ran ${d.median_minutes} minutes of active time.</p></div>
      <div class="sl-rows">${d.buckets.map((b) => `<div>
        <div class="sl-top"><b>${esc(b.label)}</b><span>${b.chats} chat${b.chats === 1 ? "" : "s"} · ${fmt(b.tokens)} tokens</span></div>
        <div class="sl-bar"><i style="width:${Math.max(b.share, b.tokens ? 1 : 0)}%"></i></div>
        <div class="small muted">${b.share}% of the tokens</div>
      </div>`).join("")}</div>
      ${d.long_chats ? `<p class="sl-tip"><b>Try:</b> in a long chat, ask for a handoff note, then /clear and paste it. Each reply in a long chat re-reads everything before it.</p>` : ""}
    </section>`;
    return when;
  },
};
}
