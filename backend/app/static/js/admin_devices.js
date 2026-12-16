// Linked devices and SSH access to the Echo Shows (REQ-BE-160, REQ-BE-161)
document.addEventListener("DOMContentLoaded", () => {
    const deviceList = document.getElementById("device-list");
    const keyList = document.getElementById("key-list");
    const form = document.getElementById("key-form");

    function typeLabel(type) {
        if (type === "echo") return "Echo Show";
        if (type === "dashboard") return "Dashboard";
        if (type === "mobile") return "Mobiele app";
        return type || "Onbekend";
    }

    function formatTime(iso) {
        if (!iso) return "nooit";
        const date = new Date(iso.endsWith("Z") || iso.includes("+") ? iso : iso + "Z");
        if (Number.isNaN(date.getTime())) return iso;
        return date.toLocaleString("nl-NL", {
            day: "2-digit", month: "2-digit", year: "numeric", hour: "2-digit", minute: "2-digit",
        });
    }

    function renderDevices(devices) {
        if (!devices.length) {
            deviceList.innerHTML = '<li class="feed-item"><span class="hint">Geen gekoppelde apparaten.</span></li>';
            return;
        }
        deviceList.innerHTML = devices.map((d) => {
            const echo = d.echo;
            const ssh = echo ? `
                <div class="feed-actions">
                    <span class="hint">${echo.can_apply ? "Wordt toegepast" : "Apparaat ondersteunt dit nog niet"}</span>
                    <label class="switch" title="SSH-toegang">
                        <input type="checkbox" class="ssh-switch" data-id="${escapeHtml(d.device_id)}"
                            aria-label="SSH-toegang voor ${escapeHtml(d.device_name)}" ${echo.ssh_enabled ? "checked" : ""}>
                        <span class="slider"></span>
                    </label>
                </div>` : "";
            return `
                <li class="feed-item">
                    <div class="feed-info">
                        <div class="feed-title">${escapeHtml(d.device_name)}</div>
                        <div class="feed-meta">
                            ${escapeHtml(typeLabel(d.device_type))} &nbsp;|&nbsp; ${escapeHtml(d.user_name)}
                            &nbsp;|&nbsp; Laatst gezien: ${escapeHtml(formatTime(d.last_used_at))}
                        </div>
                    </div>
                    ${ssh}
                </li>`;
        }).join("");
    }

    function renderKeys(keys) {
        if (!keys.length) {
            keyList.innerHTML = '<li class="feed-item"><span class="hint">Nog geen sleutels.</span></li>';
            return;
        }
        keyList.innerHTML = keys.map((k) => `
            <li class="feed-item">
                <div class="feed-info">
                    <div class="feed-title">${escapeHtml(k.name)}</div>
                    <div class="feed-meta">${escapeHtml(k.key_type)} &nbsp;|&nbsp; <code>${escapeHtml(k.fingerprint)}</code></div>
                </div>
                <div class="feed-actions">
                    <button type="button" class="btn btn-danger btn-small remove-key" data-id="${k.id}"
                        data-name="${escapeHtml(k.name)}">Verwijderen</button>
                </div>
            </li>`).join("");
    }

    async function load() {
        try {
            const data = await api("/api/admin/devices");
            renderDevices(data.devices);
            renderKeys(data.keys);
        } catch (err) {
            deviceList.innerHTML = `<li class="feed-item"><span class="hint">Laden mislukt: ${escapeHtml(err.message || String(err))}</span></li>`;
        }
    }

    deviceList.addEventListener("change", async (e) => {
        const box = e.target.closest(".ssh-switch");
        if (!box) return;
        box.disabled = true;
        try {
            await api(`/api/admin/devices/${encodeURIComponent(box.dataset.id)}/ssh`, {
                method: "PUT", body: JSON.stringify({ enabled: box.checked }),
            });
            showToast(box.checked ? "SSH-toegang aan" : "SSH-toegang uit", "success", 3000);
        } catch (err) {
            box.checked = !box.checked;
            showToast("Opslaan mislukt: " + escapeHtml(err.message || String(err)), "error", 8000);
        } finally {
            box.disabled = false;
        }
    });

    keyList.addEventListener("click", async (e) => {
        const btn = e.target.closest(".remove-key");
        if (!btn) return;
        if (!confirm(`Sleutel '${btn.dataset.name}' verwijderen? Hij geeft dan geen toegang meer tot de Echo Shows.`)) return;
        try {
            await api(`/api/admin/ssh-keys/${btn.dataset.id}`, { method: "DELETE" });
            showToast("Sleutel verwijderd", "success", 3000);
            load();
        } catch (err) {
            showToast("Verwijderen mislukt: " + escapeHtml(err.message || String(err)), "error", 8000);
        }
    });

    form.addEventListener("submit", async (e) => {
        e.preventDefault();
        const file = document.getElementById("key-file").files[0];
        const text = file ? await file.text() : document.getElementById("key-text").value;
        try {
            await api("/api/admin/ssh-keys", {
                method: "POST",
                body: JSON.stringify({ name: document.getElementById("key-name").value, public_key: text }),
            });
            form.reset();
            showToast("Sleutel toegevoegd", "success", 3000);
            load();
        } catch (err) {
            showToast(escapeHtml(err.message || String(err)), "error", 8000);
        }
    });

    load();
});
