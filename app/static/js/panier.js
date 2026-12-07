// Ajout au panier sans rechargement : notification discrète (produit ajouté, contenu du panier, « Voir le panier »).
// Le mini-panier s'ouvre depuis cette notification ou l'icône du panier, pour modifier les quantités sur place.
// Sur la page Panier, les quantités et le code promo se mettent aussi à jour sans recharger la page.
// Sans JavaScript, les formulaires restent des envois classiques vers /panier/ajouter, /panier/modifier et /panier/code.
// Les montants affichés viennent toujours de la réponse du serveur, recalculée en base.
(() => {
  const panneau = document.getElementById("mini-panier");
  if (!panneau) return;
  const voile = document.getElementById("voile-panier");
  const lignes = document.getElementById("mini-panier-lignes");
  const total = document.getElementById("mini-panier-total");
  const nombre = document.getElementById("mini-panier-nombre");
  const pied = document.getElementById("mini-panier-pied");
  const fermer = document.getElementById("fermer-mini-panier");
  const notification = document.getElementById("notification-panier");
  const csrf = () => document.querySelector('meta[name="csrf-token"]')?.content || "";
  const focusables = () => [...panneau.querySelectorAll("a, button:not([disabled])")];
  const icone = nom => document.querySelector(`#mini-panier-modeles [data-icone="${nom}"] svg`)?.cloneNode(true) || "";
  let dernierFocus = null;
  let minuterie;

  const annonce = document.getElementById("annonce-panier");
  const alerte = document.getElementById("alerte-panier");
  const voirPanier = document.getElementById("notification-voir-panier");
  const annoncer = texte => { annonce.textContent = ""; setTimeout(() => { annonce.textContent = texte; }, 50); };

  // La notification disparaît seule (5 s, 8 s pour une erreur), sauf tant que la souris ou le focus clavier est dessus.
  function masquerPlusTard(delai) {
    clearTimeout(minuterie);
    minuterie = setTimeout(() => {
      if (notification.matches(":hover, :focus-within")) { masquerPlusTard(2000); return; }
      notification.hidden = true;
    }, delai);
  }
  function notifier(titre, detail, erreur = false) {
    notification.classList.toggle("erreur", erreur);
    notification.querySelector(".notification-titre").textContent = titre;
    notification.querySelector(".notification-detail").textContent = detail;
    voirPanier.hidden = erreur;
    notification.hidden = false;
    // Les lecteurs d'écran entendent le message sans que le focus quitte le bouton cliqué.
    const zone = erreur ? alerte : annonce;
    zone.textContent = "";
    setTimeout(() => { zone.textContent = `${titre} ${detail}`; }, 50);
    masquerPlusTard(erreur ? 8000 : 5000);
  }
  const afficherErreur = message => notifier(T("action_impossible"), message, true);

  function fermerPanneau() {
    panneau.hidden = true;
    voile.hidden = true;
    document.body.classList.remove("mini-panier-ouvert");
    dernierFocus?.focus();
  }

  function bouton(cle, classe, libelle, contenu, action) {
    const element = document.createElement("button");
    element.type = "button";
    element.dataset.cle = cle;
    element.className = classe;
    element.setAttribute("aria-label", libelle);
    element.append(...contenu);
    element.addEventListener("click", action);
    return element;
  }

  function ligne(article) {
    const maximum = Math.min(article.stock, 20);
    const modifier = (quantite, cle) => () => changerQuantite(article.produit_id, quantite, cle);
    const element = document.createElement("div");
    element.className = "mini-panier-ligne";
    const image = document.createElement("img");
    image.src = article.image;
    image.alt = "";
    image.width = image.height = 64;
    const texte = document.createElement("div");
    const nom = document.createElement("a");
    nom.href = `/produit/${article.slug}`;
    nom.textContent = article.nom;
    const prix = document.createElement("span");
    prix.className = "prix";
    prix.textContent = fcfa(article.total_ligne);
    const actions = document.createElement("div");
    actions.className = "mini-panier-actions";
    const quantite = document.createElement("div");
    quantite.className = "quantite compacte";
    const valeur = document.createElement("output");
    valeur.setAttribute("aria-label", T("quantity"));
    valeur.textContent = article.quantite;
    const plus = bouton(`${article.produit_id}-plus`, "quantite-bouton", T("increase_qty_of", { name: article.nom }), [icone("plus")],
                        modifier(article.quantite + 1, `${article.produit_id}-plus`));
    plus.disabled = article.quantite >= maximum;
    quantite.append(
      bouton(`${article.produit_id}-moins`, "quantite-bouton",
             T(article.quantite === 1 ? "remove_from_cart" : "decrease_qty_of", { name: article.nom }),
             [icone("moins")], modifier(article.quantite - 1, `${article.produit_id}-moins`)),
      valeur, plus);
    const retirer = bouton(`${article.produit_id}-retirer`, "btn-lien discret", T("remove_from_cart", { name: article.nom }),
                          [icone("corbeille"), T("remove")], modifier(0));
    actions.append(quantite, retirer);
    texte.append(nom, prix, actions);
    element.append(image, texte);
    return element;
  }

  // Jauge « Plus que X pour la livraison offerte », dans le mini-panier et sur la page Panier.
  function jauge(element, data) {
    if (!element) return;
    element.hidden = !data.articles.length;
    const reste = data.reste_livraison_offerte || 0;
    const part = Math.round(Math.min(1, Math.max(0, 1 - reste / (data.seuil_livraison_offerte || 1))) * 100);
    element.classList.toggle("atteinte", !reste);
    element.querySelector("p").textContent = reste ? T("free_delivery_remaining", { montant: fcfa(reste) }) : T("free_delivery_reached");
    element.querySelector(".jauge i").style.setProperty("--part", `${part}%`);
    element.querySelector(".jauge").setAttribute("aria-valuenow", part);
  }

  function remplir(data) {
    lignes.replaceChildren(...data.articles.map(ligne));
    if (!data.articles.length) {
      const vide = document.createElement("p");
      vide.className = "mini-panier-vide";
      vide.textContent = T("cart_empty");
      lignes.append(vide);
    }
    pied.hidden = !data.articles.length;
    nombre.textContent = articles(data.nombre);
    total.textContent = fcfa(data.total);
    document.getElementById("mini-panier-livraison").textContent = data.livraison
      ? T("delivery_included", { montant: fcfa(data.livraison) })
      : T("free_delivery");
    jauge(document.getElementById("mini-panier-jauge"), data);
    document.querySelectorAll("[data-compteur-panier]").forEach(element => { element.textContent = data.nombre; });
    pagePanier(data);
  }

  function ouvrirPanneau(focus) {
    dernierFocus = focus || document.activeElement;
    panneau.hidden = false;
    voile.hidden = false;
    document.body.classList.add("mini-panier-ouvert");
    fermer.focus();
  }

  async function envoyer(url, donnees) {
    const reponse = await fetch(url, {
      method: "POST",
      headers: { "Accept": "application/json", "X-CSRF-Token": csrf() },
      body: donnees,
    });
    const type = reponse.headers.get("content-type") || "";
    const data = type.includes("application/json")
      ? await reponse.json()
      : { ok: false, erreur: T("server_error", { status: reponse.status }) };
    if (!reponse.ok || !data.ok) {
      const erreur = new Error(data.erreur || data.message || T("action_unavailable"));
      erreur.data = data;
      throw erreur;
    }
    return data;
  }
  const messageErreur = (erreur, cle) => erreur instanceof TypeError ? T("network_error") : T(cle, { erreur: erreur.message });

  async function ajouter(form) {
    const envoi = form.querySelector("button[type=submit]");
    envoi?.classList.add("en-cours");
    envoi?.setAttribute("aria-busy", "true");
    try {
      const donnees = new FormData(form);
      const data = await envoyer("/api/panier/ajouter", donnees);
      // Ajout depuis la page Panier (suggestions « À découvrir ») : la page est rechargée pour afficher la nouvelle ligne et le total.
      if (location.pathname === "/panier") { location.reload(); return; }
      remplir(data);
      const article = data.articles.find(a => String(a.produit_id) === String(donnees.get("produit_id")));
      const ajoutes = Number(donnees.get("quantite") || 1);
      notifier(`${ajoutes > 1 ? `${ajoutes} × ` : ""}${T("added", { name: article?.nom || T("product") })}`,
               T("cart_summary", { n: data.nombre, items: T(data.nombre > 1 ? "item_many" : "item_one"), total: fcfa(data.total) }));
      // Retour visuel sur le bouton cliqué et sur le compteur de l'en-tête.
      envoi?.classList.add("ajoute");
      setTimeout(() => envoi?.classList.remove("ajoute"), 1600);
      document.querySelectorAll("[data-compteur-panier]").forEach(el => {
        el.classList.remove("rebond"); void el.offsetWidth; el.classList.add("rebond");
      });
    } catch (erreur) {
      afficherErreur(messageErreur(erreur, "cart_not_modified"));
    } finally {
      envoi?.classList.remove("en-cours");
      envoi?.removeAttribute("aria-busy");
    }
  }

  async function changerQuantite(produitId, quantite, cle, zone = lignes) {
    const donnees = new FormData();
    donnees.append("produit_id", produitId);
    donnees.append("quantite", quantite);
    zone.setAttribute("aria-busy", "true");
    try {
      remplir(await envoyer("/api/panier/modifier", donnees));
      annoncer(quantite > 0 ? T("qty_updated", { n: quantite }) : T("item_removed"));
      // Le focus reste sur le même bouton si la ligne existe encore (appuis successifs sur « + »).
      const suivant = cle && zone.querySelector(`[data-cle="${cle}"]:not([disabled])`);
      if (suivant) suivant.focus();
      else if (zone === lignes) fermer.focus();
      else (document.querySelector("[data-lignes-panier] .quantite-bouton:not([disabled])") || document.querySelector("h1"))?.focus();
    } catch (erreur) {
      afficherErreur(messageErreur(erreur, "qty_not_modified"));
    } finally {
      zone.removeAttribute("aria-busy");
    }
  }

  // ---------- page Panier : mêmes données, mise à jour sur place ----------
  const page = document.querySelector("[data-page-panier]");
  const modeleLigne = page?.querySelector(".ligne-panier")?.cloneNode(true);

  function lignePage(article) {
    const element = modeleLigne.cloneNode(true);
    const maximum = Math.min(article.stock, 20);
    element.dataset.ligne = article.produit_id;
    element.querySelectorAll("a").forEach(a => { a.href = `/produit/${article.slug}`; });
    element.querySelector("img").src = article.image;
    element.querySelector("h3 a").textContent = article.nom;
    element.querySelector(".note").textContent = T("per_unit", { prix: fcfa(article.prix_unitaire) });
    element.querySelectorAll('input[name="produit_id"]').forEach(champ => { champ.value = article.produit_id; });
    const [moins, plus] = element.querySelectorAll(".quantite-bouton");
    moins.value = article.quantite - 1;
    moins.dataset.cle = `${article.produit_id}-moins`;
    moins.setAttribute("aria-label", T(article.quantite === 1 ? "remove_from_cart" : "decrease_qty_of", { name: article.nom }));
    plus.value = article.quantite + 1;
    plus.dataset.cle = `${article.produit_id}-plus`;
    plus.setAttribute("aria-label", T("increase_qty_of", { name: article.nom }));
    plus.disabled = article.quantite >= maximum;
    element.querySelector("output").textContent = article.quantite;
    element.querySelector(".btn-lien .sr-only").textContent = ` ${article.nom}`;
    element.querySelector(".prix").textContent = fcfa(article.total_ligne);
    return element;
  }

  function pagePanier(data) {
    if (!page) return;
    if (!data.articles.length) { location.reload(); return; }   // l'état « panier vide » vient du serveur
    page.querySelector("[data-lignes-panier]").replaceChildren(...data.articles.map(lignePage));
    const nombrePage = document.querySelector("[data-panier-nombre]");
    if (nombrePage) nombrePage.textContent = articles(data.nombre);
    const recap = page.querySelector("[data-recap]");
    recap.querySelector("[data-recap-sous-total]").textContent = fcfa(data.sous_total);
    const remise = recap.querySelector("[data-recap-remise]");
    remise.hidden = recap.querySelector("[data-recap-code-libelle]").hidden = !data.remise;
    remise.textContent = `−${fcfa(data.remise || 0)}`;
    recap.querySelector("[data-recap-code-libelle]").textContent = T("code_label", { code: data.code_promo || "" });
    const livraison = recap.querySelector("[data-recap-livraison]");
    livraison.textContent = data.livraison ? fcfa(data.livraison) : T("free");
    livraison.classList.toggle("offert", !data.livraison);
    recap.querySelector("[data-recap-total]").textContent = fcfa(data.total);
    page.querySelectorAll("[data-total-fixe]").forEach(total => { total.textContent = fcfa(data.total); });
    jauge(page.querySelector("[data-jauge-livraison]"), data);
  }

  // Mobile : barre « Total · Passer au paiement » visible tant que le bouton du récapitulatif n'est pas entièrement à l'écran.
  const paiementFixe = document.getElementById("paiement-fixe");
  const boutonPaiement = page && page.querySelector("[data-bouton-paiement]");
  if (paiementFixe && boutonPaiement && "IntersectionObserver" in window) {
    new IntersectionObserver(([entree]) => {
      const visible = entree.intersectionRatio < 1;
      paiementFixe.classList.toggle("visible", visible);
      paiementFixe.inert = !visible;
    }, { threshold: [0, 1] }).observe(boutonPaiement);
  }

  if (page && modeleLigne) {
    page.addEventListener("submit", event => {
      const form = event.target.closest("form[data-panier-modifier]");
      if (!form) return;
      event.preventDefault();
      const bouton = event.submitter;
      changerQuantite(form.querySelector('input[name="produit_id"]').value, Number(bouton?.value ?? 0),
                      bouton?.dataset.cle, page.querySelector("[data-lignes-panier]"));
    });
    const formCode = page.querySelector("form[data-code-promo]");
    const messageCode = document.getElementById("message-code");
    formCode?.addEventListener("submit", async event => {
      event.preventDefault();
      const bouton = formCode.querySelector("button");
      bouton.classList.add("en-cours");
      messageCode.classList.remove("erreur");
      try {
        const data = await envoyer("/api/panier/code", new FormData(formCode));
        remplir(data);
        messageCode.textContent = data.message;
        formCode.querySelector('input[name="code"]').value = data.code_promo || "";
        formCode.closest("details").querySelector("summary").textContent = T(data.code_promo ? "promo_applied" : "promo_question");
      } catch (erreur) {
        messageCode.classList.add("erreur");
        messageCode.textContent = erreur instanceof TypeError ? T("network_error") : erreur.message;
      } finally {
        bouton.classList.remove("en-cours");
      }
    });
  }

  document.addEventListener("submit", event => {
    const form = event.target.closest("form[data-panier-ajout]");
    if (!form) return;
    event.preventDefault();
    ajouter(form);
  });
  fermer.addEventListener("click", fermerPanneau);
  document.getElementById("notification-fermer").addEventListener("click", () => { notification.hidden = true; });
  // « Voir le panier » et l'icône du panier ouvrent le mini-panier (un clic molette ou Ctrl+clic ouvre toujours la page).
  function squelettes() {
    lignes.replaceChildren(...[0, 1].map(() => {
      const ligne = document.createElement("div");
      ligne.className = "mini-panier-ligne squelette-ligne";
      ligne.innerHTML = '<span class="squelette-image"></span><span class="squelette-texte"><span></span><span></span></span>';
      return ligne;
    }));
  }
  async function ouvrirDepuis(declencheur) {
    notification.hidden = true;
    squelettes();
    lignes.setAttribute("aria-busy", "true");
    ouvrirPanneau(declencheur);
    try {
      const reponse = await fetch("/api/panier", { headers: { "Accept": "application/json" } });
      if (!reponse.ok) throw new Error();
      remplir(await reponse.json());
    } catch {
      lignes.replaceChildren(Object.assign(document.createElement("p"), {
        className: "mini-panier-vide", textContent: T("cart_unavailable") }));
    } finally {
      lignes.removeAttribute("aria-busy");
    }
  }
  voirPanier.addEventListener("click", () => ouvrirDepuis(document.querySelector(".action-panier")));
  document.querySelector(".action-panier")?.addEventListener("click", event => {
    if (event.ctrlKey || event.metaKey || event.shiftKey || event.button !== 0 || location.pathname === "/panier") return;
    event.preventDefault();
    ouvrirDepuis(event.currentTarget);
  });
  voile.addEventListener("click", fermerPanneau);
  panneau.addEventListener("keydown", event => {
    if (event.key === "Escape") { event.preventDefault(); fermerPanneau(); return; }
    if (event.key !== "Tab") return;
    const elements = focusables();
    const premier = elements[0], dernier = elements[elements.length - 1];
    if (event.shiftKey && document.activeElement === premier) { event.preventDefault(); dernier.focus(); }
    else if (!event.shiftKey && document.activeElement === dernier) { event.preventDefault(); premier.focus(); }
  });
})();
