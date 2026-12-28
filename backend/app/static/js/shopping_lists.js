// Shopping lists on the website (REQ-BE-197): lists by store, favourites first; items are products
// of the list's store (REQ-BE-198), with the store's known products as suggestions (REQ-BE-195) and
// uploaded photos (REQ-BE-194). An item's photo is its product's photo, in every list.
let stores = [];
let lists = [];
let current = null; // the list being edited: {id, name, store, favourite, items, tasks}
let photoTarget = null; // index of the item that gets the next uploaded photo
let suggestTimer = null;

const storeName = (id) => (stores.find((s) => s.id === id) || {}).name || id;

document.addEventListener("DOMContentLoaded", async () => {
    try {
        stores = await api("/api/shopping/stores");
        await loadLists();
    } catch (err) {
        document.getElementById("shop-lists").textContent = `Laden mislukt: ${err.message}`;
    }
    document.getElementById("btn-new-list").addEventListener("click", newListDialog);
    document.getElementById("btn-add-item").addEventListener("click", () => addItem({ name: newItemInput().value }));
    newItemInput().addEventListener("keydown", (e) => {
        if (e.key === "Enter") {
            e.preventDefault();
            addItem({ name: newItemInput().value });
        }
    });
    newItemInput().addEventListener("input", () => {
        clearTimeout(suggestTimer);
        suggestTimer = setTimeout(loadSuggestions, 200);
    });
    document.getElementById("btn-save-list").addEventListener("click", saveList);
    document.getElementById("btn-copy-list").addEventListener("click", copyList);
    document.getElementById("btn-delete-list").addEventListener("click", deleteList);
    document.getElementById("shop-photo-file").addEventListener("change", uploadPhoto);
    document.getElementById("shop-items").addEventListener("click", onItemClick);
    document.getElementById("shop-items").addEventListener("change", onItemChange);
    document.getElementById("shop-lists").addEventListener("click", (e) => {
        const card = e.target.closest("[data-list]");
        if (card) openList(parseInt(card.dataset.list));
    });
});

function newItemInput() {
    return document.getElementById("shop-new-item");
}

async function loadLists() {
    lists = await api("/api/shopping/lists");
    const el = document.getElementById("shop-lists");
    if (!lists.length) {
        el.innerHTML = '<p class="hint">Nog geen lijsten. Maak er een met \'Nieuwe lijst\'.</p>';
        return;
    }
    const favourites = lists.filter((l) => l.favourite);
    const groups = favourites.length ? [["Favorieten", favourites]] : [];
    for (const store of stores) {
        const own = lists.filter((l) => !l.favourite && l.store === store.id);
        if (own.length) groups.push([store.name, own]);
    }
    el.innerHTML = groups.map(([title, items]) => `
        <h2 class="section-title">${escapeHtml(title)}</h2>
        ${items.map((l) => `
            <button type="button" class="shop-card${current && current.id === l.id ? " active" : ""}" data-list="${l.id}">
                <span class="shop-card-name">${l.favourite ? '<span class="material-symbols-rounded bp-icon-inline">star</span>' : ""}${escapeHtml(l.name)}</span>
                <span class="shop-card-meta">${escapeHtml(l.store_name)} · ${l.item_count} ${l.item_count === 1 ? "artikel" : "artikelen"}${l.tasks.length ? ` · ${l.tasks.length} ${l.tasks.length === 1 ? "taak" : "taken"}` : ""}</span>
            </button>`).join("")}
    `).join("");
}

function newListDialog() {
    showModal(`
        <h2>Nieuwe lijst</h2>
        <form id="new-list-form">
            <div class="form-group">
                <label for="new-list-store">Winkel</label>
                <select id="new-list-store">${stores.map((s) => `<option value="${s.id}">${escapeHtml(s.name)}</option>`).join("")}</select>
            </div>
            <div class="form-group">
                <label for="new-list-name">Naam</label>
                <input type="text" id="new-list-name" maxlength="60" required>
            </div>
            <div class="modal-actions">
                <button type="button" class="btn btn-secondary" onclick="hideModal()">Annuleren</button>
                <button type="submit" class="btn btn-primary">Maken</button>
            </div>
        </form>`);
    document.getElementById("new-list-name").focus();
    document.getElementById("new-list-form").addEventListener("submit", async (e) => {
        e.preventDefault();
        try {
            const created = await api("/api/shopping/lists", {
                method: "POST",
                body: JSON.stringify({
                    name: document.getElementById("new-list-name").value,
                    store: document.getElementById("new-list-store").value,
                }),
            });
            hideModal();
            current = created;
            await loadLists();
            renderEditor();
        } catch (err) {
            showToast(escapeHtml(err.message), "error", 5000);
        }
    });
}

async function openList(id) {
    current = await api(`/api/shopping/lists/${id}`);
    await loadLists();
    renderEditor();
}

function renderEditor() {
    const editor = document.getElementById("shop-editor");
    editor.classList.toggle("hidden", !current);
    if (!current) return;
    document.getElementById("shop-name").value = current.name;
    document.getElementById("shop-favourite").checked = !!current.favourite;
    document.getElementById("shop-store").textContent = `Winkel: ${storeName(current.store)}`;
    document.getElementById("shop-tasks").textContent = current.tasks.length
        ? `Hoort bij: ${current.tasks.map((t) => `${t.title} (${t.person_name || "?"}${t.anchor_date ? `, ${t.anchor_date}` : ""})`).join(", ")}`
        : "Hoort nog bij geen taak.";
    renderItems();
}

function renderItems() {
    const el = document.getElementById("shop-items");
    if (!current.items.length) {
        el.innerHTML = '<li class="hint">Nog geen artikelen.</li>';
        return;
    }
    el.innerHTML = current.items.map((item, i) => `
        <li class="shop-item" data-index="${i}">
            <button type="button" class="shop-photo" data-action="photo" title="Foto uploaden">
                ${item.photo_url ? `<img src="${escapeHtml(item.photo_url)}" alt="">` : '<span class="material-symbols-rounded">add_a_photo</span>'}
            </button>
            <input type="text" class="shop-item-name" data-field="name" maxlength="80" value="${escapeHtml(item.name)}">
            <input type="number" class="shop-item-qty" data-field="quantity" min="1" max="99" value="${item.quantity}">
            <input type="text" class="shop-item-note" data-field="note" maxlength="120" placeholder="Opmerking" value="${escapeHtml(item.note || "")}">
            <span class="shop-item-actions">
                ${item.photo_url ? '<button type="button" class="btn-icon" data-action="nophoto" title="Foto verwijderen"><span class="material-symbols-rounded">hide_image</span></button>' : ""}
                <button type="button" class="btn-icon" data-action="up" title="Omhoog"${i === 0 ? " disabled" : ""}><span class="material-symbols-rounded">arrow_upward</span></button>
                <button type="button" class="btn-icon" data-action="down" title="Omlaag"${i === current.items.length - 1 ? " disabled" : ""}><span class="material-symbols-rounded">arrow_downward</span></button>
                <button type="button" class="btn-icon" data-action="remove" title="Verwijderen"><span class="material-symbols-rounded">delete</span></button>
            </span>
        </li>`).join("");
}

function onItemClick(e) {
    const button = e.target.closest("[data-action]");
    if (!button) return;
    const i = parseInt(button.closest("[data-index]").dataset.index);
    const items = current.items;
    switch (button.dataset.action) {
        case "photo":
            photoTarget = i;
            document.getElementById("shop-photo-file").click();
            return;
        case "nophoto":
            items[i] = { ...items[i], photo_id: null, photo_url: null };
            photoNotice(items[i]);
            break;
        case "up":
            [items[i - 1], items[i]] = [items[i], items[i - 1]];
            break;
        case "down":
            [items[i + 1], items[i]] = [items[i], items[i + 1]];
            break;
        case "remove":
            items.splice(i, 1);
            break;
    }
    renderItems();
}

async function onItemChange(e) {
    const field = e.target.dataset.field;
    if (!field) return;
    const i = parseInt(e.target.closest("[data-index]").dataset.index);
    const item = current.items[i];
    if (field !== "name") {
        item[field] = field === "quantity" ? parseInt(e.target.value) || 1 : e.target.value;
        return;
    }
    const name = e.target.value.trim();
    if (!name || name.toLowerCase() === item.name.toLowerCase()) {
        item.name = name || item.name;
        return renderItems();
    }
    const product = await checkProduct(name, item);
    if (product === undefined) return renderItems(); // 'Nee' or already on the list: the old name stays
    current.items[i] = product
        ? {
              ...item,
              product_id: product.product_id,
              name: product.name,
              photo_id: item.photo_id ?? product.photo_id,
              photo_url: item.photo_url ?? product.photo_url,
          }
        : { ...item, product_id: null, name };
    renderItems();
}

// REQ-BE-198: a typed name that is already a product of the store asks whether to replace it.
// Resolves to the product after 'Ja', null for a name that is no product yet, and undefined when
// nothing may be saved ('Nee', or the product is already on the list).
async function checkProduct(name, self = null) {
    const key = name.toLowerCase();
    const twin = current.items.find((i) => i !== self && i.name.toLowerCase() === key);
    if (twin) {
        showToast(escapeHtml(`${twin.name} staat al op deze lijst`), "error", 5000);
        return undefined;
    }
    let found = [];
    try {
        found = await api(
            `/api/shopping/suggestions?store=${encodeURIComponent(current.store)}&q=${encodeURIComponent(name)}`,
        );
    } catch (_err) {
        return null; // the backend links the name to the product when it saves
    }
    const product = found.find((s) => s.name.toLowerCase() === key);
    if (!product || (self && self.product_id === product.product_id)) return null;
    return await askReplace(product);
}

function askReplace(product) {
    return new Promise((resolve) => {
        showModal(`
            <h2>Product vervangen?</h2>
            <p>${escapeHtml(`${product.name} staat al bij ${storeName(current.store)}. Wil je het product vervangen?`)}</p>
            <div class="modal-actions">
                <button type="button" class="btn btn-secondary" id="btn-replace-no">Nee</button>
                <button type="button" class="btn btn-primary" id="btn-replace-yes">Ja</button>
            </div>`);
        document.getElementById("modal-overlay").onclick = (e) => {
            if (e.target.id !== "modal-overlay") return;
            hideModal();
            resolve(undefined);
        };
        document.getElementById("btn-replace-no").addEventListener("click", () => {
            hideModal();
            resolve(undefined);
        });
        document.getElementById("btn-replace-yes").addEventListener("click", () => {
            hideModal();
            resolve(product);
        });
    });
}

function photoNotice(item) {
    showToast(escapeHtml(`De foto verandert in alle lijstjes met ${item.name}`), "success", 4000);
}

async function addItem({ name, product_id = null, photo_id = null, photo_url = null }) {
    name = (name || "").trim();
    if (!name || !current) return;
    hideSuggestions();
    if (!product_id) {
        // typed, not chosen from the suggestions: 'Nee' leaves the name in the field to change it
        const product = await checkProduct(name);
        if (product === undefined) return newItemInput().focus();
        if (product) ({ product_id, name, photo_id, photo_url } = product);
    }
    current.items.push({ id: null, product_id, name, quantity: 1, note: "", photo_id, photo_url });
    newItemInput().value = "";
    renderItems();
}

async function loadSuggestions() {
    const text = newItemInput().value.trim();
    if (!current || !text) return hideSuggestions();
    try {
        const onList = new Set(current.items.map((i) => i.name.toLowerCase()));
        const found = (await api(
            `/api/shopping/suggestions?store=${encodeURIComponent(current.store)}&q=${encodeURIComponent(text)}&list_id=${current.id}`,
        )).filter((s) => !onList.has(s.name.toLowerCase()));
        const el = document.getElementById("shop-suggestions");
        if (!found.length) return hideSuggestions();
        el.innerHTML = found.map((s, i) => `
            <button type="button" class="shop-suggestion" data-i="${i}">
                ${s.photo_url ? `<img src="${escapeHtml(s.photo_url)}" alt="">` : '<span class="material-symbols-rounded">shopping_basket</span>'}
                ${escapeHtml(s.name)}
            </button>`).join("");
        el.classList.remove("hidden");
        el.onclick = (e) => {
            const b = e.target.closest("[data-i]");
            if (b) addItem(found[parseInt(b.dataset.i)]);
        };
    } catch (_err) {
        hideSuggestions();
    }
}

function hideSuggestions() {
    document.getElementById("shop-suggestions").classList.add("hidden");
}

async function uploadPhoto(e) {
    const file = e.target.files[0];
    e.target.value = "";
    if (!file || photoTarget === null) return;
    const form = new FormData();
    form.append("store", current.store);
    form.append("file", file);
    try {
        const res = await fetch("/api/shopping/photos", { method: "POST", body: form });
        const body = await res.json();
        if (!res.ok) throw new Error(body.detail || "Uploaden mislukt");
        current.items[photoTarget] = { ...current.items[photoTarget], photo_id: body.id, photo_url: body.url };
        renderItems();
        photoNotice(current.items[photoTarget]);
    } catch (err) {
        showToast(escapeHtml(err.message), "error", 5000);
    }
}

async function saveList() {
    try {
        current = await api(`/api/shopping/lists/${current.id}`, {
            method: "PUT",
            body: JSON.stringify({
                name: document.getElementById("shop-name").value,
                favourite: document.getElementById("shop-favourite").checked,
                items: current.items.map(({ id, product_id, name, quantity, note, photo_id }) => ({
                    id,
                    product_id,
                    name,
                    quantity,
                    note,
                    photo_id,
                })),
            }),
        });
        await loadLists();
        renderEditor();
        showToast("Opgeslagen", "success", 3000);
    } catch (err) {
        showToast(escapeHtml(err.message), "error", 5000);
    }
}

async function copyList() {
    try {
        current = await api(`/api/shopping/lists/${current.id}/copy`, { method: "POST" });
        await loadLists();
        renderEditor();
        showToast("Gekopieerd", "success", 3000);
    } catch (err) {
        showToast(escapeHtml(err.message), "error", 5000);
    }
}

function deleteList() {
    showModal(`
        <h2>Lijst verwijderen?</h2>
        <p>'${escapeHtml(current.name)}' wordt verwijderd.</p>
        <div class="modal-actions">
            <button type="button" class="btn btn-secondary" onclick="hideModal()">Annuleren</button>
            <button type="button" class="btn btn-danger" id="btn-confirm-delete">Verwijderen</button>
        </div>`);
    document.getElementById("btn-confirm-delete").addEventListener("click", async () => {
        try {
            await api(`/api/shopping/lists/${current.id}`, { method: "DELETE" });
            hideModal();
            current = null;
            renderEditor();
            await loadLists();
        } catch (err) {
            hideModal();
            showToast(escapeHtml(err.message), "error", 5000);
        }
    });
}
