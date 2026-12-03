/* Estado Letárgico · trabajador de servicio de la app.
   - La app y los datos: primero la red (para tener siempre lo último que publican
     los robots) y, si no hay conexión, la copia guardada.
   - Librería 3D: se guarda la primera vez que se usa.
   - Fotos de Wikipedia: se sirven de la copia y se renuevan en segundo plano. */
const VERSION = "el-app-2";
const NUCLEO = ["./app.html", "./datos.js", "./historico.js", "./elecciones.js", "./titulares.js", "./senalamientos.js",
  "./manifest.webmanifest", "./icono-180.png", "./icono-192.png", "./icono-512.png"];

self.addEventListener("install", e => {
  e.waitUntil(caches.open(VERSION).then(c => c.addAll(NUCLEO)).then(() => self.skipWaiting()));
});
self.addEventListener("activate", e => {
  e.waitUntil(caches.keys().then(ks => Promise.all(ks.filter(k => k !== VERSION).map(k => caches.delete(k))))
    .then(() => self.clients.claim()));
});
async function redPrimero(req) {
  const cache = await caches.open(VERSION);
  try {
    const r = await fetch(req, { cache: "no-store" });
    if (r && r.ok) cache.put(req, r.clone());
    return r;
  } catch (err) {
    const g = await cache.match(req, { ignoreSearch: true });
    if (g) return g;
    if (req.mode === "navigate") return cache.match("./app.html");
    throw err;
  }
}
async function copiaPrimero(req) {
  const cache = await caches.open(VERSION);
  const g = await cache.match(req);
  if (g) return g;
  const r = await fetch(req);
  if (r && (r.ok || r.type === "opaque")) cache.put(req, r.clone());
  return r;
}
async function copiaYRenueva(req) {
  const cache = await caches.open(VERSION);
  const g = await cache.match(req);
  const red = fetch(req).then(r => { if (r && (r.ok || r.type === "opaque")) cache.put(req, r.clone()); return r; }).catch(() => g);
  return g || red;
}
self.addEventListener("fetch", e => {
  const req = e.request;
  if (req.method !== "GET") return;
  const u = new URL(req.url);
  if (u.origin === location.origin) { e.respondWith(redPrimero(req)); return; }
  if (u.hostname === "cdn.jsdelivr.net") { e.respondWith(copiaPrimero(req)); return; }
  if (u.hostname.endsWith("wikipedia.org") || u.hostname === "upload.wikimedia.org") { e.respondWith(copiaYRenueva(req)); return; }
});
