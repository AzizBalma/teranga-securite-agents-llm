// Suggestions pendant la saisie dans la recherche de l'en-tête (motif « combobox » de l'ARIA) :
// flèches haut et bas pour choisir, Entrée pour ouvrir, Échap pour fermer. Sans JavaScript, la recherche reste un formulaire.
(() => {
  const form = document.querySelector("form[data-recherche]");
  const champ = form?.querySelector('input[name="q"]');
  const liste = document.getElementById("suggestions-recherche");
  if (!form || !champ || !liste) return;
  const annonce = document.getElementById("annonce-panier");
  let options = [], active = -1, minuterie, controleur, derniere = "";

  const fermer = () => {
    liste.hidden = true;
    champ.setAttribute("aria-expanded", "false");
    champ.removeAttribute("aria-activedescendant");
    active = -1;
  };
  const activer = index => {
    if (!options.length) return;
    active = (index + options.length) % options.length;
    options.forEach((option, i) => option.setAttribute("aria-selected", String(i === active)));
    champ.setAttribute("aria-activedescendant", options[active].id);
    options[active].scrollIntoView({ block: "nearest" });
  };

  function option(id, url, contenu, classe = "") {
    const li = document.createElement("li");
    li.id = id;
    li.setAttribute("role", "option");
    li.setAttribute("aria-selected", "false");
    li.className = classe;
    li.dataset.url = url;
    li.append(...contenu);
    li.addEventListener("mousedown", e => e.preventDefault());   // garde le focus dans le champ
    li.addEventListener("click", () => { location.href = url; });
    return li;
  }

  function afficher(q, data) {
    const elements = [];
    data.categories.forEach((c, i) => {
      const nom = document.createElement("b");
      nom.textContent = c.nom;
      elements.push(option(`suggestion-cat-${i}`, c.url, [nom], "suggestion-categorie"));
    });
    data.produits.forEach((p, i) => {
      const image = Object.assign(document.createElement("img"), { src: p.image, alt: "", width: 40, height: 40, loading: "lazy" });
      const texte = document.createElement("span");
      const nom = document.createElement("b");
      nom.textContent = p.nom;
      const detail = document.createElement("small");
      detail.textContent = `${p.categorie} · ${fcfa(p.prix)}`;
      texte.append(nom, detail);
      elements.push(option(`suggestion-produit-${i}`, p.url, [image, texte]));
    });
    const tout = document.createElement("span");
    tout.textContent = T("see_all_results", { q });
    elements.push(option("suggestion-tout", `/recherche?q=${encodeURIComponent(q)}`, [tout], "suggestion-tout"));
    options = elements;
    liste.replaceChildren(...elements);
    liste.hidden = false;
    champ.setAttribute("aria-expanded", "true");
    active = -1;
    if (annonce) annonce.textContent = T("suggestions_count", { n: elements.length - 1 });
  }

  async function chercher() {
    const q = champ.value.trim();
    if (q.length < 2) { fermer(); derniere = ""; return; }
    if (q === derniere) { if (options.length) { liste.hidden = false; champ.setAttribute("aria-expanded", "true"); } return; }
    derniere = q;
    controleur?.abort();
    controleur = new AbortController();
    try {
      const reponse = await fetch(`/api/recherche/suggestions?q=${encodeURIComponent(q)}`,
                                  { headers: { "Accept": "application/json" }, signal: controleur.signal });
      if (!reponse.ok) return;
      afficher(q, await reponse.json());
    } catch { /* hors ligne ou requête remplacée : la recherche classique reste disponible */ }
  }

  champ.addEventListener("input", () => { clearTimeout(minuterie); minuterie = setTimeout(chercher, 180); });
  champ.addEventListener("focus", () => { if (champ.value.trim().length >= 2) chercher(); });
  champ.addEventListener("keydown", e => {
    if (e.key === "ArrowDown") { e.preventDefault(); if (liste.hidden) chercher(); else activer(active + 1); }
    else if (e.key === "ArrowUp") { e.preventDefault(); activer(active - 1); }
    else if (e.key === "Escape" && !liste.hidden) { e.preventDefault(); fermer(); }
    else if (e.key === "Enter" && active >= 0 && !liste.hidden) { e.preventDefault(); location.href = options[active].dataset.url; }
  });
  champ.addEventListener("blur", () => setTimeout(fermer, 120));
})();
