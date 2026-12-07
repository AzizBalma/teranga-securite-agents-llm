// Extrait de templates/base.html : les scripts en ligne sont interdits par la CSP.
document.querySelectorAll(".flash-fermer").forEach(bouton => bouton.addEventListener("click", () => {
  bouton.closest(".flash").remove();
  document.getElementById("contenu-principal")?.focus();
}));

// Mots de passe : bouton « Afficher / Masquer » pour vérifier sa saisie, notamment sur mobile.
document.querySelectorAll('input[type="password"]').forEach(champ => {
  const libelles = [T("show"), T("hide")];
  const cadre = document.createElement("span");
  cadre.className = "champ-mdp";
  champ.replaceWith(cadre);
  const bouton = document.createElement("button");
  bouton.type = "button";
  bouton.className = "afficher-mdp";
  bouton.textContent = libelles[0];
  bouton.setAttribute("aria-pressed", "false");
  bouton.setAttribute("aria-label", T("show_password"));
  bouton.addEventListener("click", () => {
    const visible = champ.type === "password";
    champ.type = visible ? "text" : "password";
    bouton.textContent = libelles[visible ? 1 : 0];
    bouton.setAttribute("aria-pressed", String(visible));
    champ.focus();
  });
  cadre.append(champ, bouton);
});

// Photos de produits pas encore chargées : squelette sur leur cadre jusqu'à l'affichage.
document.querySelectorAll(".carte .visuel img, .carte-categorie-visuel img, .visuel-principal img, .hero-visuel img").forEach(image => {
  if (image.complete) return;
  const cadre = image.closest(".visuel, .carte-categorie-visuel, .visuel-principal") || image;
  cadre.classList.add("img-attente");
  const fin = () => cadre.classList.remove("img-attente");
  image.addEventListener("load", fin, { once: true });
  image.addEventListener("error", fin, { once: true });
});

// Menu latéral mobile : fenêtre modale (focus piégé, reste de la page inerte), fermée par Échap, le voile ou le bouton.
(() => {
  const annonce = document.getElementById("annonce-livraison");
  const menu = document.getElementById("menu-mobile");
  if (!annonce || !menu) return;   // pages sans en-tête (back-office)
  const fermerAnnonce = document.getElementById("fermer-annonce");
  const voile = document.getElementById("voile-menu");
  const ouvrir = document.getElementById("ouvrir-menu");
  const fermer = document.getElementById("fermer-menu");
  const focusables = () => [...menu.querySelectorAll("a[href], button:not([disabled])")];
  // Tout ce qui n'est ni le menu ni son voile devient inerte pendant l'ouverture.
  const arrierePlan = () => [...document.body.children].filter(el => el !== menu && el !== voile && el.tagName !== "SCRIPT");

  try {
    if (sessionStorage.getItem("annonce-livraison-fermee") === "1") annonce.hidden = true;
  } catch { /* stockage indisponible : l'annonce reste affichée */ }
  fermerAnnonce.addEventListener("click", () => {
    annonce.hidden = true;
    try { sessionStorage.setItem("annonce-livraison-fermee", "1"); } catch { /* sans effet */ }
  });

  function fermerMenu({ rendreFocus = true } = {}) {
    if (menu.hidden) return;
    menu.hidden = true;
    voile.hidden = true;
    ouvrir.setAttribute("aria-expanded", "false");
    document.body.classList.remove("menu-ouvert");
    arrierePlan().forEach(el => el.removeAttribute("inert"));
    if (rendreFocus) ouvrir.focus();
  }
  function ouvrirMenu() {
    menu.hidden = false;
    voile.hidden = false;
    ouvrir.setAttribute("aria-expanded", "true");
    document.body.classList.add("menu-ouvert");
    arrierePlan().forEach(el => el.setAttribute("inert", ""));
    fermer.focus();
  }

  ouvrir.addEventListener("click", ouvrirMenu);
  fermer.addEventListener("click", () => fermerMenu());
  voile.addEventListener("click", () => fermerMenu());
  menu.addEventListener("keydown", e => {
    if (e.key === "Escape") { e.preventDefault(); fermerMenu(); return; }
    if (e.key !== "Tab") return;
    const elements = focusables();
    const premier = elements[0], dernier = elements[elements.length - 1];
    if (e.shiftKey && document.activeElement === premier) { e.preventDefault(); dernier.focus(); }
    else if (!e.shiftKey && document.activeElement === dernier) { e.preventDefault(); premier.focus(); }
  });
  // Passage en largeur ordinateur (rotation, fenêtre agrandie) : le menu latéral n'a plus lieu d'être.
  matchMedia("(min-width: 901px)").addEventListener("change", e => { if (e.matches) fermerMenu({ rendreFocus: false }); });
})();

// Produits phares des catégories : au survol, ou au clavier avec le bouton chevron. Échap ou la sortie du focus referment.
(() => {
  const boutons = [...document.querySelectorAll(".nav-deplier")];
  const fermer = (bouton, rendreFocus = false) => {
    bouton.setAttribute("aria-expanded", "false");
    bouton.parentElement.classList.remove("ouvert");
    if (rendreFocus) bouton.focus();
  };
  boutons.forEach(bouton => {
    const categorie = bouton.parentElement;
    bouton.addEventListener("click", () => {
      const ouvrir = bouton.getAttribute("aria-expanded") !== "true";
      boutons.forEach(autre => fermer(autre));
      if (!ouvrir) return;
      bouton.setAttribute("aria-expanded", "true");
      categorie.classList.add("ouvert");
      categorie.querySelector(".menu-produit, .menu-tous")?.focus();
    });
    categorie.addEventListener("keydown", e => { if (e.key === "Escape" && categorie.classList.contains("ouvert")) fermer(bouton, true); });
    categorie.addEventListener("focusout", e => { if (!categorie.contains(e.relatedTarget)) fermer(bouton); });
  });
  document.addEventListener("click", e => {
    boutons.forEach(bouton => { if (!bouton.parentElement.contains(e.target)) fermer(bouton); });
  });
})();

// Site installable et pages déjà vues consultables sans réseau (coupures fréquentes, données mobiles).
if ("serviceWorker" in navigator && !document.body.classList.contains("page-admin")) {
  addEventListener("load", () => navigator.serviceWorker.register("/sw.js").catch(() => { /* le site marche sans */ }));
}

// Bouton de l'assistant : libellé complet en haut de page, icône seule dès que l'on fait défiler.
(() => {
  const bouton = document.getElementById("assistant-ouvrir");
  if (!bouton) return;
  const majour = () => bouton.classList.toggle("compact", window.scrollY > 240);
  window.addEventListener("scroll", majour, { passive: true });
  majour();
})();

// En-tête : il s'efface quand on descend dans la page et revient dès que l'on remonte (plus de place pour les produits).
// Il reste affiché en haut de page et tant qu'un de ses éléments a le focus (clavier, recherche, panneau des notifications).
(() => {
  const entete = document.querySelector(".entete");
  if (!entete) return;
  let dernier = window.scrollY;
  const majour = () => {
    const y = window.scrollY;
    entete.classList.toggle("detache", y > 8);
    if (Math.abs(y - dernier) < 6) return;
    const garder = y < 200 || y < dernier || entete.contains(document.activeElement);
    entete.classList.toggle("masque", !garder);
    dernier = y;
  };
  window.addEventListener("scroll", majour, { passive: true });
  entete.addEventListener("focusin", () => entete.classList.remove("masque"));
  majour();
})();

// Barre de navigation mobile : « Catégories » ouvre le menu latéral, « Rechercher » remonte au champ de recherche.
(() => {
  document.querySelector("[data-nav-categories]")?.addEventListener("click", () => document.getElementById("ouvrir-menu")?.click());
  document.querySelector("[data-nav-recherche]")?.addEventListener("click", () => {
    const champ = document.getElementById("q");
    if (!champ) return;
    window.scrollTo({ top: 0, behavior: "smooth" });
    champ.focus({ preventScroll: true });
  });
})();

// Apparitions au défilement : seuls les éléments encore sous la ligne de flottaison sont préparés (rien ne clignote au chargement).
// Sans JavaScript, ou si l'utilisateur préfère réduire les animations, tout reste affiché normalement.
(() => {
  if (!("IntersectionObserver" in window) || matchMedia("(prefers-reduced-motion: reduce)").matches) return;
  const cibles = document.querySelectorAll(
    "main .section-tete, main .grille > *, .grille-categories > li, .etapes-accueil > li, .synthese, .offre, .apropos-chiffres, " +
    ".carte-info, .engagements > li, .bloc-politique, .aide-assistant, .bande-assistant");
  const observateur = new IntersectionObserver(entrees => {
    entrees.forEach(entree => {
      if (!entree.isIntersecting) return;
      const element = entree.target;
      element.classList.add("revele");
      observateur.unobserve(element);
      // Apparition terminée : l'élément retrouve ses propres transitions (survol immédiat, sans le délai d'apparition).
      element.addEventListener("transitionend", function liberer(e) {
        if (e.target !== element || e.propertyName !== "transform") return;
        element.removeEventListener("transitionend", liberer);
        element.classList.remove("a-reveler", "revele");
        element.style.removeProperty("--rang");
      });
    });
  }, { rootMargin: "0px 0px -8% 0px" });
  cibles.forEach(element => {
    if (element.getBoundingClientRect().top < window.innerHeight) return;
    const rang = [...element.parentElement.children].indexOf(element) % 5;
    element.style.setProperty("--rang", rang);
    element.classList.add("a-reveler");
    observateur.observe(element);
  });
})();
