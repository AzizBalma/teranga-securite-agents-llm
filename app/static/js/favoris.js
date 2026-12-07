// Favoris sans rechargement de la page. Sans JavaScript, ou si l'appel échoue, le formulaire est envoyé normalement.
(() => {
  const csrf = () => document.querySelector('meta[name="csrf-token"]')?.content || "";

  document.addEventListener("submit", async event => {
    const form = event.target.closest("form[data-favori]");
    if (!form || form.dataset.envoiClassique) return;
    event.preventDefault();
    const bouton = form.querySelector(".bouton-favori");
    bouton.setAttribute("aria-busy", "true");
    try {
      const reponse = await fetch("/api/favoris/basculer", {
        method: "POST",
        headers: { "Accept": "application/json", "X-CSRF-Token": csrf() },
        body: new FormData(form),
      });
      if (!reponse.ok) throw new Error(String(reponse.status));
      const { actif, nombre } = await reponse.json();
      if (typeof nombre === "number") {
        document.querySelectorAll("[data-compteur-favoris]").forEach(pastille => {
          pastille.textContent = nombre < 100 ? nombre : "99+";
          pastille.hidden = !nombre;
        });
        const lien = document.querySelector(".action-favoris");
        if (lien) lien.setAttribute("aria-label", nombre ? `${lien.dataset.libelle}, ${nombre}` : lien.dataset.libelle);
      }
      // Toutes les cartes du même produit sur la page (nouveautés, récemment consultés…) changent ensemble.
      const produit = form.querySelector('input[name="produit_id"]').value;
      document.querySelectorAll(`form[data-favori] input[name="produit_id"][value="${produit}"]`).forEach(champ => {
        const cible = champ.form.querySelector(".bouton-favori");
        cible.classList.toggle("actif", actif);
        cible.setAttribute("aria-pressed", String(actif));
        cible.setAttribute("aria-label", T(actif ? "fav_remove" : "fav_add", { name: cible.dataset.nom }));
      });
    } catch {
      form.dataset.envoiClassique = "1";
      form.requestSubmit();
    } finally {
      bouton.removeAttribute("aria-busy");
    }
  });
})();
