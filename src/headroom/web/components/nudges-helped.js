// Analytics component: Nudges that helped. For each nudge, how often people did what it suggested
// when they saw it, against the small share it was held back from, and tokens per prompt before and
// after it (PLAN.md 1.3). Data: GET /api/analytics/nudges-helped
// (headroom/analytics/nudges.py). Shared helpers and card styles come from window.Headroom (analytics.html).
{
const { esc } = window.Headroom;

const css = `
.nh-rows{display:flex;flex-direction:column;gap:14px}
.nh-top{display:flex;justify-content:space-between;gap:10px;align-items:baseline}.nh-top b{overflow-wrap:anywhere}
.nh-pair{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px;margin-top:8px}
.nh-fig{background:var(--card2);border-radius:14px;padding:12px}.nh-fig .v{font-size:24px;font-weight:700}.nh-fig .what{font-size:14px;color:var(--muted)}
.nh-tag{display:inline-block;border-radius:999px;padding:3px 12px;font-weight:600;font-size:14px;background:var(--card2);color:var(--muted)}
.nh-tag.helped{background:color-mix(in srgb,var(--new) 16%,transparent);color:var(--new)}`;

const rate = (r) => (r === null ? "no data yet" : `${Math.round(100 * r)}%`);
const label = { helped: "Helped", no_clear_effect: "No clear effect", too_early: "Too early to tell" };
const change = (c) => (c === null ? "no data yet" : `${c > 0 ? "+" : c < 0 ? "−" : ""}${Math.round(100 * Math.abs(c))}%`);

function tokens(n, w) {
  if (n.tokens_note === "new_chat") {
    return `<p class="small muted">Tokens are not compared for this one: taking it means /clear, which starts a new chat, so there is no "after" in the same chat.</p>`;
  }
  if (!n.tokens) return "";
  const fig = (g, what) => `<div class="nh-fig"><div class="what">${what}</div><div class="v">${change(g.change)}</div><div class="what">${g.n === 0 ? "no chat with prompts on both sides yet" : `${g.before.toLocaleString("en-US")} → ${g.after.toLocaleString("en-US")} tokens per prompt (middle of ${g.n} chat${g.n === 1 ? "" : "s"})`}</div></div>`;
  return `<div class="nh-pair">${fig(n.tokens.shown, "Tokens per prompt after the nudge")}${fig(n.tokens.held_back, "Same, nudge held back")}</div>
    <p class="small muted">The ${w} prompts after the nudge against the ${w} before it, in the same chat (the nudge's own prompt left out). Tokens grow as a chat goes on; the held-back figure shows by how much without the nudge.</p>`;
}

function card(n, min, w) {
  const total = n.shown + n.held_back;
  const why = n.verdict === "too_early"
    ? `Needs at least ${min} nudges shown and ${min} held back to compare (${n.shown} shown, ${n.held_back} held back so far).`
    : n.lift === null ? "" : `${n.lift_points} point${n.lift_points === 1 ? "" : "s"} ${n.lift >= 0 ? "more" : "fewer"} people did it when they saw the nudge.`;
  return `<section class="card"><div class="nh-top"><b>${esc(n.id)}</b><span class="nh-tag ${n.verdict === "helped" ? "helped" : ""}">${label[n.verdict]}</span></div>
    <p class="sub">Suggests /${esc(n.skill)} · fired ${total} time${total === 1 ? "" : "s"}.</p>
    <div class="nh-pair">
      <div class="nh-fig"><div class="what">Did it after seeing the nudge</div><div class="v">${rate(n.shown_rate)}</div><div class="what">${n.accepted_shown} of ${n.shown}</div></div>
      <div class="nh-fig"><div class="what">Did it anyway (nudge held back)</div><div class="v">${rate(n.held_back_rate)}</div><div class="what">${n.accepted_held_back} of ${n.held_back}</div></div>
    </div><p class="small muted">${esc(why)}</p>${tokens(n, w)}</section>`;
}

window.Headroom.components["nudges-helped"] = {
  css,
  render(el, d) {
    if (d.empty) {
      el.innerHTML = `<section class="card empty"><h2>No nudges yet</h2><p class="muted">Install the skills (headroom skills install), restart Claude Code and keep working. Nudges show up here once they have fired.</p></section>`;
      return "";
    }
    el.innerHTML = `<div class="grid">${d.nudges.map((n) => card(n, d.min_group, d.token_window)).join("")}</div>
      <p class="small muted">About 1 in 10 nudges is held back on purpose, so there is something to compare with. Only the suggested command counts (or /clear for a handoff); no prompt text is stored.</p>`;
    return d.timeframe ? d.timeframe.label : d.days ? `Last ${d.days} days` : "All time";
  },
};
}
