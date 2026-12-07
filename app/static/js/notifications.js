// Notifications du client connecté : cloche de l'en-tête, panneau des dernières notifications
// et fenêtres qui annoncent une nouveauté (étape de commande franchie, réponse du service client…).
// - Le serveur reste la source : /api/notifications, interrogé toutes les 30 s quand l'onglet est visible.
// - Une notification n'apparaît en fenêtre qu'une fois, même avec plusieurs onglets ouverts
//   (dernier numéro annoncé gardé dans localStorage ; sans stockage, seules les nouvelles de la visite s'affichent).
// - Sans JavaScript, la cloche reste un lien vers /compte/notifications.
(() => {
  const racine = document.querySelector("[data-notifications]");
  if (!racine) return;
  const bouton = document.getElementById("notif-bouton");
  const panneau = document.getElementById("notif-panneau");
  const liste = panneau.querySelector("[data-notif-liste]");
  const toutLire = panneau.querySelector("[data-notif-tout-lire]");
  const fenetres = document.querySelector("[data-notif-fenetres]");
  const modeleIcones = document.getElementById("notif-icones");
  const jetonCsrf = () => document.querySelector('meta[name="csrf-token"]')?.content || "";
  const CLE = "teranga-notif-annoncee";
  const INTERVALLE = 30000;
  const DUREE_FENETRE = 9000;
  const titreOrigine = document.title;
  let derniereAnnoncee = lireStockage();
  let enCours = null;

  function lireStockage() {
    try { const v = Number(localStorage.getItem(CLE)); return Number.isFinite(v) && v > 0 ? v : null; } catch { return null; }
  }
  function ecrireStockage(valeur) {
    try { localStorage.setItem(CLE, String(valeur)); } catch { /* navigation privée : rien à garder */ }
  }

  function icone(nom) {
    const source = modeleIcones?.content.querySelector(`[data-icone="${nom}"] svg`);
    return source ? source.cloneNode(true) : document.createElement("span");
  }

  function el(balise, classe, texte) {
    const noeud = document.createElement(balise);
    if (classe) noeud.className = classe;
    if (texte !== undefined) noeud.textContent = texte;
    return noeud;
  }

  // « il y a 5 minutes », « hier »… dans la langue de la page.
  function quand(iso) {
    const ecart = (new Date(iso).getTime() - Date.now()) / 1000;
    if (!Number.isFinite(ecart) || ecart > -60) return T("notif_now");
    const format = new Intl.RelativeTimeFormat(document.documentElement.lang || "fr", { numeric: "auto" });
    for (const [unite, secondes] of [["day", 86400], ["hour", 3600], ["minute", 60]]) {
      if (Math.abs(ecart) >= secondes) {
        if (unite === "day" && Math.abs(ecart) > 7 * 86400) return new Date(iso).toLocaleDateString(document.documentElement.lang || "fr");
        return format.format(Math.round(ecart / secondes), unite);
      }
    }
    return T("notif_now");
  }

  // Frise des 4 étapes de la commande, l'étape atteinte mise en avant, puis « Expédiée · Étape 3 sur 4 ».
  function frise(n) {
    const progression = T("notif_step", { n: n.etape, total: n.etapes.length });
    const bloc = el("span", "notif-frise");
    bloc.setAttribute("role", "img");
    bloc.setAttribute("aria-label", `${n.etapes[n.etape - 1]}, ${progression}`);
    n.etapes.forEach((_libelle, i) => {
      const rang = i + 1;
      bloc.append(el("i", "notif-frise-etape" + (rang < n.etape ? " fait" : rang === n.etape ? " actuelle" : "")));
    });
    const legende = el("small", "notif-frise-legende");
    legende.append(el("b", "", n.etapes[n.etape - 1]), ` · ${progression}`);
    legende.setAttribute("aria-hidden", "true");
    return [bloc, legende];
  }

  function contenu(n) {
    const pastille = el("span", `notif-pastille-icone ton-${n.ton}`);
    pastille.append(icone(n.icone));
    const corps = el("span", "notif-corps");
    corps.append(el("b", "notif-titre", n.titre), el("span", "notif-texte", n.texte));
    if (n.etape) corps.append(...frise(n));
    const date = el("time", "notif-date", quand(n.date));
    date.dateTime = n.date;
    corps.append(date);
    return [pastille, corps];
  }

  function elementListe(n) {
    const li = el("li");
    const lien = el("a", "notif-element" + (n.lue ? "" : " non-lue"));
    lien.href = n.lien;
    lien.dataset.notifId = n.id;
    lien.append(...contenu(n));
    if (!n.lue) lien.append(el("span", "notif-point"), el("span", "sr-only", T("notif_unread_sr")));
    li.append(lien);
    return li;
  }

  function afficherListe(notifications) {
    liste.replaceChildren();
    liste.setAttribute("aria-busy", "false");
    if (!notifications.length) {
      const vide = el("li", "notif-vide");
      vide.append(icone("cloche"), el("span", "", T("notif_empty")));
      liste.append(vide);
      return;
    }
    notifications.forEach(n => liste.append(elementListe(n)));
  }

  function majCompteur(nombre) {
    document.querySelectorAll("[data-compteur-notif]").forEach(pastille => {
      const avant = pastille.textContent;
      pastille.textContent = nombre > 99 ? "99+" : String(nombre);
      pastille.hidden = nombre === 0;
      if (nombre > Number(avant) && !pastille.hidden) {
        pastille.classList.remove("rebond");
        void pastille.offsetWidth;
        pastille.classList.add("rebond");
      }
    });
    bouton.setAttribute("aria-label", nombre
      ? `${bouton.dataset.libelle}, ${bouton.dataset.libelleNonLues.replace("{n}", nombre)}`
      : bouton.dataset.libelle);
    if (toutLire) toutLire.hidden = nombre === 0;
    document.title = nombre ? `(${nombre}) ${titreOrigine}` : titreOrigine;
  }

  // ---------- fenêtres ----------
  function fermerFenetre(fenetre) {
    if (!fenetre.isConnected || fenetre.classList.contains("sortie")) return;
    fenetre.classList.add("sortie");
    const retirer = () => fenetre.remove();
    fenetre.addEventListener("animationend", retirer, { once: true });
    setTimeout(retirer, 400);   // animations désactivées : on retire quand même
  }

  function annoncer(n) {
    const fenetre = el("article", `notif-fenetre ton-${n.ton}`);
    fenetre.setAttribute("aria-label", T("notif_new", { titre: n.titre }));
    const [pastille, corps] = contenu(n);
    const action = el("a", "btn btn-secondaire btn-petit notif-fenetre-action", n.etape ? T("notif_track") : T("notif_view"));
    action.href = n.lien;
    corps.insertBefore(action, corps.querySelector(".notif-date"));
    const fermer = el("button", "notif-fenetre-fermer");
    fermer.type = "button";
    fermer.setAttribute("aria-label", T("notif_close"));
    fermer.append(icone("fermer"));
    fermer.addEventListener("click", () => fermerFenetre(fenetre));
    const minuteur = el("span", "notif-minuteur");
    minuteur.style.animationDuration = `${DUREE_FENETRE}ms`;
    fenetre.append(pastille, corps, fermer, minuteur);
    // Fermeture automatique, suspendue tant que la souris ou le clavier est sur la fenêtre.
    let restant = DUREE_FENETRE, debut = Date.now(), minuterie = setTimeout(() => fermerFenetre(fenetre), restant);
    const pause = () => { clearTimeout(minuterie); restant -= Date.now() - debut; fenetre.classList.add("en-pause"); };
    const reprise = () => { debut = Date.now(); minuterie = setTimeout(() => fermerFenetre(fenetre), Math.max(restant, 1500)); fenetre.classList.remove("en-pause"); };
    fenetre.addEventListener("mouseenter", pause);
    fenetre.addEventListener("mouseleave", reprise);
    fenetre.addEventListener("focusin", pause);
    fenetre.addEventListener("focusout", event => { if (!fenetre.contains(event.relatedTarget)) reprise(); });
    const maximum = matchMedia("(max-width: 760px)").matches ? 1 : 3;   // sur mobile, une seule à la fois
    while (fenetres.children.length >= maximum) fenetres.firstElementChild.remove();
    fenetres.append(fenetre);
  }

  function annoncerNouvelles(notifications) {
    const plusRecente = notifications.reduce((max, n) => Math.max(max, n.id), 0);
    const reference = lireStockage() ?? derniereAnnoncee;   // un autre onglet a peut-être déjà annoncé
    let aAnnoncer;
    if (reference === null) {
      // Première visite sur cet appareil : seulement la plus récente non lue, si elle date de moins d'un jour.
      aAnnoncer = notifications.filter(n => !n.lue && Date.now() - new Date(n.date).getTime() < 86400000).slice(0, 1);
    } else {
      aAnnoncer = notifications.filter(n => n.id > reference && !n.lue).slice(0, 3).reverse();
    }
    aAnnoncer.forEach((n, i) => setTimeout(() => annoncer(n), i * 600));
    derniereAnnoncee = Math.max(reference ?? 0, plusRecente) || null;
    if (derniereAnnoncee) ecrireStockage(derniereAnnoncee);
  }

  // ---------- chargement ----------
  async function charger() {
    if (enCours) return enCours;
    enCours = (async () => {
      try {
        const reponse = await fetch("/api/notifications", { headers: { Accept: "application/json" }, cache: "no-store" });
        if (!reponse.ok) throw new Error(String(reponse.status));
        const donnees = await reponse.json();
        majCompteur(donnees.non_lues);
        afficherListe(donnees.notifications);
        annoncerNouvelles(donnees.notifications);
      } catch {
        if (liste.getAttribute("aria-busy") === "true") {
          liste.replaceChildren(el("li", "notif-vide", T("notif_error")));
          liste.setAttribute("aria-busy", "false");
        }
      } finally {
        enCours = null;
      }
    })();
    return enCours;
  }

  async function marquerLues(ids) {
    try {
      const reponse = await fetch("/api/notifications/lues", {
        method: "POST", headers: { "Content-Type": "application/json", "X-CSRF-Token": jetonCsrf() },
        body: JSON.stringify(ids ? { ids } : {}),
      });
      if (!reponse.ok) return;
      const { non_lues: nombre } = await reponse.json();
      majCompteur(nombre);
      const selecteur = ids ? ids.map(id => `.notif-element[data-notif-id="${id}"]`).join(",") : ".notif-element.non-lue";
      document.querySelectorAll(selecteur).forEach(lien => {
        lien.classList.remove("non-lue");
        lien.querySelectorAll(".notif-point, .sr-only").forEach(n => n.remove());
      });
    } catch { /* réseau indisponible : l'état sera repris au prochain chargement */ }
  }

  // ---------- panneau ----------
  function ouvrir() {
    // Sur mobile, le panneau occupe la largeur de l'écran juste sous l'en-tête.
    panneau.style.setProperty("--notif-haut", `${Math.round(bouton.getBoundingClientRect().bottom + 8)}px`);
    panneau.hidden = false;
    document.body.classList.add("notif-ouvert");
    bouton.setAttribute("aria-expanded", "true");
    charger();
    document.addEventListener("click", clicExterieur, true);
  }
  function fermer(rendreFocus = false) {
    if (panneau.hidden) return;
    panneau.hidden = true;
    document.body.classList.remove("notif-ouvert");
    bouton.setAttribute("aria-expanded", "false");
    document.removeEventListener("click", clicExterieur, true);
    if (rendreFocus) bouton.focus();
  }
  function clicExterieur(event) {
    if (!racine.contains(event.target)) fermer();
  }

  bouton.setAttribute("role", "button");
  bouton.setAttribute("aria-expanded", "false");
  bouton.addEventListener("click", event => {
    event.preventDefault();
    panneau.hidden ? ouvrir() : fermer();
  });
  bouton.addEventListener("keydown", event => {
    if (event.key === " ") { event.preventDefault(); bouton.click(); }
  });
  racine.addEventListener("keydown", event => {
    if (event.key === "Escape" && !panneau.hidden) { event.stopPropagation(); fermer(true); }
  });
  toutLire?.addEventListener("click", () => marquerLues(null));

  // Page « Mes notifications » : le bouton fonctionne sans recharger la page.
  document.querySelector("[data-notif-tout-lire-page]")?.addEventListener("submit", event => {
    event.preventDefault();
    marquerLues(null).then(() => event.target.remove());
  });
  document.querySelectorAll(".page-notifications time.notif-date").forEach(t => { t.title = t.textContent; t.textContent = quand(t.dateTime); });

  // Premier chargement, puis toutes les 30 s tant que l'onglet est visible ; dès le retour sur l'onglet.
  charger();
  setInterval(() => { if (!document.hidden) charger(); }, INTERVALLE);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) charger(); });
})();
