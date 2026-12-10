// Analytics component: Retry rate by missing point. A socket: registered, not built yet. Its data function answers
// {"status": "not built", ...} (headroom/analytics/components.py); whoever builds it replaces this
// card. Data: GET /api/analytics/retry-by-point
window.Headroom.components["retry-by-point"] = { render: (el, d) => window.Headroom.notBuilt(el, d) };
