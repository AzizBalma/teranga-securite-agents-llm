// Extrait de templates/paiement.html : les scripts en ligne sont interdits par la CSP.
// Deux étapes sur la même page : Livraison (2) puis Paiement (3). Chaque erreur s'affiche sous son champ.
(() => {
  const formulaire = document.querySelector(".formulaire-paiement");
  const adresse = document.getElementById("adresse");
  const telephone = document.getElementById("telephone");
  const champs = document.getElementById("champs-livraison");
  const resume = document.getElementById("resume-livraison");
  const continuer = document.getElementById("continuer-paiement");
  const modifier = document.getElementById("modifier-livraison");
  const etapePaiement = document.getElementById("etape-paiement");
  const confirmer = formulaire.querySelector("button[type=submit]");
  const regles = [
    [adresse, () => adresse.value.trim().length >= 8 ? "" : T("err_address")],
    [telephone, () => /^[0-9]{9}$/.test(telephone.value.replace(/\s/g, "")) ? "" : T("err_phone")],
  ];
  const verifier = ([champ, regle], afficher = true) => {
    const message = regle();
    if (afficher) {
      document.querySelector(`[data-erreur="${champ.id}"]`).textContent = message;
      champ.setAttribute("aria-invalid", message ? "true" : "false");
    }
    return !message;
  };
  const livraisonValide = (afficher = true) => regles.filter(entree => !verifier(entree, afficher)).length === 0;

  // Barre d'étapes : l'étape courante est indiquée visuellement et aux lecteurs d'écran.
  function etapeCourante(numero) {
    document.querySelectorAll("[data-etapes] .etape").forEach(etape => {
      const n = Number(etape.dataset.etape);
      etape.classList.toggle("fait", n < numero);
      etape.classList.toggle("actif", n === numero);
      if (n === numero) etape.setAttribute("aria-current", "step");
      else etape.removeAttribute("aria-current");
      etape.querySelector(".etape-etat").textContent = n < numero ? T("step_done") : n === numero ? T("step_current") : "";
    });
  }

  function allerAuPaiement(deplacerFocus = true) {
    document.getElementById("resume-adresse").textContent = adresse.value.trim();
    document.getElementById("resume-telephone").textContent = telephone.value.trim();
    champs.hidden = true;
    resume.hidden = false;
    modifier.hidden = false;
    etapePaiement.hidden = false;
    etapeCourante(3);
    if (deplacerFocus) document.getElementById("titre-paiement").focus();
  }
  function revenirALaLivraison() {
    champs.hidden = false;
    resume.hidden = true;
    modifier.hidden = true;
    etapePaiement.hidden = true;
    continuer.hidden = false;
    etapeCourante(2);
    adresse.focus();
  }

  // Bouton de souris enfoncé au moment où le champ perd le focus : le message d'erreur qui apparaîtrait
  // déplacerait le bouton visé, et le clic serait perdu. La vérification attend donc le relâchement.
  let appui = false;
  document.addEventListener("pointerdown", () => { appui = true; }, true);
  document.addEventListener("pointerup", () => setTimeout(() => { appui = false; }), true);
  regles.forEach(entree => {
    entree[0].addEventListener("blur", () => {
      if (!entree[0].value) return;
      if (appui) document.addEventListener("pointerup", () => setTimeout(() => verifier(entree)), { once: true });
      else verifier(entree);
    });
    entree[0].addEventListener("input", () => { if (entree[0].getAttribute("aria-invalid") === "true") verifier(entree); });
  });
  continuer.addEventListener("click", () => {
    if (livraisonValide()) { allerAuPaiement(); return; }
    regles.find(entree => !verifier(entree, false))[0].focus();
  });
  modifier.addEventListener("click", revenirALaLivraison);
  formulaire.addEventListener("submit", event => {
    if (!livraisonValide()) {
      event.preventDefault();
      if (champs.hidden) revenirALaLivraison();
      regles.find(entree => !verifier(entree, false))[0].focus();
      return;
    }
    confirmer.classList.add("en-cours");
    confirmer.setAttribute("aria-busy", "true");
  });
  // Retour arrière depuis la page suivante : le bouton redevient utilisable.
  window.addEventListener("pageshow", () => { confirmer.classList.remove("en-cours"); confirmer.removeAttribute("aria-busy"); });

  // Adresse et téléphone déjà valides (client connu) : on passe directement au paiement, la livraison reste modifiable.
  if (livraisonValide(false)) allerAuPaiement(false);
  else { etapePaiement.hidden = true; continuer.hidden = false; }
})();
