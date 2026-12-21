"""Build the installable app page for GitHub Pages into docs/ from listen_along.py.

The app page is the same page the program serves, but hosted over HTTPS so browsers
(Firefox included) install it as a real app in its own window. It talks to Listen Along
running on the same phone at http://127.0.0.1:8777. Run: python make_shell.py
"""
import base64
import json
import re
from pathlib import Path

import listen_along as la

OUT = Path(__file__).resolve().parent / "docs"
OUT.mkdir(exist_ok=True)

page = la.PAGE
page = page.replace("<head>", "<head><script>window.LA_SHELL=1</script>", 1)
page = page.replace('href="/manifest.webmanifest?k=__KEY__"', 'href="manifest.webmanifest"')
page = page.replace('href="/icon-192.png"', 'href="icon-192.png"')
assert "__KEY__" not in page
(OUT / "index.html").write_text(page, encoding="utf-8")

for name, data in (("icon-192.png", la.ICON_192), ("icon-512.png", la.ICON_512),
                   ("icon-mask-512.png", la.ICON_MASK_512)):
    (OUT / name).write_bytes(base64.b64decode(data))

manifest = json.loads(la.manifest_json("x"))
manifest.update(start_url="./", scope="./", id="./")
for icon in manifest["icons"]:
    icon["src"] = icon["src"].lstrip("/")
(OUT / "manifest.webmanifest").write_text(json.dumps(manifest, indent=2))

(OUT / "sw.js").write_text("""const CACHE = 'la-shell-""" + la.VERSION + """';
const FILES = ['./', 'index.html', 'manifest.webmanifest', 'icon-192.png', 'icon-512.png', 'icon-mask-512.png'];
self.addEventListener('install', e => e.waitUntil(caches.open(CACHE).then(c => c.addAll(FILES)).then(() => self.skipWaiting())));
self.addEventListener('activate', e => e.waitUntil(caches.keys().then(ks =>
  Promise.all(ks.filter(k => k !== CACHE).map(k => caches.delete(k)))).then(() => self.clients.claim())));
// The page itself: network first, cached copy if offline. Live data from Listen Along is never cached.
self.addEventListener('fetch', e => {
  const u = new URL(e.request.url);
  if (u.origin !== location.origin) return;
  e.respondWith(fetch(e.request).then(r => { const c = r.clone(); caches.open(CACHE).then(x => x.put(e.request, c)); return r; })
    .catch(() => caches.match(e.request).then(r => r || caches.match('index.html'))));
});
""")
(OUT / ".nojekyll").write_text("")
print("Built", OUT, "for version", la.VERSION)
