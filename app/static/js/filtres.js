// Filtres du catalogue : panneau sur mobile, tri appliqué dès qu'il change.
// Sans JavaScript, le formulaire reste visible et fonctionne normalement (paramètres GET).
(() => {
  const bouton = document.querySelector(".bouton-filtres");
  const panneau = document.getElementById("filtres");
  const voile = document.querySelector(".voile-filtres");
  const fermer = document.querySelector(".fermer-filtres");
  const tri = document.querySelector("[data-envoi-auto]");
  const grille = document.querySelector(".grille");
  const chargement = () => grille?.setAttribute("aria-busy", "true");
  document.querySelector(".filtres-form")?.addEventListener("submit", chargement);
  document.querySelectorAll(".filtre-etiquette, .effacer-filtres").forEach(lien => lien.addEventListener("click", chargement));
  // Retour arrière : la grille ne doit pas rester en squelette.
  window.addEventListener("pageshow", () => grille?.removeAttribute("aria-busy"));
  if (tri) tri.addEventListener("change", () => tri.form.requestSubmit());
  if (!bouton || !panneau) return;
  panneau.classList.add("repliable");   // sans JavaScript, le panneau reste affiché dans la page

  const ouvrir = () => {
    panneau.classList.add("ouvert");
    if (voile) voile.hidden = false;
    document.body.classList.add("filtres-ouverts");
    bouton.setAttribute("aria-expanded", "true");
    (panneau.querySelector("input:not([type=hidden]), select") || fermer)?.focus();
  };
  const refermer = () => {
    panneau.classList.remove("ouvert");
    if (voile) voile.hidden = true;
    document.body.classList.remove("filtres-ouverts");
    bouton.setAttribute("aria-expanded", "false");
    bouton.focus();
  };
  bouton.addEventListener("click", () => (panneau.classList.contains("ouvert") ? refermer() : ouvrir()));
  fermer?.addEventListener("click", refermer);
  voile?.addEventListener("click", refermer);
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && panneau.classList.contains("ouvert")) refermer();
  });
})();
