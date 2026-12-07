// Page de connexion : onglets « Se connecter / Créer un compte » (motif ARIA tabs, flèches du clavier).
// Sans ce script, les deux formulaires restent affichés l'un sous l'autre.
(() => {
  const liste = document.querySelector(".acces-onglets");
  if (!liste) return;
  const onglets = [...liste.querySelectorAll('[role="tab"]')];
  const panneau = onglet => document.getElementById(onglet.getAttribute("aria-controls"));

  function choisir(onglet, focus = false) {
    onglets.forEach(o => {
      const actif = o === onglet;
      o.setAttribute("aria-selected", String(actif));
      o.tabIndex = actif ? 0 : -1;
      panneau(o).hidden = !actif;
    });
    if (focus) onglet.focus();
    // L'adresse garde l'onglet : un rechargement ou un retour en arrière le rouvre.
    history.replaceState(null, "", onglet.id === "onglet-inscription" ? "#panneau-inscription" : location.pathname + location.search);
  }

  liste.hidden = false;
  document.querySelector(".acces").classList.add("acces-onglets-actifs");
  onglets.forEach((onglet, i) => {
    onglet.addEventListener("click", () => choisir(onglet));
    onglet.addEventListener("keydown", e => {
      const cible = { ArrowRight: i + 1, ArrowLeft: i - 1, Home: 0, End: onglets.length - 1 }[e.key];
      if (cible === undefined) return;
      e.preventDefault();
      choisir(onglets[(cible + onglets.length) % onglets.length], true);
    });
  });
  document.querySelectorAll("[data-onglet]").forEach(lien => lien.addEventListener("click", e => {
    e.preventDefault();
    const onglet = document.getElementById(lien.dataset.onglet);
    choisir(onglet, true);
    panneau(onglet).querySelector("input:not([type=hidden])")?.focus();
  }));
  const depuisAdresse = () => choisir(location.hash === "#panneau-inscription" ? onglets[1] : onglets[0]);
  // Lien vers #panneau-inscription depuis la page elle-même : pas de rechargement, seulement l'ancre qui change.
  window.addEventListener("hashchange", depuisAdresse);
  depuisAdresse();
})();
