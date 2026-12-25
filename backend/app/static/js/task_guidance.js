// Task guidance on the website: step plan, templates, moment, duration, follow-up (REQ-BE-170 .. 181)
// and routines (REQ-BE-175). Uses api(), showModal(), hideModal(), escapeHtml() and the icon catalog.

const MOMENT_LABELS = {
    today: "Vandaag",
    at: "Om <tijd>",
    between: "Tussen <tijd> en <tijd>",
    ready_by: "Klaar om <tijd>",
    after_task: "Na <taak>",
    before_item: "<minuten> minuten voor <afspraak>",
};

function momentSummary(r, title) {
    switch (r.moment_kind) {
        case "at": return `Om ${r.moment_time}`;
        case "between": return `Tussen ${r.moment_time} en ${r.moment_end}`;
        case "ready_by": return `Klaar om ${r.moment_time}`;
        case "after_task": return `Na ${title(r.moment_task_id)}`;
        case "before_item": return `${r.moment_minutes} minuten voor een afspraak`;
        default: return "Vandaag";
    }
}

function guidanceToast(message, type = "success") {
    if (typeof showToast === "function") showToast(message, type);
    else alert(message);
}

function esc(value) {
    return escapeHtml(value == null ? "" : String(value));
}

function momentFieldsHtml(prefix, values, choices, ownTaskId = null) {
    const kind = values.moment_kind || "today";
    const kinds = Object.entries(MOMENT_LABELS).map(([k, label]) =>
        `<option value="${k}" ${k === kind ? "selected" : ""}>${esc(label)}</option>`).join("");
    const tasks = choices.tasks.filter(t => t.id !== ownTaskId).map(t =>
        `<option value="${t.id}" ${t.id === values.moment_task_id ? "selected" : ""}>${esc(t.title)}</option>`).join("");
    const items = choices.agenda_items.map(i =>
        `<option value="${i.id}" ${i.id === values.moment_agenda_item_id ? "selected" : ""}>${esc(i.title)} (${esc(i.start_time)}${i.repeat_type !== "once" ? ", herhalend" : `, ${esc(i.anchor_date)}`})</option>`).join("");
    return `
        <div class="form-group">
            <label>Moment</label>
            <select name="${prefix}moment_kind" class="moment-kind">${kinds}</select>
        </div>
        <div class="form-row moment-part" data-for="at between ready_by">
            <div class="form-group"><label>Tijd</label>
                <input type="time" name="${prefix}moment_time" value="${esc(values.moment_time || "")}"></div>
            <div class="form-group moment-part" data-for="between"><label>Tot</label>
                <input type="time" name="${prefix}moment_end" value="${esc(values.moment_end || "")}"></div>
        </div>
        <div class="form-group moment-part" data-for="after_task">
            <label>Na taak</label>
            <select name="${prefix}moment_task_id"><option value="">Kies een taak</option>${tasks}</select>
        </div>
        <div class="form-row moment-part" data-for="before_item">
            <div class="form-group"><label>Minuten</label>
                <input type="number" min="0" max="720" name="${prefix}moment_minutes" value="${esc(values.moment_minutes ?? 30)}"></div>
            <div class="form-group"><label>Voor afspraak</label>
                <select name="${prefix}moment_agenda_item_id"><option value="">Kies een afspraak</option>${items}</select></div>
        </div>`;
}

function setupMomentToggle(form, prefix = "") {
    const select = form.querySelector(`[name="${prefix}moment_kind"]`);
    const update = () => {
        form.querySelectorAll(".moment-part").forEach(el => {
            el.style.display = el.dataset.for.split(" ").includes(select.value) ? "" : "none";
        });
    };
    select.addEventListener("change", update);
    update();
}

function readMoment(form, prefix = "") {
    const value = (name) => form.querySelector(`[name="${prefix}${name}"]`).value;
    const kind = value("moment_kind");
    const number = (name) => (value(name) === "" ? null : parseInt(value(name), 10));
    return {
        moment_kind: kind,
        moment_time: ["at", "between", "ready_by"].includes(kind) ? value("moment_time") || null : null,
        moment_end: kind === "between" ? value("moment_end") || null : null,
        moment_task_id: kind === "after_task" ? number("moment_task_id") : null,
        moment_agenda_item_id: kind === "before_item" ? number("moment_agenda_item_id") : null,
        moment_minutes: kind === "before_item" ? number("moment_minutes") : null,
    };
}

// --- steps -----------------------------------------------------------------------------------------

function stepRowHtml(step, index, total) {
    const image = step.photo
        ? `<img src="/api/step-photos/${esc(step.photo)}" alt="" style="width:48px;height:48px;object-fit:cover;border-radius:6px">`
        : (step.icon ? iconHtml(step.icon) : "");
    const field = "width:100%;padding:6px 8px;border:1px solid #d1d5db;border-radius:6px;font:inherit";
    return `
        <li class="step-row" data-index="${index}"
            style="display:grid;grid-template-columns:44px 1fr auto;gap:8px 6px;align-items:center;padding:10px;border:1px solid #e5e7eb;border-radius:10px;margin-bottom:8px">
            <div style="grid-row:span 2;align-self:start;text-align:center">${image}<div class="hint">${index + 1}</div></div>
            <input type="text" class="step-text" maxlength="120" style="${field}" value="${esc(step.text)}" placeholder="Wat moet er gebeuren?">
            <div style="display:flex;gap:0">
                <button type="button" class="btn-small step-up" ${index === 0 ? "disabled" : ""} title="Omhoog">↑</button>
                <button type="button" class="btn-small step-down" ${index === total - 1 ? "disabled" : ""} title="Omlaag">↓</button>
                <button type="button" class="btn-small step-remove" title="Verwijderen">✕</button>
            </div>
            <div style="display:flex;flex-wrap:wrap;gap:8px;align-items:center">
                <input type="text" class="step-icon" list="step-icon-list" style="${field};flex:1 1 180px;width:auto" value="${esc(step.photo ? "" : step.icon || "")}"
                    placeholder="Pictogram zoeken" ${step.photo ? "disabled" : ""}>
                <input type="number" class="step-timer" min="5" max="3600" style="${field};width:120px"
                    value="${esc(step.timer_seconds ?? "")}" placeholder="Timer (sec)" title="Timer in seconden: de stap gaat dan vanzelf verder">
                <span style="display:flex;gap:4px">
                    <label class="btn-small" style="cursor:pointer">Foto<input type="file" class="step-photo-input" accept="image/jpeg,image/png" hidden></label>
                    ${step.photo ? '<button type="button" class="btn-small step-photo-remove">Foto weg</button>' : ""}
                </span>
            </div>
        </li>`;
}

function readStepRows(list, steps) {
    list.querySelectorAll(".step-row").forEach(row => {
        const step = steps[parseInt(row.dataset.index, 10)];
        step.text = row.querySelector(".step-text").value;
        const icon = row.querySelector(".step-icon").value.trim();
        step.icon = step.photo ? null : (icon || null);
        const timer = row.querySelector(".step-timer").value;
        step.timer_seconds = timer === "" ? null : parseInt(timer, 10);
    });
}

async function showGuidanceForm(taskId, personId) {
    const [info, templates, choices] = await Promise.all([
        api(`/api/tasks/${taskId}/guidance`),
        api("/api/step-templates"),
        api(`/api/persons/${personId}/guidance-choices`),
        loadIcons(),
    ]);
    const steps = info.steps.map(s => ({ text: s.text, icon: s.icon, photo: s.photo, timer_seconds: s.timer_seconds }));
    const custom = info.followup_minutes || [];
    const templateOptions = templates.map(t => `<option value="${t.id}">${esc(t.name)}${t.builtin ? "" : " (eigen)"}</option>`).join("");
    const iconOptions = ICONS.map(i => `<option value="${esc(i.id)}">${esc(i.label)}</option>`).join("");
    const inRoutine = info.routine_id
        ? '<p class="hint">Deze taak staat in een routine: het moment komt van de routine.</p>' : "";

    showModal(`
        <h2>Begeleiding</h2>
        <form id="guidance-form">
            <datalist id="step-icon-list">${iconOptions}</datalist>
            <div class="settings-section">
                <h3>Stappenplan</h3>
                <ul id="step-list" style="list-style:none;padding:0;margin:0 0 8px"></ul>
                <div class="form-row" style="gap:8px;flex-wrap:wrap">
                    <button type="button" class="btn" id="step-add">+ Stap</button>
                    <select id="template-select"><option value="">Sjabloon kiezen…</option>${templateOptions}</select>
                    <button type="button" class="btn" id="template-apply">Sjabloon gebruiken</button>
                    <button type="button" class="btn" id="template-save">Opslaan als sjabloon</button>
                </div>
                <div class="form-group" style="margin-top:10px">
                    <label>Stapmodus</label>
                    <select name="step_mode">
                        <option value="steps" ${info.step_mode !== "explain" ? "selected" : ""}>Stap voor stap</option>
                        <option value="explain" ${info.step_mode === "explain" ? "selected" : ""}>Alleen uitleg</option>
                    </select>
                </div>
            </div>
            <div class="settings-section">
                <h3>Wanneer</h3>
                ${inRoutine}
                ${momentFieldsHtml("", info, choices, taskId)}
                <div class="form-row">
                    <div class="form-group"><label>Duur in minuten (schatting)</label>
                        <input type="number" name="duration_estimate" min="1" max="600" value="${esc(info.duration_estimate)}"></div>
                    <div class="form-group"><label>Geleerd</label>
                        <div class="hint">${info.duration_learned ? `${info.duration_learned} minuten` : "Nog niet genoeg keer gedaan"}</div></div>
                </div>
                <div style="display:flex;align-items:center;gap:8px;margin:6px 0"><input type="checkbox" name="duration_pinned" style="width:auto" ${info.duration_pinned ? "checked" : ""}><span>Altijd de schatting gebruiken</span></div>
                <div class="form-group">
                    <label>Als het moment voorbij is</label>
                    <select name="missed">
                        <option value="catch_up" ${info.missed !== "lapse" ? "selected" : ""}>Inhalen</option>
                        <option value="lapse" ${info.missed === "lapse" ? "selected" : ""}>Vervalt</option>
                    </select>
                </div>
            </div>
            <div class="settings-section">
                <h3>Opvolging</h3>
                <div style="display:flex;align-items:center;gap:8px;margin:6px 0"><input type="checkbox" name="followup_enabled" style="width:auto" ${info.followup_enabled ? "checked" : ""}><span>Herinneren, 'Lukt het?' vragen en de begeleiding een bericht sturen</span></div>
                <p class="hint">Minuten na 'nu' voor herinnering, 'Lukt het?' en bericht. Leeg: die van het ondersteuningsprofiel.</p>
                <div class="form-row" style="gap:8px">
                    <input type="number" name="f1" min="1" max="240" value="${esc(custom[0] ?? "")}" placeholder="Herinnering">
                    <input type="number" name="f2" min="1" max="240" value="${esc(custom[1] ?? "")}" placeholder="Lukt het?">
                    <input type="number" name="f3" min="1" max="240" value="${esc(custom[2] ?? "")}" placeholder="Bericht">
                </div>
                <div style="display:flex;align-items:center;gap:8px;margin:6px 0"><input type="checkbox" name="quiet_hours" style="width:auto" ${info.quiet_hours ? "checked" : ""}><span>Ook in stille uren (bijvoorbeeld medicijnen of opstaan)</span></div>
            </div>
            <div class="modal-actions">
                <button type="button" class="btn" onclick="hideModal()">Annuleren</button>
                <button type="submit" class="btn btn-primary">Opslaan</button>
            </div>
        </form>
    `);

    const form = document.getElementById("guidance-form");
    const list = document.getElementById("step-list");
    setupMomentToggle(form);

    function render() {
        list.innerHTML = steps.length
            ? steps.map((s, i) => stepRowHtml(s, i, steps.length)).join("")
            : '<li class="hint" style="padding:8px 0">Geen stappen: de taak werkt zoals altijd.</li>';
    }
    render();

    document.getElementById("step-add").addEventListener("click", () => {
        readStepRows(list, steps);
        if (steps.length >= 20) return guidanceToast("Hoogstens 20 stappen", "error");
        steps.push({ text: "", icon: null, photo: null, timer_seconds: null });
        render();
    });

    list.addEventListener("click", (e) => {
        const row = e.target.closest(".step-row");
        if (!row) return;
        readStepRows(list, steps);
        const i = parseInt(row.dataset.index, 10);
        if (e.target.closest(".step-up") && i > 0) [steps[i - 1], steps[i]] = [steps[i], steps[i - 1]];
        else if (e.target.closest(".step-down") && i < steps.length - 1) [steps[i + 1], steps[i]] = [steps[i], steps[i + 1]];
        else if (e.target.closest(".step-remove")) steps.splice(i, 1);
        else if (e.target.closest(".step-photo-remove")) steps[i].photo = null;
        else return;
        render();
    });

    list.addEventListener("change", async (e) => {
        if (!e.target.classList.contains("step-photo-input")) return;
        const file = e.target.files[0];
        if (!file) return;
        readStepRows(list, steps);
        const i = parseInt(e.target.closest(".step-row").dataset.index, 10);
        const body = new FormData();
        body.append("file", file);
        const res = await fetch("/api/step-photos", { method: "POST", body });
        const data = await res.json().catch(() => ({}));
        if (!res.ok) return guidanceToast(data.detail || "Uploaden mislukt", "error");
        steps[i].photo = data.photo;
        steps[i].icon = null;
        render();
    });

    async function saveSteps() {
        readStepRows(list, steps);
        await api(`/api/tasks/${taskId}/steps`, { method: "PUT", body: JSON.stringify({ steps }) });
    }

    document.getElementById("template-apply").addEventListener("click", async () => {
        const id = document.getElementById("template-select").value;
        if (!id) return;
        if (steps.length && !confirm("De huidige stappen worden vervangen. Doorgaan?")) return;
        try {
            const result = await api(`/api/tasks/${taskId}/apply-template/${id}`, { method: "POST" });
            steps.splice(0, steps.length, ...result.steps.map(s => ({ text: s.text, icon: s.icon, photo: s.photo, timer_seconds: s.timer_seconds })));
            render();
        } catch (err) { guidanceToast(err.message, "error"); }
    });

    document.getElementById("template-save").addEventListener("click", async () => {
        const name = prompt("Naam van het sjabloon");
        if (!name) return;
        try {
            await saveSteps();
            await api("/api/step-templates", { method: "POST", body: JSON.stringify({ task_id: taskId, name }) });
            guidanceToast("Sjabloon opgeslagen");
        } catch (err) { guidanceToast(err.message, "error"); }
    });

    form.addEventListener("submit", async (e) => {
        e.preventDefault();
        const minutes = ["f1", "f2", "f3"].map(n => form[n].value);
        const payload = {
            step_mode: form.step_mode.value,
            ...readMoment(form),
            duration_estimate: parseInt(form.duration_estimate.value || "5", 10),
            duration_pinned: form.duration_pinned.checked,
            missed: form.missed.value,
            followup_enabled: form.followup_enabled.checked,
            followup_minutes: minutes.every(m => m !== "") ? minutes.map(m => parseInt(m, 10)) : null,
            quiet_hours: form.quiet_hours.checked,
        };
        try {
            await saveSteps();
            await api(`/api/tasks/${taskId}/guidance`, { method: "PUT", body: JSON.stringify(payload) });
            hideModal();
            guidanceToast("Begeleiding opgeslagen");
        } catch (err) { guidanceToast(err.message, "error"); }
    });
}

// --- routines (REQ-BE-175) ---------------------------------------------------------------------------

async function showRoutines(personId) {
    const [routines, choices] = await Promise.all([
        api(`/api/persons/${personId}/routines`),
        api(`/api/persons/${personId}/guidance-choices`),
    ]);
    const title = (id) => (choices.tasks.find(t => t.id === id) || { title: "?" }).title;
    const rows = routines.length ? routines.map(r => `
        <li class="feed-item">
            <div class="feed-info">
                <div class="feed-title">${esc(r.name)}</div>
                <div class="feed-meta">${esc(momentSummary(r, title))} · ${r.task_ids.map(id => esc(title(id))).join(" → ") || "geen taken"}</div>
            </div>
            <div class="feed-actions">
                <button class="btn-small routine-edit" data-id="${r.id}">✎</button>
                <button class="btn-small routine-delete" data-id="${r.id}">✕</button>
            </div>
        </li>`).join("") : '<li class="feed-item"><span class="hint">Nog geen routines.</span></li>';
    showModal(`
        <h2>Routines</h2>
        <p class="hint">Een routine zet taken achter elkaar: de eerste begint op het moment van de routine, de volgende als de vorige klaar is.</p>
        <ul class="feed-list" id="routine-list">${rows}</ul>
        <div class="modal-actions">
            <button type="button" class="btn" onclick="hideModal()">Sluiten</button>
            <button type="button" class="btn btn-primary" id="routine-new">+ Nieuwe routine</button>
        </div>
    `);
    document.getElementById("routine-new").addEventListener("click", () => showRoutineForm(personId, null, choices));
    document.getElementById("routine-list").addEventListener("click", async (e) => {
        const edit = e.target.closest(".routine-edit");
        const del = e.target.closest(".routine-delete");
        if (edit) showRoutineForm(personId, routines.find(r => r.id === parseInt(edit.dataset.id, 10)), choices);
        if (del && confirm("Routine verwijderen? De taken blijven bestaan.")) {
            await api(`/api/routines/${del.dataset.id}`, { method: "DELETE" });
            showRoutines(personId);
        }
    });
}

function showRoutineForm(personId, routine, choices) {
    const values = routine || { name: "", moment_kind: "at", moment_time: "08:00", task_ids: [] };
    const selected = [...values.task_ids];
    const free = (t) => !t.routine_id || (routine && t.routine_id === routine.id);
    showModal(`
        <h2>${routine ? "Routine bewerken" : "Nieuwe routine"}</h2>
        <form id="routine-form">
            <div class="form-group"><label>Naam</label>
                <input type="text" name="name" maxlength="100" required value="${esc(values.name)}" placeholder="Ochtend"></div>
            ${momentFieldsHtml("", values, choices)}
            <div class="form-group">
                <label>Taken, in volgorde</label>
                <ul class="feed-list" id="routine-tasks"></ul>
                <select id="routine-add"><option value="">Taak toevoegen…</option></select>
            </div>
            <div class="modal-actions">
                <button type="button" class="btn" id="routine-back">Terug</button>
                <button type="submit" class="btn btn-primary">Opslaan</button>
            </div>
        </form>
    `);
    const form = document.getElementById("routine-form");
    setupMomentToggle(form);
    const list = document.getElementById("routine-tasks");
    const add = document.getElementById("routine-add");
    const title = (id) => (choices.tasks.find(t => t.id === id) || { title: "?" }).title;

    function render() {
        list.innerHTML = selected.map((id, i) => `
            <li class="feed-item" data-i="${i}">
                <div class="feed-info">${i + 1}. ${esc(title(id))}</div>
                <div class="feed-actions">
                    <button type="button" class="btn-small r-up" ${i === 0 ? "disabled" : ""}>↑</button>
                    <button type="button" class="btn-small r-down" ${i === selected.length - 1 ? "disabled" : ""}>↓</button>
                    <button type="button" class="btn-small r-remove">✕</button>
                </div>
            </li>`).join("");
        add.innerHTML = '<option value="">Taak toevoegen…</option>' + choices.tasks
            .filter(t => free(t) && !selected.includes(t.id))
            .map(t => `<option value="${t.id}">${esc(t.title)}</option>`).join("");
    }
    render();
    add.addEventListener("change", () => { if (add.value) { selected.push(parseInt(add.value, 10)); render(); } });
    list.addEventListener("click", (e) => {
        const li = e.target.closest("li");
        if (!li) return;
        const i = parseInt(li.dataset.i, 10);
        if (e.target.closest(".r-up") && i > 0) [selected[i - 1], selected[i]] = [selected[i], selected[i - 1]];
        else if (e.target.closest(".r-down") && i < selected.length - 1) [selected[i + 1], selected[i]] = [selected[i], selected[i + 1]];
        else if (e.target.closest(".r-remove")) selected.splice(i, 1);
        else return;
        render();
    });
    document.getElementById("routine-back").addEventListener("click", () => showRoutines(personId));
    form.addEventListener("submit", async (e) => {
        e.preventDefault();
        const payload = { name: form.name.value, ...readMoment(form), task_ids: selected };
        try {
            if (routine) await api(`/api/routines/${routine.id}`, { method: "PUT", body: JSON.stringify(payload) });
            else await api(`/api/persons/${personId}/routines`, { method: "POST", body: JSON.stringify(payload) });
            showRoutines(personId);
        } catch (err) { guidanceToast(err.message, "error"); }
    });
}
