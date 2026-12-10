// Analytics component: Moments where you could have done better. Two kinds, newest or costliest first:
// a prompt the mod held that was sent unchanged (with links to the Plan and build step of each point it
// was missing), and a new task started in a chat already full of earlier work (what /clear could have
// saved, if the task was unrelated). No prompt text: scores, point names, times and token counts only.
// Data: GET /api/analytics/moments (headroom/analytics/moments.py). Helpers come from window.Headroom.
{
const { esc, fmt } = window.Headroom;

const when = (t) => {
  const d = new Date(t);
  return isNaN(d) ? "" : d.toLocaleString([], { weekday: "short", month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
};
const where = (p) => (p ? ` · ${esc(p)}` : "");
const more = (n) => (n ? `<p class="small muted">And ${n} more.</p>` : "");
// Only the app's own step links: a point name from the log never makes its own URL.
const step = (m) => (/^\/plan#step-[a-z]+$/.test(m.step) ? `<a href="${m.step}">${esc(m.title)}</a>` : esc(m.title));

window.Headroom.components["moments"] = {
  css: `.mo-list{list-style:none;margin:0;padding:0;display:flex;flex-direction:column;gap:12px}
.mo-list li{background:var(--card2);border-radius:12px;padding:12px 14px}
.mo-top{display:flex;justify-content:space-between;gap:10px;flex-wrap:wrap}.mo-top span{font-variant-numeric:tabular-nums}
.mo-sec{display:flex;flex-direction:column;gap:10px}`,
  render(el, d) {
    const label = d.timeframe ? d.timeframe.label : "";
    if (d.empty) {
      el.innerHTML = `<section class="card empty"><h2>Nothing missed${label ? ": " + esc(label.toLowerCase()) : ""}</h2><p class="muted">No held prompt was sent unchanged, and no new task started in a chat full of earlier work.</p></section>`;
      return label;
    }
    const held = d.held, full = d.carried;
    const heldRows = held.rows.map((r) => `<li>
      <div class="mo-top"><b>Sent a held prompt unchanged</b><span class="small muted">${esc(when(r.t))}${where(r.project)}</span></div>
      <div class="small">${r.score10 == null ? "" : `It scored ${r.score10}/10. `}${r.missing.length ? `Missing: ${r.missing.map(step).join(", ")}.` : ""}</div>
    </li>`).join("");
    const fullRows = full.rows.map((r) => `<li>
      <div class="mo-top"><b>New task in a full chat</b><span class="small muted">${esc(when(r.t))}${where(r.project)}</span></div>
      <div class="small">It began with ${esc(fmt(r.carried))} tokens of earlier work, re-read by ${r.replies} repl${r.replies === 1 ? "y" : "ies"}: /clear could have saved about ${esc(fmt(r.saving))} tokens, if the task was unrelated.</div>
    </li>`).join("");
    el.innerHTML = `<section class="card"><div><h2>${held.count + full.count} moment${held.count + full.count === 1 ? "" : "s"} you could have done better</h2>
      <p class="sub">Held prompts sent anyway, and new tasks started in a chat that was already full. /clear could have saved about ${esc(fmt(full.saving))} tokens in all.</p></div>
      ${held.count ? `<div class="mo-sec"><h3 class="label">Held, then sent unchanged (${held.count})</h3><ol class="mo-list">${heldRows}</ol>${more(held.left_off)}</div>` : ""}
      ${full.count ? `<div class="mo-sec"><h3 class="label">New task in a full chat (${full.count}), costliest first</h3><ol class="mo-list">${fullRows}</ol>${more(full.left_off)}</div>` : ""}
      <p class="small muted">Only the moments themselves: no prompt text. A new task may have needed the earlier work; Headroom can't tell a new topic apart yet.</p>
    </section>`;
    return label;
  },
};
}
