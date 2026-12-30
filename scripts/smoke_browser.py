"""Real Chromium, synthetic same-origin site, no network needed."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent_playground.runtime.browser import render

url = "https://example.org/"
seen = []


def fixture(target, *, resource=False):
    seen.append(target)
    if target == url:
        return """<body>pending<script>
        fetch('https://other.example/denied').catch(()=>{});
        fetch('/data').then(r=>r.json()).then(d=>document.body.innerText=d.text);
        </script></body>""", b"text/html"
    if target == url + "data":
        return '{"text":"dynamic-content-ok"}', b"application/json"
    raise AssertionError("Unexpected resource")


result = render(url, loader=fixture)
if seen != [url, url + "data"] or result != url + "\ndynamic-content-ok":
    raise AssertionError((seen, result))
print("PASS: JS, same-origin JSON, blocked third-party request")
