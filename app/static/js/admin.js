// Back-office : la photo choisie part aussitôt, par le bouton « Envoyer » du même formulaire
// (qui vise /admin/produit/<id>/photo). Ce bouton ne sert donc que sans JavaScript.
document.querySelectorAll("[data-bouton-photo]").forEach(bouton => { bouton.hidden = true; });
document.querySelectorAll("[data-envoi-photo]").forEach(champ => {
  champ.addEventListener("change", () => {
    if (!champ.files.length) return;
    champ.closest(".admin-choisir-photo").classList.add("envoi-en-cours");
    champ.form.requestSubmit(champ.form.querySelector("[data-bouton-photo]"));
  });
});
// Actions irréversibles : confirmation avant l'envoi.
document.querySelectorAll("[data-confirmer]").forEach(bouton => {
  bouton.addEventListener("click", event => { if (!confirm(bouton.dataset.confirmer)) event.preventDefault(); });
});
