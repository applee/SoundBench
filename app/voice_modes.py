"""Speaker conditioning tables, also used by the lightweight CLI."""

PROTECTION = {
    "natural": "自然表演",
    "identity": "声线优先",
    "steady": "稳中加强",
    "balanced": "均衡表演",
    "forward": "加强表演",
    "open": "放开表演",
}
WEIGHTS = {
    "identity": 0.0,
    "steady": 0.125,
    "balanced": 0.25,
    "forward": 0.375,
    "open": 0.5,
    "natural": 1.0,
}
