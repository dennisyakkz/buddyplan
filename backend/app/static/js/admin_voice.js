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
        $("voice-extra-words").value = cfg.extra_words || "";
        state.textContent = stateText(cfg);
        loadWordList();
    }

    // REQ-BE-152: the word list as it is now given to speech to text
    async function loadWordList() {
        try {
            const list = await api("/api/admin/voice/word-list");
            $("voice-word-count").textContent = `(${list.count} van hoogstens ${list.max})`;
            $("voice-word-chips").innerHTML = list.words.map(w => `<span class="word-chip">${escapeHtml(w)}</span>`).join("")
                || '<span class="hint">Nog leeg.</span>';
        } catch (err) {
            $("voice-word-count").textContent = "(laden mislukt)";
        }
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
                    extra_words: $("voice-extra-words").value,
                }),
            });
            show(saved);
            showToast(`Instellingen opgeslagen. ${stateText(saved)}`, "success", 4000);
        } catch (err) {
            showToast("Opslaan mislukt: " + escapeHtml(err.message), "error");
        }
    });
});

// Voice data collection (REQ-BE-141)
document.addEventListener("DOMContentLoaded", async () => {
    const form = document.getElementById("voice-data-form");
    if (!form) return;
    const $ = (id) => document.getElementById(id);
    const enabled = $("voice-data-enabled");
    const consentRow = $("voice-data-consent-row");
    const consentBox = $("voice-data-consent-box");
    let current = null;

    function show(cfg) {
        current = cfg;
        enabled.checked = cfg.collect_enabled;
        consentBox.checked = false;
        consentRow.style.display = "none";
        $("voice-data-retention").value = cfg.retention_days;
        $("voice-data-sample").value = cfg.sample_percent;
        $("voice-data-consent").textContent = cfg.consent_at
            ? `Toestemming gegeven door ${cfg.consent_by || "een verwijderde gebruiker"} op ${new Date(cfg.consent_at).toLocaleString("nl-NL")}.`
            : "";
        $("voice-data-count").textContent = `${cfg.kept_turns} bewaarde beurten`;
    }

    enabled.addEventListener("change", () => {
        consentRow.style.display = enabled.checked && !current?.collect_enabled ? "" : "none";
    });

    try {
        show(await api("/api/admin/voice/data"));
    } catch (err) {
        showToast("Laden mislukt: " + escapeHtml(err.message), "error");
    }

    form.addEventListener("submit", async (e) => {
        e.preventDefault();
        try {
            const saved = await api("/api/admin/voice/data", {
                method: "PUT",
                body: JSON.stringify({
                    collect_enabled: enabled.checked,
                    consent: consentBox.checked,
                    retention_days: parseInt($("voice-data-retention").value, 10),
                    sample_percent: parseInt($("voice-data-sample").value, 10),
                }),
            });
            show(saved);
            showToast(saved.collect_enabled ? "Opgeslagen, spraakdata wordt verzameld" : "Opgeslagen, er wordt niets verzameld", "success", 3500);
        } catch (err) {
            showToast("Opslaan mislukt: " + escapeHtml(err.message), "error");
        }
    });

    $("btn-voice-data-delete").addEventListener("click", async () => {
        if (!confirm("Alle bewaarde spraakbeurten en opnames wissen? Ook de verwerkte beurten, en daarmee wat de assistent ervan geleerd heeft.")) return;
        try {
            const result = await api("/api/admin/voice/data", { method: "DELETE" });
            showToast(`${result.deleted} beurten gewist`, "success", 3000);
            show(await api("/api/admin/voice/data"));
        } catch (err) {
            showToast("Wissen mislukt: " + escapeHtml(err.message), "error");
        }
    });
});
