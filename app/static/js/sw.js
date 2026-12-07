// Service worker de Teranga Market (servi à la racine par /sw.js).
// - Fichiers statiques et photos : servis depuis le cache, ce qui accélère chaque page sur mobile.
// - Pages : toujours demandées au serveur (elles contiennent le panier et le compte, jamais mises en cache) ;
//   sans réseau, une page « Vous êtes hors ligne » s'affiche à la place de l'erreur du navigateur.
// - API, back-office et envois de formulaires : jamais interceptés.
const CACHE = "teranga-v2";   // v2 : photos versionnées (?v=…), les anciennes copies sans version sont purgées
const HORS_LIGNE = "/hors-ligne";

self.addEventListener("install", event => {
  event.waitUntil(caches.open(CACHE).then(cache => cache.add(HORS_LIGNE)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", event => {
  event.waitUntil(caches.keys()
    .then(cles => Promise.all(cles.filter(cle => cle !== CACHE).map(cle => caches.delete(cle))))
    .then(() => self.clients.claim()));
});

self.addEventListener("fetch", event => {
  const requete = event.request;
  const url = new URL(requete.url);
  if (requete.method !== "GET" || url.origin !== location.origin) return;
  if (url.pathname.startsWith("/api/") || url.pathname.startsWith("/admin")) return;

  if (requete.mode === "navigate") {
    event.respondWith(fetch(requete).catch(() => caches.match(HORS_LIGNE)));
    return;
  }
  if (url.pathname.startsWith("/static/") || url.pathname.startsWith("/medias/")) {
    event.respondWith(caches.open(CACHE).then(async cache => {
      const enCache = await cache.match(requete);
      const reseau = () => fetch(requete).then(reponse => {
        if (reponse.ok) cache.put(requete, reponse.clone());
        return reponse;
      });
      if (!enCache) return reseau();
      // Un fichier qui porte l'empreinte de son contenu (?v=…) ne change jamais : la copie en cache suffit.
      // Les autres (photos, polices) sont servis depuis le cache puis rafraîchis en arrière-plan.
      if (!url.searchParams.has("v")) event.waitUntil(reseau().catch(() => {}));
      return enCache;
    }));
  }
});
