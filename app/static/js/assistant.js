(() => {
  const panneau = document.getElementById("assistant");
  const bouton = document.getElementById("assistant-ouvrir");
  const fil = document.getElementById("fil");
  const form = document.getElementById("saisie");
  const champ = document.getElementById("message");
  const photo = document.getElementById("photo");
  const jointe = document.getElementById("photo-jointe");
  const apercu = document.getElementById("photo-apercu");
  const NOMS = { "teranga-conseiller": T("agent_conseiller"), "teranga-commande": T("agent_commande"),
                  "teranga-sav": T("agent_sav"), "humain": T("agent_humain") };
  // Le fil n'est pas lu au fil de l'écriture : chaque réponse complète est annoncée une seule fois ici.
  const annonce = document.getElementById("assistant-annonce");
  const annoncer = texte => { annonce.textContent = ""; setTimeout(() => { annonce.textContent = texte; }, 50); };
  const confirmation = document.getElementById("assistant-confirmation");
  const boutonNouvelle = document.getElementById("assistant-nouvelle");
  // Accueil et suggestions d'origine, réaffichés quand le client démarre une nouvelle conversation.
  const accueil = [...fil.children].map(n => n.cloneNode(true));
  const jetonCsrf = () => document.querySelector('meta[name="csrf-token"]')?.content || "";
  let historique = null;
  let image = null, enCours = false;
  // Seuls les éléments réellement affichés (un parent masqué, comme la confirmation fermée, les exclut).
  const focusables = () => [...panneau.querySelectorAll("button, textarea, input:not([type=file]), a")]
    .filter(el => !el.disabled && el.getClientRects().length);

  function ouvrir() {
    panneau.hidden = false; bouton.hidden = true; bouton.setAttribute("aria-expanded", "true"); champ.focus();
    chargerHistorique();
  }
  function fermer() {
    confirmation.hidden = true;
    panneau.hidden = true; bouton.hidden = false; bouton.setAttribute("aria-expanded", "false"); bouton.focus();
  }
  bouton.addEventListener("click", ouvrir);
  document.getElementById("assistant-fermer").addEventListener("click", fermer);
  document.addEventListener("keydown", e => {
    if (panneau.hidden) return;
    if (e.key === "Escape") {
      if (!confirmation.hidden) { confirmation.hidden = true; boutonNouvelle.focus(); return; }
      fermer(); return;
    }
    if (e.key !== "Tab") return;
    const elements = focusables();
    if (!elements.length) return;
    const premier = elements[0], dernier = elements[elements.length - 1];
    if (e.shiftKey && document.activeElement === premier) { e.preventDefault(); dernier.focus(); }
    else if (!e.shiftKey && document.activeElement === dernier) { e.preventDefault(); premier.focus(); }
  });
  document.querySelectorAll("[data-ouvrir-assistant]").forEach(el => el.addEventListener("click", e => { e.preventDefault(); ouvrir(); }));
  document.addEventListener("click", e => {
    const s = e.target.closest("[data-suggestion]");
    if (s) { e.preventDefault(); ouvrir(); envoyer(s.dataset.suggestion); return; }
    if (e.target.closest("[data-joindre-photo]")) { e.preventDefault(); photo.click(); }
  });

  // L'agent qui vient de répondre s'allume dans la bande « Votre équipe » de l'en-tête.
  function signalerAgent(agent) {
    panneau.querySelectorAll("[data-equipe-agent]").forEach(el => el.classList.toggle("actif", el.dataset.equipeAgent === agent));
  }
  function libelleAgent(div, agent) {
    if (!NOMS[agent] || div.querySelector(".qui")) return;
    div.dataset.agent = agent;
    signalerAgent(agent);
    const qui = document.createElement("span"); qui.className = "qui"; qui.textContent = NOMS[agent]; div.prepend(qui);
  }

  // Mise en forme légère du texte de l'agent (gras, listes, liens internes), construite en DOM :
  // aucun texte généré n'est injecté comme HTML.
  function enLigne(parent, texte) {
    const motif = /\*\*(.+?)\*\*|\[([^\]]+)\]\((\/(?!\/)[^\s)]*)\)/g;
    let position = 0, m;
    while ((m = motif.exec(texte))) {
      parent.append(document.createTextNode(texte.slice(position, m.index)));
      if (m[1] !== undefined) { const b = document.createElement("strong"); b.textContent = m[1]; parent.append(b); }
      else { const a = document.createElement("a"); a.href = m[3]; a.textContent = m[2]; parent.append(a); }
      position = motif.lastIndex;
    }
    parent.append(document.createTextNode(texte.slice(position)));
  }
  function mettreEnForme(div, texte) {
    const qui = div.querySelector(".qui");
    div.replaceChildren(...(qui ? [qui] : []));
    let liste = null, paragraphe = null;
    for (const brute of texte.replace(/\r/g, "").split("\n")) {
      const ligne = brute.trim();
      const puce = ligne.match(/^(?:[-*•]|(\d+)[.)])\s+(.*)$/);
      if (!ligne) { liste = paragraphe = null; continue; }
      if (puce) {
        const type = puce[1] ? "OL" : "UL";
        if (!liste || liste.tagName !== type) { liste = document.createElement(type); div.append(liste); }
        const li = document.createElement("li"); enLigne(li, puce[2]); liste.append(li);
        paragraphe = null;
        continue;
      }
      liste = null;
      const titre = ligne.replace(/^#{1,6}\s+/, "");
      if (paragraphe) paragraphe.append(document.createElement("br"));
      else { paragraphe = document.createElement("p"); div.append(paragraphe); }
      if (titre !== ligne) { const b = document.createElement("strong"); b.textContent = titre; paragraphe.append(b); }
      else enLigne(paragraphe, ligne);
    }
    div.classList.add("mis-en-forme");
  }

  function ajouter(classe, texte, extra) {
    const div = document.createElement("div");
    div.className = "msg " + classe;
    if (extra?.agent) libelleAgent(div, extra.agent);
    if (classe === "agent" && texte) mettreEnForme(div, texte);
    else div.append(document.createTextNode(texte));
    if (extra?.image) { const im = document.createElement("img"); im.src = extra.image; im.className = "apercu"; im.alt = T("photo_sent"); div.append(im); }
    if (classe.startsWith("agent") && texte && !extra?.silencieux) annoncer(texte);
    fil.append(div);
    fil.scrollTop = fil.scrollHeight;
    return div;
  }

  // Le fil est conservé côté serveur (7 jours, lié au compte si le client est connecté) :
  // on le réaffiche à la première ouverture du panneau sur chaque page.
  function chargerHistorique() {
    historique ??= fetch("/api/assistant/historique", { headers: { "Accept": "application/json" } })
      .then(rep => rep.ok ? rep.json() : { messages: [] })
      .then(({ messages }) => {
        if (!messages?.length || fil.querySelector(".msg")) return;
        fil.setAttribute("aria-busy", "true");
        fil.querySelector(".suggestions")?.remove();
        for (const m of messages) {
          if (m.role === "user") ajouter("client", m.texte === "[photo envoyée]" ? T("photo_sent") : m.texte);
          else if (m.role === "human") ajouter("agent humain", m.texte, { agent: "humain", silencieux: true });
          else ajouter("agent", m.texte, { silencieux: true });
        }
        fil.removeAttribute("aria-busy");
        boutonNouvelle.hidden = false;
        fil.scrollTop = fil.scrollHeight;
      })
      .catch(() => {});
    return historique;
  }

  // Confirmation dans le panneau (et non la fenêtre native du navigateur) : même style, même langue, focus maîtrisé.
  boutonNouvelle.addEventListener("click", () => {
    if (enCours) return;
    confirmation.hidden = false;
    document.getElementById("assistant-annuler").focus();
  });
  document.getElementById("assistant-annuler").addEventListener("click", () => { confirmation.hidden = true; boutonNouvelle.focus(); });
  document.getElementById("assistant-effacer").addEventListener("click", async () => {
    confirmation.hidden = true;
    try {
      const rep = await fetch("/api/assistant/historique/effacer", { method: "POST", headers: { "X-CSRF-Token": jetonCsrf() } });
      if (!rep.ok) throw new Error();
      fil.replaceChildren(...accueil.map(n => n.cloneNode(true)));
      boutonNouvelle.hidden = true;
      signalerAgent(null);
      champ.focus();
    } catch {
      ajouter("agent", T("clear_failed"));
    }
  });

  function produits(liste) {
    if (!liste?.length) return;
    const zone = document.createElement("div"); zone.className = "mini-produits";
    for (const p of liste) {
      const a = document.createElement("a"); a.className = "mini"; a.href = p.url;
      const im = document.createElement("img"); im.src = p.image; im.alt = ""; im.loading = "lazy";
      const d = document.createElement("div"); const b = document.createElement("b"); b.textContent = p.nom;
      const prix = document.createElement("strong"); prix.textContent = fcfa(p.prix);
      d.append(b, prix);
      a.append(im, d); zone.append(a);
    }
    fil.append(zone); fil.scrollTop = fil.scrollHeight;
  }

  function squelettesProduits() {
    const zone = document.createElement("div");
    zone.className = "mini-produits mini-produits-squelettes";
    zone.setAttribute("aria-label", T("loading_products"));
    zone.setAttribute("role", "status");
    for (let i = 0; i < 3; i += 1) {
      const carte = document.createElement("div");
      carte.className = "mini squelette-produit";
      carte.innerHTML = '<span class="squelette-image"></span><span class="squelette-texte"><span></span><span></span></span>';
      zone.append(carte);
    }
    fil.append(zone); fil.scrollTop = fil.scrollHeight;
    return zone;
  }

  async function envoyer(texte) {
    if (enCours) return;
    texte = (texte ?? champ.value).trim();
    if (!texte && !image) { champ.focus(); return; }
    enCours = true;
    await chargerHistorique();   // le fil précédent s'affiche avant le nouveau message
    boutonNouvelle.hidden = false;
    fil.querySelector(".suggestions")?.remove();
    ajouter("client", texte || T("photo_here"), { image });
    const corps = { message: texte, image };
    champ.value = ""; ajusterChamp(); retirerPhoto();
    const attente = ajouter("agent", "");
    attente.innerHTML = '<span class="ecrit"><i></i><i></i><i></i></span>';
    attente.querySelector(".ecrit").setAttribute("aria-label", T("writing"));
    const chargementProduits = squelettesProduits();
    // Déclaré hors du try : l'appel de secours ci-dessous en a aussi besoin.
    const csrf = jetonCsrf();
    try {
      const rep = await fetch("/api/assistant/flux", { method: "POST", headers: { "Content-Type": "application/json", "Accept": "text/event-stream", "X-CSRF-Token": csrf }, body: JSON.stringify(corps) });
      // Refus du serveur (limite atteinte, photo invalide, session expirée) : on affiche son message
      // tel quel, sans relancer une seconde requête qui compterait elle aussi dans la limite.
      if ([403, 413, 422, 429].includes(rep.status)) {
        const refus = await rep.json().catch(() => ({}));
        attente.remove();
        chargementProduits.remove();
        ajouter("agent", refus.reponse || T(rep.status === 403 ? "session_expired" : "send_failed"));
        return;
      }
      if (!rep.ok || !rep.body) throw new Error("flux indisponible");
      const lecteur = rep.body.getReader();
      const decodeur = new TextDecoder();
      let tampon = "";
      let data = {};
      let texteRecu = "";
      const message = ajouter("agent", "", { silencieux: true });
      message.classList.add("en-cours");   // curseur clignotant tant que la réponse s'écrit
      attente.remove();
      chargementProduits.remove();
      while (true) {
        const { value, done } = await lecteur.read();
        tampon += decodeur.decode(value || new Uint8Array(), { stream: !done });
        const evenements = tampon.split("\n\n");
        tampon = evenements.pop();
        for (const bloc of evenements) {
          const ligne = bloc.split("\n").find(item => item.startsWith("data: "));
          if (!ligne) continue;
          const evenement = JSON.parse(ligne.slice(6));
          if (evenement.type === "delta") {
            texteRecu += evenement.text;
            message.append(document.createTextNode(evenement.text));
            fil.scrollTop = fil.scrollHeight;
          } else if (evenement.type === "meta") {
            data = evenement;
          } else if (evenement.type === "error") {
            throw new Error(evenement.message);
          }
        }
        if (done) break;
      }
      message.classList.remove("en-cours");
      libelleAgent(message, data.agent);
      if (texteRecu) { mettreEnForme(message, texteRecu); annoncer(texteRecu); }
      produits(data.produits);
      if (data.lien_paiement) {
        const a = document.createElement("a"); a.href = "/paiement"; a.className = "btn btn-principal btn-petit lien-paiement";
        a.textContent = T("check_and_pay"); fil.append(a); fil.scrollTop = fil.scrollHeight;
      }
      if (typeof data.nb_panier === "number") document.querySelectorAll("[data-compteur-panier]").forEach(e => { e.textContent = data.nb_panier; });
    } catch (erreur) {
      fil.querySelector(".msg.en-cours")?.classList.remove("en-cours");
      attente.remove();
      chargementProduits.remove();
      // Le POST JSON historique reste disponible si le navigateur ou le proxy bloque SSE.
      try {
        const secours = await fetch("/api/assistant", { method: "POST", headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf }, body: JSON.stringify(corps) });
        const data = await secours.json();
        ajouter("agent", data.reponse || erreur.message, { agent: data.agent });
        produits(data.produits);
        if (typeof data.nb_panier === "number") document.querySelectorAll("[data-compteur-panier]").forEach(e => { e.textContent = data.nb_panier; });
      } catch {
        ajouter("agent", T("connection_failed"));
      }
    } finally { enCours = false; champ.focus(); }
  }

  form.addEventListener("submit", e => { e.preventDefault(); envoyer(); });
  // Le champ grandit avec le texte, jusqu'à la hauteur maximale fixée par la feuille de style.
  const ajusterChamp = () => { champ.style.height = "auto"; champ.style.height = champ.scrollHeight + "px"; };
  champ.addEventListener("input", ajusterChamp);
  champ.addEventListener("keydown", e => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); envoyer(); } });

  document.getElementById("photo-bouton").addEventListener("click", () => photo.click());
  document.getElementById("photo-retirer").addEventListener("click", retirerPhoto);
  const boutonEnvoyer = form.querySelector(".envoyer");
  function retirerPhoto() { image = null; photo.value = ""; jointe.hidden = true; boutonEnvoyer.classList.remove("avec-photo"); }
  photo.addEventListener("change", () => {
    const f = photo.files[0]; if (!f) return;
    if (f.size > 4 * 1024 * 1024) { ajouter("agent", T("photo_too_big")); return; }
    const r = new FileReader();
    r.onload = () => { image = r.result; apercu.src = image; jointe.hidden = false; boutonEnvoyer.classList.add("avec-photo"); champ.focus(); };
    r.readAsDataURL(f);
  });
})();
