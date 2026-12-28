// Stores and their products on the website (REQ-BE-199). Only an administrator changes a store
// (REQ-BE-193); everyone on this page manages products (REQ-BE-198). A product saves itself as
// soon as it changes, because every list that has it shows the change.
const isAdmin = document.getElementById("store-page").dataset.admin === "true";
let stores = [];
let current = null; // the chosen store
let products = [];
let photoTarget = null; // id of the product that gets the next uploaded photo
let searchTimer = null;

const $ = (id) => document.getElementById(id);

document.addEventListener("DOMContentLoaded", async () => {
    try {
        await loadStores();
    } catch (err) {
        $("store-list").textContent = `Laden mislukt: ${err.message}`;
    }
    if (isAdmin) $("btn-new-store").addEventListener("click", newStoreDialog);
    $("store-list").addEventListener("click", (e) => {
        const card = e.target.closest("[data-store]");
        if (card) openStore(card.dataset.store);
    });
    $("btn-save-store").addEventListener("click", saveStore);
    $("btn-delete-store").addEventListener("click", deleteStore);
    $("btn-logo-off").addEventListener("click", () => setLogo(null));
    $("store-logo").addEventListener("click", () => isAdmin && $("store-logo-file").click());
    $("store-logo-file").addEventListener("change", (e) => {
        const file = e.target.files[0];
        e.target.value = "";
        if (file) setLogo(file);
    });
    $("product-search").addEventListener("input", () => {
        clearTimeout(searchTimer);
        searchTimer = setTimeout(loadProducts, 200);
    });
    $("btn-new-product").addEventListener("click", newProduct);
    $("product-new").addEventListener("keydown", (e) => {
        if (e.key === "Enter") {
            e.preventDefault();
            newProduct();
        }
    });
    $("product-list").addEventListener("click", onProductClick);
    $("product-list").addEventListener("change", onProductChange);
    $("product-photo-file").addEventListener("change", uploadProductPhoto);
});

function logoHtml(store) {
    return store.logo_url
        ? `<img src="${escapeHtml(store.logo_url)}" alt="">`
        : '<span class="material-symbols-rounded">storefront</span>';
}

async function loadStores() {
    stores = await api("/api/shopping/stores");
    $("store-list").innerHTML = stores.map((s) => `
        <button type="button" class="shop-card store-card${current && current.id === s.id ? " active" : ""}" data-store="${escapeHtml(s.id)}">
            <span class="store-card-logo">${logoHtml(s)}</span>
            <span>
                <span class="shop-card-name">${escapeHtml(s.name)}</span>
                <span class="shop-card-meta">${s.product_count} ${s.product_count === 1 ? "product" : "producten"}</span>
            </span>
        </button>`).join("");
}

async function openStore(id) {
    current = stores.find((s) => s.id === id) || null;
    $("product-search").value = "";
    await loadStores();
    renderStore();
    await loadProducts();
}

function renderStore() {
    $("store-editor").classList.toggle("hidden", !current);
    if (!current) return;
    $("store-name").value = current.name;
    $("store-search").value = current.search_url || "";
    $("store-name").disabled = !isAdmin;
    $("store-search").disabled = !isAdmin;
    $("store-actions").classList.toggle("hidden", !isAdmin);
    $("btn-logo-off").classList.toggle("hidden", !current.logo_url);
    $("store-logo").innerHTML = logoHtml(current);
    $("store-logo").title = isAdmin ? "Logo uploaden" : "";
    $("store-logo").disabled = !isAdmin;
}

function newStoreDialog() {
    showModal(`
        <h2>Nieuwe winkel</h2>
        <form id="new-store-form">
            <div class="form-group">
                <label for="new-store-name">Naam</label>
                <input type="text" id="new-store-name" maxlength="40" required>
            </div>
            <div class="form-group">
                <label for="new-store-search">Zoekadres (mag leeg)</label>
                <input type="text" id="new-store-search" maxlength="500" placeholder="https://www.winkel.nl/zoeken?q={q}">
            </div>
            <div class="modal-actions">
                <button type="button" class="btn btn-secondary" onclick="hideModal()">Annuleren</button>
                <button type="submit" class="btn btn-primary">Maken</button>
            </div>
        </form>`);
    $("new-store-name").focus();
    $("new-store-form").addEventListener("submit", async (e) => {
        e.preventDefault();
        try {
            const created = await api("/api/shopping/stores", {
                method: "POST",
                body: JSON.stringify({ name: $("new-store-name").value, search_url: $("new-store-search").value }),
            });
            hideModal();
            await openStoreAfterLoad(created.id);
        } catch (err) {
            showToast(escapeHtml(err.message), "error", 5000);
        }
    });
}

async function openStoreAfterLoad(id) {
    stores = await api("/api/shopping/stores");
    await openStore(id);
}

async function saveStore() {
    try {
        const saved = await api(`/api/shopping/stores/${encodeURIComponent(current.id)}`, {
            method: "PUT",
            body: JSON.stringify({ name: $("store-name").value, search_url: $("store-search").value }),
        });
        current = saved;
        await loadStores();
        renderStore();
        showToast("Opgeslagen", "success", 3000);
    } catch (err) {
        showToast(escapeHtml(err.message), "error", 5000);
    }
}

async function setLogo(file) {
    try {
        const path = `/api/shopping/stores/${encodeURIComponent(current.id)}/logo`;
        if (file) {
            const form = new FormData();
            form.append("file", file);
            const res = await fetch(path, { method: "POST", body: form });
            const body = await res.json();
            if (!res.ok) throw new Error(body.detail || "Uploaden mislukt");
            current = body;
        } else {
            current = await api(path, { method: "DELETE" });
        }
        await loadStores();
        renderStore();
    } catch (err) {
        showToast(escapeHtml(err.message), "error", 5000);
    }
}

function deleteStore() {
    showModal(`
        <h2>Winkel verwijderen?</h2>
        <p>'${escapeHtml(current.name)}' en de producten van deze winkel worden verwijderd.</p>
        <div class="modal-actions">
            <button type="button" class="btn btn-secondary" onclick="hideModal()">Annuleren</button>
            <button type="button" class="btn btn-danger" id="btn-confirm-delete">Verwijderen</button>
        </div>`);
    $("btn-confirm-delete").addEventListener("click", async () => {
        try {
            await api(`/api/shopping/stores/${encodeURIComponent(current.id)}`, { method: "DELETE" });
            hideModal();
            current = null;
            renderStore();
            await loadStores();
        } catch (err) {
            hideModal();
            showToast(escapeHtml(err.message), "error", 5000);
        }
    });
}

// --- products (REQ-BE-198) ---

async function loadProducts() {
    if (!current) return;
    const q = $("product-search").value.trim();
    try {
        products = await api(`/api/shopping/stores/${encodeURIComponent(current.id)}/products?q=${encodeURIComponent(q)}`);
    } catch (err) {
        showToast(escapeHtml(err.message), "error", 5000);
        return;
    }
    renderProducts();
}

function renderProducts() {
    const el = $("product-list");
    if (!products.length) {
        el.innerHTML = `<li class="hint">${$("product-search").value.trim() ? "Geen producten gevonden." : "Nog geen producten."}</li>`;
        return;
    }
    el.innerHTML = products.map((p) => `
        <li class="shop-item" data-product="${p.id}">
            <button type="button" class="shop-photo" data-action="photo" title="Foto uploaden">
                ${p.photo_url ? `<img src="${escapeHtml(p.photo_url)}" alt="">` : '<span class="material-symbols-rounded">add_a_photo</span>'}
            </button>
            <input type="text" class="shop-item-name" data-field="name" maxlength="80" value="${escapeHtml(p.name)}">
            <span class="shop-card-meta product-lists">${p.list_count === 0 ? "op geen lijst" : `op ${p.list_count} ${p.list_count === 1 ? "lijst" : "lijsten"}`}</span>
            <span class="shop-item-actions">
                ${p.photo_url ? '<button type="button" class="btn-icon" data-action="nophoto" title="Foto verwijderen"><span class="material-symbols-rounded">hide_image</span></button>' : ""}
                <button type="button" class="btn-icon" data-action="delete" title="Verwijderen"${p.list_count ? ' disabled' : ""}><span class="material-symbols-rounded">delete</span></button>
            </span>
        </li>`).join("");
}

async function saveProduct(id, fields) {
    try {
        const saved = await api(`/api/shopping/products/${id}`, { method: "PUT", body: JSON.stringify(fields) });
        products = products.map((p) => (p.id === id ? saved : p));
        renderProducts();
    } catch (err) {
        showToast(escapeHtml(err.message), "error", 5000);
        await loadProducts();
    }
}

async function onProductClick(e) {
    const button = e.target.closest("[data-action]");
    if (!button) return;
    const id = parseInt(button.closest("[data-product]").dataset.product);
    switch (button.dataset.action) {
        case "photo":
            photoTarget = id;
            $("product-photo-file").click();
            break;
        case "nophoto":
            await saveProduct(id, { photo_id: null });
            break;
        case "delete":
            try {
                await api(`/api/shopping/products/${id}`, { method: "DELETE" });
                await loadProducts();
                await loadStores();
            } catch (err) {
                showToast(escapeHtml(err.message), "error", 5000);
            }
            break;
    }
}

function onProductChange(e) {
    if (e.target.dataset.field !== "name") return;
    const id = parseInt(e.target.closest("[data-product]").dataset.product);
    saveProduct(id, { name: e.target.value });
}

async function uploadProductPhoto(e) {
    const file = e.target.files[0];
    e.target.value = "";
    if (!file || photoTarget === null) return;
    const form = new FormData();
    form.append("store", current.id);
    form.append("file", file);
    try {
        const res = await fetch("/api/shopping/photos", { method: "POST", body: form });
        const body = await res.json();
        if (!res.ok) throw new Error(body.detail || "Uploaden mislukt");
        await saveProduct(photoTarget, { photo_id: body.id });
    } catch (err) {
        showToast(escapeHtml(err.message), "error", 5000);
    }
}

async function newProduct() {
    const name = $("product-new").value.trim();
    if (!name) return;
    try {
        await api(`/api/shopping/stores/${encodeURIComponent(current.id)}/products`, {
            method: "POST",
            body: JSON.stringify({ name }),
        });
        $("product-new").value = "";
        await loadProducts();
        await loadStores();
    } catch (err) {
        showToast(escapeHtml(err.message), "error", 5000);
    }
}
