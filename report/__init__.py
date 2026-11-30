"""Daily health report: metrics (metrics.py) and the HTML page (render.py).

Everything here is pure computation on Google Health API JSON -- no network calls,
so it can be unit-tested offline. google_health_mcp.py fetches the data and calls in.
"""
