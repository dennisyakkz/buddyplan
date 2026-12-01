// Notification settings (REQ-BE-106) and test notification (REQ-BE-107)
document.addEventListener("DOMContentLoaded", async () => {
    const status = document.getElementById("push-status");
    const testButton = document.getElementById("btn-test-push");
    const deleteButton = document.getElementById("btn-delete-push");
    const form = document.getElementById("push-form");

    function show(cfg) {
        if (cfg.enabled) {
            status.innerHTML = `Meldingen staan aan. Firebase-project <strong>${escapeHtml(cfg.project_id)}</strong>, `
                + `serviceaccount ${escapeHtml(cfg.client_email)}.`;
        } else {
            status.textContent = "Meldingen staan uit: er is nog geen Firebase-project ingesteld.";
        }
        testButton.disabled = !cfg.enabled;
        deleteButton.disabled = !cfg.enabled;
    }

    function readFile(input) {
        const file = input.files[0];
        if (!file) return Promise.reject(new Error("Kies beide bestanden"));
        return file.text();
    }

    try {
        show(await api("/api/admin/push"));
    } catch (err) {
        status.textContent = "Laden mislukt: " + (err.message || err);
    }

    form.addEventListener("submit", async (e) => {
        e.preventDefault();
        try {
            const body = {
                google_services: await readFile(document.getElementById("push-google-services")),
                service_account: await readFile(document.getElementById("push-service-account")),
            };
            show(await api("/api/admin/push", { method: "PUT", body: JSON.stringify(body) }));
            form.reset();
            showToast("Meldingen ingesteld", "success", 4000);
        } catch (err) {
            showToast("Opslaan mislukt: " + escapeHtml(err.message || String(err)), "error", 8000);
        }
    });

    testButton.addEventListener("click", async () => {
        try {
            const result = await api("/api/admin/push/test", { method: "POST" });
            const devices = result.sent === 1 ? "1 apparaat" : `${result.sent} apparaten`;
            showToast(`Testmelding gestuurd naar ${devices}`, "success", 5000);
        } catch (err) {
            showToast(escapeHtml(err.message || String(err)), "error", 8000);
        }
    });

    deleteButton.addEventListener("click", async () => {
        if (!confirm("Firebase-instellingen verwijderen? De app krijgt dan geen meldingen meer.")) return;
        try {
            show(await api("/api/admin/push", { method: "DELETE" }));
            showToast("Meldingen staan uit", "success", 4000);
        } catch (err) {
            showToast("Verwijderen mislukt: " + escapeHtml(err.message || String(err)), "error", 5000);
        }
    });
});
