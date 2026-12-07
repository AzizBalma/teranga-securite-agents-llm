// Extrait de templates/produit.html : les scripts en ligne sont interdits par la CSP.
// Galerie : miniatures, glissement du doigt entre les vues, et agrandissement de la photo dans une fenêtre
// (<dialog> : focus piégé et fermeture par Échap fournis par le navigateur).
(() => {
  const cadre = document.getElementById("visuel-principal");
  const photo = document.getElementById("photo-principale");
  if (cadre && photo) {
    const vues = JSON.parse(cadre.dataset.photos || "[]");
    const miniatures = [...document.querySelectorAll(".miniature")];
    const zoom = document.getElementById("zoom-photo");
    const imageZoom = document.getElementById("zoom-image");
    let courante = 0;

    const afficher = index => {
      courante = (index + vues.length) % vues.length;
      const vue = vues[courante];
      photo.removeAttribute("srcset");   // le srcset décrit la première vue uniquement
      photo.src = vue.url;
      photo.alt = vue.alt;
      imageZoom.src = vue.url;
      imageZoom.alt = vue.alt;
      miniatures.forEach((item, i) => {
        item.classList.toggle("active", i === courante);
        item.toggleAttribute("aria-current", i === courante);
      });
    };
    miniatures.forEach(bouton => bouton.addEventListener("click", () => afficher(Number(bouton.dataset.index))));

    // Glissement horizontal (mobile) : vue suivante ou précédente, sans gêner le défilement vertical.
    const glisser = (element, apres = () => {}) => {
      let depart = null;
      element.addEventListener("touchstart", e => { depart = e.touches[0]; }, { passive: true });
      element.addEventListener("touchend", e => {
        if (!depart || vues.length < 2) return;
        const dx = e.changedTouches[0].clientX - depart.clientX, dy = e.changedTouches[0].clientY - depart.clientY;
        depart = null;
        if (Math.abs(dx) > 40 && Math.abs(dx) > Math.abs(dy) * 1.5) { afficher(courante + (dx < 0 ? 1 : -1)); apres(); }
      });
    };
    let glissement = false;
    glisser(cadre, () => { glissement = true; setTimeout(() => { glissement = false; }, 300); });

    document.getElementById("zoom-ouvrir").addEventListener("click", () => {
      if (glissement || !zoom.showModal) return;
      imageZoom.src = vues[courante].url;
      imageZoom.alt = vues[courante].alt;
      zoom.showModal();
    });
    document.getElementById("zoom-fermer").addEventListener("click", () => zoom.close());
    zoom.addEventListener("click", e => { if (e.target === zoom) zoom.close(); });   // clic sur le fond
    zoom.querySelectorAll("[data-zoom]").forEach(bouton => bouton.addEventListener("click", () => afficher(courante + Number(bouton.dataset.zoom))));
    zoom.addEventListener("keydown", e => {
      if (vues.length > 1 && (e.key === "ArrowRight" || e.key === "ArrowLeft")) afficher(courante + (e.key === "ArrowRight" ? 1 : -1));
    });
    glisser(zoom);
  }

  const quantite = document.getElementById("qte");
  const quantiteFixe = document.getElementById("qte-fixe");
  if (!quantite || !quantiteFixe) return;   // produit épuisé : pas de sélecteur de quantité
  const max = Number(quantite.max);
  const mettreAJourQuantite = valeur => {
    quantite.value = Math.max(1, Math.min(max, Number(valeur) || 1));
    quantiteFixe.value = quantite.value;
  };
  document.querySelectorAll("[data-quantite]").forEach(bouton => bouton.addEventListener("click", () => {
    mettreAJourQuantite(Number(quantite.value) + Number(bouton.dataset.quantite));
  }));
  quantite.addEventListener("change", () => mettreAJourQuantite(quantite.value));

  const achat = document.querySelector(".achat");
  const achatFixe = document.getElementById("achat-fixe");
  if (achat && achatFixe && "IntersectionObserver" in window) {
    // Visible tant que le bouton principal n'est pas entièrement à l'écran : sur mobile, l'achat est possible dès le premier écran.
    new IntersectionObserver(([entree]) => {
      const visible = entree.intersectionRatio < 1;
      achatFixe.classList.toggle("visible", visible);
      achatFixe.inert = !visible;
    }, { threshold: [0, 1] }).observe(achat);
  }
})();
