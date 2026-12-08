// Voice assistant settings (REQ-BE-121): the tab 'Voice assistant' of the AI buddy pages.
document.addEventListener("DOMContentLoaded", async () => {
    const form = document.getElementById("voice-config-form");
    if (!form) return;
    const $ = (id) => document.getElementById(id);
    const enabled = $("voice-enabled");
    const fields = $("voice-settings-fields");
    const state = $("voice-state");
    const clear = { stt: false, tts: false };

    function keyHint(has, hint) {
        return has ? `(ingesteld: ${hint})` : "(niet ingesteld)";
    }

    function providers(select, list, value) {
        select.innerHTML = list.map(p => `<option value="${escapeHtml(p.id)}">${escapeHtml(p.name)}</option>`).join("");
        select.value = value;
    }

    function stateText(cfg) {
        if (cfg.available) return "De voice assistant is beschikbaar.";
        if (!cfg.enabled) return "De voice assistant staat uit.";
        if (!cfg.complete) return "De voice assistant heeft nog een key en regio voor beide diensten nodig.";
        if (!cfg.ai_available) return "De voice assistant werkt pas als de AI buddy aan staat en een key en model heeft.";
        return "";
    }

    function show(cfg) {
        clear.stt = clear.tts = false;
        enabled.checked = cfg.enabled;
        fields.style.display = cfg.enabled ? "" : "none";
        providers($("voice-stt-provider"), cfg.stt_providers, cfg.stt_provider);
        providers($("voice-tts-provider"), cfg.tts_providers, cfg.tts_provider);
        $("voice-stt-key").value = "";
        $("voice-tts-key").value = "";
        $("voice-stt-key-hint").textContent = keyHint(cfg.has_stt_key, cfg.stt_key_hint);
        $("voice-tts-key-hint").textContent = keyHint(cfg.has_tts_key, cfg.tts_key_hint);
        $("voice-stt-region").value = cfg.stt_region;
        $("voice-tts-region").value = cfg.tts_region;
        $("voice-language").value = cfg.language;
        $("voice-voice").value = cfg.voice;
        state.textContent = stateText(cfg);
    }

    enabled.addEventListener("change", () => { fields.style.display = enabled.checked ? "" : "none"; });
    for (const kind of ["stt", "tts"]) {
        $(`btn-clear-${kind}-key`).addEventListener("click", () => {
            clear[kind] = true;
            $(`voice-${kind}-key`).value = "";
            $(`voice-${kind}-key-hint`).textContent = "(wordt verwijderd bij opslaan)";
        });
    }
    $("btn-copy-stt").addEventListener("click", () => {
        $("voice-tts-key").value = $("voice-stt-key").value;
        $("voice-tts-region").value = $("voice-stt-region").value;
        if (!$("voice-stt-key").value) showToast("Vul eerst de key van spraakherkenning opnieuw in", "error", 4000);
    });

    try {
        show(await api("/api/admin/voice/config"));
    } catch (err) {
        showToast("Laden mislukt: " + escapeHtml(err.message), "error");
    }

    form.addEventListener("submit", async (e) => {
        e.preventDefault();
        try {
            const saved = await api("/api/admin/voice/config", {
                method: "PUT",
                body: JSON.stringify({
                    enabled: enabled.checked,
                    stt_provider: $("voice-stt-provider").value,
                    stt_key: $("voice-stt-key").value.trim() || null,
                    clear_stt_key: clear.stt,
                    stt_region: $("voice-stt-region").value,
                    tts_provider: $("voice-tts-provider").value,
                    tts_key: $("voice-tts-key").value.trim() || null,
                    clear_tts_key: clear.tts,
                    tts_region: $("voice-tts-region").value,
                    language: $("voice-language").value,
                    voice: $("voice-voice").value,
                }),
            });
            show(saved);
            showToast(`Instellingen opgeslagen. ${stateText(saved)}`, "success", 4000);
        } catch (err) {
            showToast("Opslaan mislukt: " + escapeHtml(err.message), "error");
        }
    });
});
