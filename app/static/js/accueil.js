// Extrait de templates/accueil.html : les scripts en ligne sont interdits par la CSP.
document.querySelectorAll("[data-copier-code]").forEach(bouton => {
  bouton.addEventListener("click", async () => {
    const message = bouton.parentElement.querySelector(".copie-message");
    try {
      await navigator.clipboard.writeText(bouton.dataset.copierCode);
      message.textContent = T("code_copied");
    } catch {
      message.textContent = T("code_select");
    }
  });
});

// Visuel de l'accueil : les photos suivent légèrement la souris, chacune selon sa profondeur.
// Décoratif : sans JavaScript, ou si l'utilisateur préfère réduire les animations, les photos restent immobiles.
(() => {
  const scene = document.querySelector("[data-parallaxe]");
  if (!scene || matchMedia("(prefers-reduced-motion: reduce)").matches || !matchMedia("(hover: hover) and (pointer: fine)").matches) return;
  const zone = scene.closest("section");
  let image = 0;
  zone.addEventListener("pointermove", e => {
    cancelAnimationFrame(image);
    image = requestAnimationFrame(() => {
      const r = zone.getBoundingClientRect();
      scene.style.setProperty("--px", ((e.clientX - r.left) / r.width - .5).toFixed(3));
      scene.style.setProperty("--py", ((e.clientY - r.top) / r.height - .5).toFixed(3));
    });
  });
  zone.addEventListener("pointerleave", () => { scene.style.setProperty("--px", 0); scene.style.setProperty("--py", 0); });
})();
