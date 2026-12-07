// Textes de l'interface pour le JavaScript, dans la langue du visiteur (bloc #textes-js de base.html).
// T("added", { name: "Robe" }) → « Robe » ajouté à votre panier ; une clé inconnue est rendue telle quelle.
(() => {
  let textes = {};
  try { textes = JSON.parse(document.getElementById("textes-js")?.textContent || "{}"); } catch { /* textes par défaut */ }
  window.T = (cle, valeurs = {}) => (textes[cle] ?? cle).replace(/\{(\w+)\}/g, (tout, nom) => (nom in valeurs ? valeurs[nom] : tout));
  // Montants comme sur le serveur : espace fine insécable entre les milliers, puis « F ».
  window.fcfa = valeur => new Intl.NumberFormat("fr-FR").format(valeur).replace(/\s/g, " ") + " F";
  window.articles = n => `${n} ${T(n > 1 ? "item_many" : "item_one")}`;
})();
