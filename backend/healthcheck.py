"""Container health check; use the public Host header when host checks are enabled."""

import os
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

origin = os.getenv("PUBLIC_ORIGIN") or os.getenv("RENDER_EXTERNAL_URL") or "http://localhost"
request = Request(
    f"http://127.0.0.1:{int(os.getenv('PORT', '8000'))}/health",
    headers={"Host": urlsplit(origin).netloc},
)
with urlopen(request, timeout=5) as response:
    if response.status != 200:
        raise SystemExit(1)
