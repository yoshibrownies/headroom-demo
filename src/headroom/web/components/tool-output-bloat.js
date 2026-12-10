// Analytics component: Tool-output bloat. A socket: registered, not built yet. Its data function answers
// {"status": "not built", ...} (headroom/analytics/components.py); whoever builds it replaces this
// card. Data: GET /api/analytics/tool-output-bloat
window.Headroom.components["tool-output-bloat"] = { render: (el, d) => window.Headroom.notBuilt(el, d) };
