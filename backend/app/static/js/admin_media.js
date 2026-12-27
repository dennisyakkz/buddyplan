// Clean up shopping photos (REQ-BE-196): preview, confirm, then delete.
const mb = (bytes) => (bytes / (1024 * 1024)).toLocaleString("nl-NL", { maximumFractionDigits: 1 });

function days() {
    return parseInt(document.getElementById("media-days").value) || 180;
}

async function loadStats() {
    const el = document.getElementById("media-stats");
    try {
        const s = await api(`/api/admin/shopping-photos?days=${days()}`);
        el.textContent = `${s.count} foto's opgeslagen, samen ${mb(s.bytes)} MB.`;
        return s;
    } catch (err) {
        el.textContent = `Laden mislukt: ${err.message}`;
        return null;
    }
}

document.addEventListener("DOMContentLoaded", () => {
    loadStats();
    document.getElementById("btn-cleanup").addEventListener("click", async () => {
        let s;
        try {
            s = await api(`/api/admin/shopping-photos?days=${days()}`);
        } catch (err) {
            showToast(escapeHtml(err.message), "error", 5000);
            return;
        }
        if (!s.unused_count) {
            showToast(`Geen foto's die al ${s.days} dagen niet gebruikt zijn.`, "success", 4000);
            return;
        }
        showModal(`
            <h2>Foto's opschonen?</h2>
            <p>Dit verwijdert ${s.unused_count} foto's (${mb(s.unused_bytes)} MB) die al ${s.days} dagen niet in een lijst gebruikt zijn.</p>
            <div class="modal-actions">
                <button type="button" class="btn btn-secondary" onclick="hideModal()">Annuleren</button>
                <button type="button" class="btn btn-danger" id="btn-confirm-cleanup">Verwijderen</button>
            </div>`);
        document.getElementById("btn-confirm-cleanup").addEventListener("click", async () => {
            try {
                const r = await api("/api/admin/shopping-photos/cleanup", {
                    method: "POST",
                    body: JSON.stringify({ days: s.days }),
                });
                hideModal();
                showToast(`${r.removed} foto's verwijderd (${mb(r.bytes)} MB).`, "success", 5000);
                loadStats();
            } catch (err) {
                hideModal();
                showToast(escapeHtml(err.message), "error", 5000);
            }
        });
    });
});
