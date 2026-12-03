// The upgrades page: the tablet's APK (REQ-BE-050) and the Echo Show's release file (REQ-BE-052).
const uploads = [
    {
        endpoint: "/api/admin/dashboard-upgrade",
        status: "upgrade-status",
        file: "apk-file",
        button: "btn-upload",
        progress: "upload-status",
        none: "Nog geen APK geüpload.",
        pick: "Selecteer eerst een APK-bestand",
    },
    {
        endpoint: "/api/admin/echo-upgrade",
        status: "echo-status",
        file: "echo-file",
        button: "btn-echo-upload",
        progress: "echo-upload-status",
        none: "Nog geen Echo Show-versie geüpload.",
        pick: "Selecteer eerst een releasebestand",
    },
];

document.addEventListener("DOMContentLoaded", async () => {
    for (const u of uploads) {
        document.getElementById(u.button).addEventListener("click", () => onUpload(u));
    }
    await Promise.all(uploads.map(loadInfo));
});

async function loadInfo(u) {
    try {
        renderStatus(u, await api(u.endpoint));
    } catch (err) {
        document.getElementById(u.status).textContent = `Laden mislukt: ${err.message}`;
    }
}

function renderStatus(u, info) {
    const statusEl = document.getElementById(u.status);
    if (!info || !info.version) {
        statusEl.textContent = u.none;
        return;
    }
    const uploadedAt = info.uploaded_at ? formatDateTime(info.uploaded_at) : "onbekend";
    statusEl.innerHTML = "";
    for (const [label, value] of [["Versie", info.version], ["Laatste upload", uploadedAt]]) {
        const row = document.createElement("div");
        row.style.marginTop = "4px";
        const strong = document.createElement("strong");
        strong.textContent = `${label}: `;
        row.append(strong, String(value));
        statusEl.append(row);
    }
}

function formatDateTime(iso) {
    const date = new Date(iso);
    if (Number.isNaN(date.getTime())) return iso;
    return date.toLocaleString("nl-NL", {
        year: "numeric",
        month: "2-digit",
        day: "2-digit",
        hour: "2-digit",
        minute: "2-digit",
    });
}

async function onUpload(u) {
    const fileInput = document.getElementById(u.file);
    const uploadBtn = document.getElementById(u.button);
    const uploadStatus = document.getElementById(u.progress);
    const file = fileInput.files?.[0];

    if (!file) {
        showToast(u.pick, "error");
        return;
    }

    const form = new FormData();
    form.append("file", file);

    uploadBtn.disabled = true;
    uploadStatus.textContent = "Bezig met uploaden…";

    try {
        const res = await fetch(u.endpoint, { method: "POST", body: form });
        if (!res.ok) {
            const err = await res.json().catch(() => ({}));
            throw new Error(err.detail || `Fout: ${res.status}`);
        }
        const info = await res.json();
        renderStatus(u, info);
        fileInput.value = "";
        uploadStatus.textContent = "Upload voltooid";
        showToast(`Versie ${info.version} geüpload`, "success");
    } catch (err) {
        uploadStatus.textContent = "";
        showToast(`Upload mislukt: ${err.message}`, "error");
    } finally {
        uploadBtn.disabled = false;
    }
}
