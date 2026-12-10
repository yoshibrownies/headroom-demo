// Analytics component: Model fit. A socket: registered, not built yet. Its data function answers
// {"status": "not built", ...} (headroom/analytics/components.py); whoever builds it replaces this
// card. Data: GET /api/analytics/model-fit
window.Headroom.components["model-fit"] = { render: (el, d) => window.Headroom.notBuilt(el, d) };
