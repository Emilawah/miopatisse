(async function () {
  const $ = (s) => document.querySelector(s);
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const norm = (s) => String(s ?? "").normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase().replace(/œ/g, "oe").replace(/æ/g, "ae");
  const fmtDate = (iso) => new Date(iso).toLocaleDateString("fr-FR", { day: "numeric", month: "long", year: "numeric" });

  const [config, data] = await Promise.all([
    fetch("site.config.json", { cache: "no-cache" }).then((r) => r.json()),
    fetch("data/recettes.json", { cache: "no-cache" }).then((r) => r.json()),
  ]);

  // Identité du site
  const igUrl = `https://www.instagram.com/${config.instagram}/`;
  document.title = `${config.nom} · Recettes de pâtisserie`;
  $("#brand").textContent = config.nom;
  $("#foot-name").textContent = config.nom;
  $("#slogan").textContent = config.slogan;
  $("#ig-handle").textContent = "@" + config.instagram;
  $("#ig-link").href = igUrl;
  $("#foot-ig").href = igUrl;
  $("#year").textContent = new Date().getFullYear();
  if (data.misAJour) $("#updated").textContent = "Dernière mise à jour : " + fmtDate(data.misAJour);

  const recettes = (data.recettes || []).sort((a, b) => b.date.localeCompare(a.date));
  $("#count").textContent = recettes.length;

  // Catégories = hashtags hors hashtags "recette"
  const skip = new Set(config.hashtags.map(norm));
  const freq = new Map();
  recettes.forEach((r) => (r.tags || []).forEach((t) => {
    if (!skip.has(norm(t))) freq.set(t, (freq.get(t) || 0) + 1);
  }));
  const topTags = [...freq.entries()].filter(([, n]) => n >= 1).sort((a, b) => b[1] - a[1]).slice(0, 10).map(([t]) => t);

  let activeTag = null;
  const chips = $("#chips");
  function renderChips() {
    chips.innerHTML = ["Toutes", ...topTags].map((t, i) => {
      const val = i === 0 ? "" : t;
      const pressed = (activeTag || "") === val;
      return `<button class="chip" data-tag="${esc(val)}" aria-pressed="${pressed}">${i === 0 ? t : "#" + esc(t)}</button>`;
    }).join("");
  }
  chips.addEventListener("click", (e) => {
    const b = e.target.closest(".chip");
    if (!b) return;
    activeTag = b.dataset.tag || null;
    renderChips();
    renderGrid();
  });

  const searchIndex = new Map(recettes.map((r) => [r.id, norm([r.titre, r.description, ...(r.ingredients || []), ...(r.tags || [])].join(" "))]));
  const NEW_MS = 14 * 24 * 3600 * 1000;

  function card(r) {
    const isNew = Date.now() - new Date(r.date).getTime() < NEW_MS;
    const img = r.image
      ? `<img src="${esc(r.image)}" alt="" loading="lazy">`
      : `<div class="placeholder">${esc((r.titre || "?").trim().charAt(0))}</div>`;
    return `<button class="card" data-id="${esc(r.id)}">
      <div class="card__img">${img}${isNew ? '<span class="card__new">Nouveau</span>' : ""}<span class="card__play">▶</span></div>
      <div class="card__body">
        <h2 class="card__title">${esc(r.titre)}</h2>
        <p class="card__meta">${fmtDate(r.date)}${r.duree ? " · " + esc(r.duree) : ""}</p>
      </div>
    </button>`;
  }

  function renderGrid() {
    const q = norm($("#q").value.trim());
    const list = recettes.filter((r) =>
      (!activeTag || (r.tags || []).includes(activeTag)) &&
      (!q || q.split(/\s+/).every((w) => searchIndex.get(r.id).includes(w)))
    );
    $("#grid").innerHTML = list.map(card).join("");
    $("#empty").hidden = list.length > 0;
  }

  $("#q").addEventListener("input", renderGrid);
  $("#grid").addEventListener("click", (e) => {
    const c = e.target.closest(".card");
    if (c) location.hash = "recette-" + c.dataset.id;
  });

  // Fiche recette
  const modal = $("#modal");
  function openRecette(id) {
    const r = recettes.find((x) => x.id === id);
    if (!r) return;
    $("#m-title").textContent = r.titre;
    $("#m-date").textContent = fmtDate(r.date);
    $("#m-meta").innerHTML = [r.duree, ...(r.tags || []).filter((t) => !skip.has(norm(t))).map((t) => "#" + t)]
      .filter(Boolean).map((m) => `<span>${esc(m)}</span>`).join("");
    $("#m-desc").innerHTML = (r.description || []).map((p) => `<p>${esc(p)}</p>`).join("");
    $("#m-ing").innerHTML = (r.ingredients || []).map((i) => `<li>${esc(i)}</li>`).join("");
    $("#m-steps").innerHTML = (r.etapes || []).map((i) => `<li>${esc(i)}</li>`).join("");
    $("#m-ing-wrap").hidden = !(r.ingredients || []).length;
    $("#m-steps-wrap").hidden = !(r.etapes || []).length;
    $("#m-link").href = r.lien || igUrl;

    // Vidéo intégrée Instagram (lecture directe), avec la miniature en attendant
    const media = $("#m-media");
    media.innerHTML = r.image ? `<img src="${esc(r.image)}" alt="">` : `<div class="placeholder">${esc(r.titre.charAt(0))}</div>`;
    if (r.lien && !data.demo) {
      media.innerHTML += `<blockquote class="instagram-media" data-instgrm-permalink="${esc(r.lien)}" data-instgrm-version="14" hidden></blockquote>`;
      loadEmbed().then(() => {
        const bq = media.querySelector(".instagram-media");
        if (!bq) return;
        bq.hidden = false;
        media.querySelector("img, .placeholder")?.remove();
        window.instgrm.Embeds.process();
      }).catch(() => {});
    }
    if (!modal.open) modal.showModal();
    modal.querySelector(".modal__text").scrollTop = 0;
  }
  let embedPromise;
  function loadEmbed() {
    if (window.instgrm) return Promise.resolve();
    return (embedPromise ||= new Promise((ok, ko) => {
      const s = document.createElement("script");
      s.src = "https://www.instagram.com/embed.js";
      s.async = true; s.onload = ok; s.onerror = ko;
      document.body.appendChild(s);
    }));
  }
  function closeModal() {
    if (location.hash) history.pushState("", document.title, location.pathname + location.search);
    if (modal.open) modal.close();
  }
  $("#m-close").addEventListener("click", closeModal);
  modal.addEventListener("click", (e) => { if (e.target === modal) closeModal(); });
  modal.addEventListener("close", () => { if (location.hash) history.pushState("", document.title, location.pathname + location.search); });

  function route() {
    const m = location.hash.match(/^#recette-(.+)$/);
    if (m) openRecette(decodeURIComponent(m[1]));
    else if (modal.open) modal.close();
  }
  window.addEventListener("hashchange", route);

  renderChips();
  renderGrid();
  route();
})();
