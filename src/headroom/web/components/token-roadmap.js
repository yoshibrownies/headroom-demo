// Analytics component: Token roadmap. Where this week's tokens went, cached and new kept apart.
// Data: GET /api/analytics/token-roadmap (headroom/analytics/roadmap.py). Uses the page's shared
// helpers and card styles (window.Headroom, analytics.html). Blue stripes = cached, green = new.
{
const { fmt, pct, esc, date, stripes } = window.Headroom;

const css = `
.tr-change{font-size:15px;color:var(--muted)}.tr-change b{color:var(--ink)}
.tr-pair{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px}
.tr-fig{background:var(--card2);border-radius:14px;padding:14px}
.tr-fig .v{font-size:26px;font-weight:700;white-space:nowrap}
.tr-fig .what{font-size:14px;color:var(--muted)}
.tr-chart{position:relative;height:230px}.tr-chart svg{position:absolute;inset:0;width:100%;height:100%}
.tr-rows{display:flex;flex-direction:column;gap:14px}
.tr-top{display:flex;justify-content:space-between;gap:10px}.tr-top b{overflow-wrap:anywhere}.tr-top span{white-space:nowrap;font-variant-numeric:tabular-nums}
.tr-bar{display:flex;height:10px;border-radius:5px;overflow:hidden;background:var(--card2);margin:6px 0 4px}.tr-bar i{display:block;height:100%}
.tr-lever{border-color:color-mix(in srgb,var(--new) 45%,var(--line))}
.tr-lever h3{font-size:24px;line-height:1.2;margin:0}
.tr-save{display:inline-block;background:color-mix(in srgb,var(--new) 16%,transparent);color:var(--new);border-radius:999px;padding:4px 12px;font-weight:600;font-size:15px;align-self:flex-start}
.tr-action{background:var(--card2);border-radius:12px;padding:12px 14px}
.tr-key{margin-bottom:16px}`;

function weekCard(d) {
  const t = d.total;
  const n = d.days.length;
  const before = d.timeframe && d.timeframe.key === "today" ? "yesterday by this time" : `the ${n} day${n === 1 ? "" : "s"} before`;
  const change = d.change_pct === null ? "" :
    `<p class="tr-change"><b>${d.change_pct > 0 ? "↑" : "↓"} ${Math.abs(d.change_pct)}%</b> vs ${before}</p>`;
  return `<section class="card"><div><h2>${d.timeframe ? esc(d.timeframe.label) : "This week"}</h2><p class="sub">All the tokens Claude used for you.</p></div>
    <div><div class="big">${fmt(t.total)}</div>${change}</div>
    <div class="tr-pair">
      <div class="tr-fig" title="${t.cached.toLocaleString()} tokens"><div class="what"><i class="sw c"></i>Cached</div><div class="v">${fmt(t.cached)}</div><div class="what">${pct(t.cached, t.total)} · Claude re-reading the chat</div></div>
      <div class="tr-fig" title="new context ${t.new_context.toLocaleString()} · uncached input ${t.new_input.toLocaleString()} · written by Claude ${t.output.toLocaleString()}"><div class="what"><i class="sw n"></i>New</div><div class="v">${fmt(t.new)}</div><div class="what">${pct(t.new, t.total)} · ${fmt(t.output)} of it written by Claude</div></div>
    </div></section>`;
}

function drawDays(svg, days) {
  const W = svg.clientWidth, H = svg.clientHeight, L = 52, B = 24, T = 10;
  if (W < 160 || H < 100) return;  // not laid out yet
  const max = Math.max(1, ...days.map((x) => x.cached + x.new));
  const step = Math.pow(10, Math.floor(Math.log10(max)));
  const tick = [1, 2, 2.5, 5, 10].map((m) => m * step).find((s) => max / s <= 4);
  const top = Math.ceil(max / tick) * tick;
  const y = (v) => T + (H - T - B) * (1 - v / top);
  const bw = (W - L) / days.length;
  let out = `<defs><pattern id="tr-st" width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)"><rect width="6" height="6" fill="var(--cool2)"/><rect width="3" height="6" fill="var(--cool)"/></pattern></defs>`;
  for (let v = 0; v <= top; v += tick) out += `<line x1="${L}" x2="${W}" y1="${y(v)}" y2="${y(v)}" stroke="var(--line)"/><text x="${L - 8}" y="${y(v) + 4}" text-anchor="end">${fmt(v).replace(".0", "")}</text>`;
  days.forEach((d, i) => {
    const x = L + i * bw + bw * 0.2, w = bw * 0.6, yc = y(d.cached), yn = y(d.cached + d.new);
    const tip = `${date(d.date)}|Cached ${d.cached.toLocaleString()}|New ${d.new.toLocaleString()}`;
    out += `<g data-tip="${esc(tip)}"><rect x="${L + i * bw}" y="${T}" width="${bw}" height="${H - T - B}" fill="transparent"/>`;
    out += `<rect x="${x}" y="${yc}" width="${w}" height="${y(0) - yc}" fill="url(#tr-st)" rx="3"/>`;
    if (d.new) out += `<rect x="${x}" y="${yn}" width="${w}" height="${Math.max(2, yc - yn)}" fill="var(--new)" rx="2"/>`;
    out += `</g><text x="${x + w / 2}" y="${H - 6}" text-anchor="middle">${esc(d.label)}</text>`;
  });
  svg.innerHTML = out;
  svg.setAttribute("aria-label", days.map((d) => `${d.label}: ${fmt(d.cached)} cached, ${fmt(d.new)} new`).join("; "));
}

function projectCard(d) {
  const max = Math.max(...d.projects.map((p) => p.total));
  const rows = d.projects.map((p) => {
    const helpers = p.helper_share >= 0.2 ? ` · ${Math.round(100 * p.helper_share)}% by sub-agents` : "";
    return `<div><div class="tr-top"><b>${esc(p.name)}</b><span>${fmt(p.total)}</span></div>
      <div class="tr-bar" style="width:${Math.max(4, 100 * p.total / max)}%"><i style="width:${100 * p.cached / p.total}%;background:${stripes}"></i><i style="width:${100 * p.new / p.total}%;background:var(--new)"></i></div>
      <div class="small muted">${pct(p.cached, p.total)} cached · ${fmt(p.new)} new${helpers}</div></div>`;
  }).join("");
  return `<section class="card"><div><h2>Where it went</h2><p class="sub">Your projects, biggest first.</p></div><div class="tr-rows">${rows}</div></section>`;
}

function leverCard(d) {
  const l = d.lever, head = `<div><h2>One thing to change</h2><p class="sub">Picked from your own week.</p></div>`;
  if (!l) return `<section class="card">${head}<p>Nothing stands out this week. Keep doing what you're doing.</p></section>`;
  return `<section class="card tr-lever">${head}<h3>${esc(l.title)}</h3><p>${esc(l.why)}</p>
    <div class="tr-action"><b>Try:</b> ${esc(l.action)}</div>
    <span class="tr-save">Saves about ${fmt(l.saving)} ${esc(l.saving_of)} a week (estimate)</span></section>`;
}

window.Headroom.components["token-roadmap"] = {
  css,
  render(el, d) {
    if (d.empty) {
      const when = d.timeframe ? d.timeframe.label.toLowerCase() : "last 7 days";
      el.innerHTML = `<section class="card empty"><h2>No Claude Code history: ${esc(when)}</h2><p class="muted">Use Claude Code for a while, or pick a longer timeframe.</p></section>`;
      return d.timeframe ? d.timeframe.label : "Last 7 days";
    }
    // The cached/new key: this card's own (Sam, 7 Dec), not the page header's.
    el.innerHTML = `<div class="key tr-key"><span><i class="sw c"></i>Cached: Claude re-reading the chat it already saw</span><span><i class="sw n"></i>New: read for the first time, or written by Claude</span></div><div class="grid">${weekCard(d)}<section class="card"><div><h2>Day by day</h2><p class="sub">Hover a day for exact counts.</p></div><div class="tr-chart"><svg role="img"></svg></div></section>${projectCard(d)}${leverCard(d)}</div>`;
    const svg = el.querySelector(".tr-chart svg");
    new ResizeObserver(() => drawDays(svg, d.days)).observe(svg.parentNode);
    return `${date(d.period.start)} to ${date(d.period.end)}`;
  },
};
}
