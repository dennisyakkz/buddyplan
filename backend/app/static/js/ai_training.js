// AI trainen (REQ-BE-145): kept voice turns to process, and processed ones.
document.addEventListener("DOMContentLoaded", () => {
    const list = document.getElementById("training-list");
    const countTodo = document.getElementById("count-todo");
    let tab = "todo";
    let turns = [];
    const open = new Set();

    const esc = (text) => {
        const div = document.createElement("div");
        div.textContent = text ?? "";
        return div.innerHTML;
    };
    const when = (iso) => iso ? new Date(iso).toLocaleString("nl-NL", {
        weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit",
    }) : "";

    function badges(t) {
        const parts = t.reasons.map(r => `<span class="ai-badge ai-badge-empty">${esc(r.label)}</span>`);
        if (t.sample) parts.push('<span class="ai-badge">Steekproef</span>');
        if (t.status === "wrong_call") parts.push('<span class="ai-badge ai-badge-error">Foutieve aanroep</span>');
        return parts.join(" ");
    }

    function audio(t) {
        return t.has_audio
            ? `<audio controls preload="none" src="/api/ai-training/turns/${t.id}/audio"></audio>`
            : '<span class="ai-muted">Opname verwijderd</span>';
    }

    function card(t) {
        const expanded = open.has(t.id);
        const done = t.status !== "open";
        const summary = done && t.status === "processed" && (t.corrected_text || t.meaning)
            ? `<div class="training-summary">${t.corrected_text ? `<div><b>Gezegd:</b> ${esc(t.corrected_text)}</div>` : ""}
                   ${t.meaning ? `<div><b>Bedoeling:</b> ${esc(t.meaning)}</div>` : ""}</div>`
            : "";
        return `
        <div class="training-card${expanded ? " open" : ""}" data-id="${t.id}">
            <div class="training-head">
                <button type="button" class="training-toggle" data-toggle="${t.id}" aria-expanded="${expanded}"
                        title="${expanded ? "Inklappen" : "Openklappen"}">
                    <span class="material-symbols-rounded">${expanded ? "expand_less" : "expand_more"}</span>
                </button>
                <div class="training-meta">
                    <div class="training-when">${esc(when(t.created_at))} · ${esc(t.device)}</div>
                    <div>${badges(t)}</div>
                </div>
                <div class="training-audio">${audio(t)}</div>
                <div class="training-text">${t.transcript ? `“${esc(t.transcript)}”` : '<span class="ai-muted">Niets verstaan</span>'}</div>
            </div>
            ${summary}
            ${expanded ? details(t) : ""}
        </div>`;
    }

    // REQ-BE-153: what speech to text also considered
    function alternatives(t) {
        if (!t.alternatives || t.alternatives.length < 2) return "";
        const items = t.alternatives.map(a => `<li>${esc(a.text)}<span class="confidence">${Math.round((a.confidence || 0) * 100)}%</span></li>`).join("");
        return `<div class="training-alternatives ai-muted"><b>Alternatieven van de spraakherkenning:</b><ol>${items}</ol></div>`;
    }

    function details(t) {
        if (t.status === "wrong_call") {
            return `<div class="training-body"><p class="ai-muted">Gemarkeerd als foutieve aanroep${t.processed_by ? ` door ${esc(t.processed_by)}` : ""}. Deze beurt wordt niet gebruikt.</p></div>`;
        }
        return `
        <div class="training-body">
            ${t.answer ? `<p class="ai-muted"><b>Antwoord van de assistent:</b> ${esc(t.answer)}</p>` : ""}
            ${t.agent_note ? `<p class="ai-muted"><b>Notitie van de assistent:</b> ${esc(t.agent_note)}</p>` : ""}
            ${alternatives(t)}
            <div class="form-group">
                <label for="corrected-${t.id}">Gecorrigeerde spraakherkenning <span class="hint">(wat er echt gezegd werd)</span></label>
                <textarea id="corrected-${t.id}" rows="2" placeholder="${esc(t.transcript)}">${esc(t.corrected_text)}</textarea>
            </div>
            <div class="form-group">
                <label for="meaning-${t.id}">Bedoeling <span class="hint">(wat de spreker bedoelde)</span></label>
                <textarea id="meaning-${t.id}" rows="2">${esc(t.meaning)}</textarea>
            </div>
            <div class="form-actions">
                <button type="button" class="btn btn-primary" data-save="${t.id}">Opslaan</button>
                <button type="button" class="btn btn-danger" data-delete="${t.id}">Verwijderen</button>
                ${t.processed_by ? `<span class="ai-muted">Verwerkt door ${esc(t.processed_by)} op ${esc(when(t.processed_at))}</span>` : ""}
            </div>
        </div>`;
    }

    function render() {
        if (!turns.length) {
            list.innerHTML = `<p class="ai-muted training-empty">${tab === "todo" ? "Niets te verwerken." : "Nog niets verwerkt."}</p>`;
            return;
        }
        list.innerHTML = turns.map(card).join("");
    }

    async function load() {
        try {
            turns = await api(`/api/ai-training/turns?tab=${tab}`);
            if (tab === "todo") countTodo.textContent = turns.length ? `(${turns.length})` : "";
            render();
        } catch (err) {
            list.innerHTML = `<p class="ai-error">Laden mislukt: ${esc(err.message)}</p>`;
        }
    }

    async function refreshCount() {
        try {
            const todo = await api("/api/ai-training/turns?tab=todo");
            countTodo.textContent = todo.length ? `(${todo.length})` : "";
        } catch (_err) {
            // ignore
        }
    }

    async function save(id) {
        try {
            await api(`/api/ai-training/turns/${id}`, {
                method: "PUT",
                body: JSON.stringify({
                    corrected_text: document.getElementById(`corrected-${id}`).value,
                    meaning: document.getElementById(`meaning-${id}`).value,
                }),
            });
            open.delete(id);
            showToast("Opgeslagen", "success", 2000);
            await load();
            if (tab === "done") refreshCount();
        } catch (err) {
            showToast("Opslaan mislukt: " + esc(err.message), "error");
        }
    }

    function askDelete(id) {
        showModal(`
            <h2>Verwijderen</h2>
            <p>Waarom gaan we deze beurt niet gebruiken?</p>
            <div class="training-reasons">
                <label><input type="radio" name="delete-reason" value="wrong_call">
                    <span><b>Foutieve aanroep</b><br><span class="ai-muted">Bijvoorbeeld: het wake word werd per ongeluk gehoord. De opname blijft bewaard onder Verwerkt.</span></span></label>
                <label><input type="radio" name="delete-reason" value="not_relevant">
                    <span><b>Niet relevant</b><br><span class="ai-muted">Bijvoorbeeld: iemand speelde met de assistent. De beurt en de opname worden echt verwijderd.</span></span></label>
            </div>
            <div class="modal-actions">
                <button type="button" class="btn" onclick="hideModal()">Annuleren</button>
                <button type="button" class="btn btn-danger" id="confirm-delete">Verwijderen</button>
            </div>`);
        document.getElementById("confirm-delete").addEventListener("click", async () => {
            const reason = document.querySelector('input[name="delete-reason"]:checked')?.value;
            if (!reason) {
                showToast("Kies een reden", "error", 2500);
                return;
            }
            try {
                await api(`/api/ai-training/turns/${id}/delete`, { method: "POST", body: JSON.stringify({ reason }) });
                hideModal();
                open.delete(id);
                showToast(reason === "wrong_call" ? "Gemarkeerd als foutieve aanroep" : "Verwijderd", "success", 2500);
                await load();
                if (tab === "done") refreshCount();
            } catch (err) {
                showToast("Verwijderen mislukt: " + esc(err.message), "error");
            }
        });
    }

    list.addEventListener("click", (e) => {
        const toggle = e.target.closest("[data-toggle]");
        if (toggle) {
            const id = Number(toggle.dataset.toggle);
            open.has(id) ? open.delete(id) : open.add(id);
            render();
            return;
        }
        const saveBtn = e.target.closest("[data-save]");
        if (saveBtn) return save(Number(saveBtn.dataset.save));
        const del = e.target.closest("[data-delete]");
        if (del) askDelete(Number(del.dataset.delete));
    });

    document.querySelectorAll(".tab-btn").forEach(btn => btn.addEventListener("click", () => {
        tab = btn.dataset.tab;
        document.querySelectorAll(".tab-btn").forEach(b => b.classList.toggle("active", b === btn));
        open.clear();
        load();
    }));

    load();
});
