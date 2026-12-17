// Deixa o painel abrir sem internet, com a última versão vista.
// Sempre tenta a rede primeiro, então não há risco de ficar preso numa versão antiga.
const CACHE = 'radar-v1';
const ESSENCIAIS = ['./', 'lib/estilo.css', 'lib/chart.js', 'lib/lucide.js', 'dados/noticias.json', 'manifest.webmanifest', 'icones/icone-192.png'];
const ESPERA_MS = 6000;

self.addEventListener('install', e => {
  e.waitUntil(caches.open(CACHE).then(c => c.addAll(ESSENCIAIS)).then(() => self.skipWaiting()));
});

self.addEventListener('activate', e => {
  e.waitUntil(caches.keys()
    .then(nomes => Promise.all(nomes.filter(n => n.startsWith('radar-') && n !== CACHE).map(n => caches.delete(n))))
    .then(() => self.clients.claim()));
});

async function redePrimeiro(pedido) {
  const cache = await caches.open(CACHE);
  const daRede = fetch(pedido).then(r => {
    if (r.ok) cache.put(pedido, r.clone());
    return r;
  });
  daRede.catch(() => {}); // se a espera vencer antes, o erro não fica solto
  const demora = new Promise((_, falhar) => setTimeout(() => falhar(new Error('rede lenta')), ESPERA_MS));
  try {
    return await Promise.race([daRede, demora]);
  } catch (erro) {
    return (await cache.match(pedido, { ignoreSearch: true })) || daRede;
  }
}

self.addEventListener('fetch', e => {
  const url = new URL(e.request.url);
  if (e.request.method === 'GET' && url.origin === location.origin) e.respondWith(redePrimeiro(e.request));
});
