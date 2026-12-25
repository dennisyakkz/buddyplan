// Task guidance settings (REQ-BE-183 .. 186)
document.addEventListener("DOMContentLoaded", async () => {
    const DAYS = ["maandag", "dinsdag", "woensdag", "donderdag", "vrijdag", "zaterdag", "zondag"];
    const $ = (id) => document.getElementById(id);
    const toast = (m, t = "success") => (typeof showToast === "function" ? showToast(m, t) : alert(m));
    let users = [];
    let blocks = [];

    // --- system-wide -----------------------------------------------------------------------------
    const cfg = await api("/api/admin/guidance-config");
    $("spread").value = cfg.spread;
    $("wait-minutes").value = cfg.wait_minutes;
    $("config-form").addEventListener("submit", async (e) => {
        e.preventDefault();
        try {
            await api("/api/admin/guidance-config", {
                method: "PUT",
                body: JSON.stringify({ spread: $("spread").value, wait_minutes: parseInt($("wait-minutes").value, 10) }),
            });
            toast("Opgeslagen");
        } catch (err) { toast(err.message, "error"); }
    });

    // --- per person --------------------------------------------------------------------------------
    users = await api("/api/admin/users");
    const persons = users.filter(u => u.tasks_enabled);
    $("person").innerHTML = persons.length
        ? persons.map(p => `<option value="${p.id}">${escapeHtml(p.name)}</option>`).join("")
        : '<option value="">Geen gebruikers met takensysteem</option>';
    $("r-day").innerHTML = DAYS.map((d, i) => `<option value="${i}">${d}</option>`).join("");
    $("r-who").innerHTML = users.filter(u => u.can_login).map(u => `<option value="${u.id}">${escapeHtml(u.name)}</option>`).join("");
    const nameOf = (id) => (users.find(u => u.id === id) || { name: "?" }).name;

    function fill(s) {
        if (s.profile_names) {
            $("profile").innerHTML = Object.entries(s.profile_names).map(([k, v]) => `<option value="${k}">${escapeHtml(v)}</option>`).join("");
        }
        $("profile").value = s.profile;
        for (const k of ["now_display", "chooser", "step_mode", "tone", "receivers", "later_times", "later_minutes", "rest_start", "rest_end"]) $(k).value = s[k];
        $("now_auto").value = String(s.now_auto);
        $("show_next").value = String(s.show_next);
        [$("c1").value, $("c2").value, $("c3").value] = s.chain_minutes;
        for (const k of ["channel_dashboard", "channel_phone", "channel_echo"]) $(k).checked = s[k];
    }

    function renderRoster() {
        $("roster-list").innerHTML = blocks.length ? blocks.map((b, i) => `
            <li class="feed-item">
                <div class="feed-info">${DAYS[b.weekday]} ${escapeHtml(b.start_time)} – ${escapeHtml(b.end_time)}: ${escapeHtml(nameOf(b.caregiver_id))}</div>
                <div class="feed-actions"><button class="btn-small r-del" data-i="${i}">✕</button></div>
            </li>`).join("") : '<li class="feed-item"><span class="hint">Geen diensten.</span></li>';
    }

    async function saveRoster() {
        try {
            const r = await api(`/api/admin/users/${$("person").value}/duty-roster`, {
                method: "PUT", body: JSON.stringify({ blocks: blocks.map(({ id, ...b }) => b) }),
            });
            blocks = r.blocks;
            renderRoster();
        } catch (err) { toast(err.message, "error"); }
    }

    async function load() {
        const id = $("person").value;
        if (!id) return;
        fill(await api(`/api/admin/users/${id}/guidance`));
        blocks = (await api(`/api/admin/users/${id}/duty-roster`)).blocks;
        renderRoster();
    }

    $("person").addEventListener("change", load);
    $("profile").addEventListener("change", async () => {
        try {
            fill(await api(`/api/admin/users/${$("person").value}/guidance`, {
                method: "PUT", body: JSON.stringify({ profile: $("profile").value }),
            }));
            toast("Profiel toegepast");
        } catch (err) { toast(err.message, "error"); }
    });
    $("person-form").addEventListener("submit", async (e) => {
        e.preventDefault();
        const body = {
            now_display: $("now_display").value,
            now_auto: $("now_auto").value === "true",
            chooser: $("chooser").value,
            show_next: $("show_next").value === "true",
            step_mode: $("step_mode").value,
            tone: $("tone").value,
            chain_minutes: [$("c1").value, $("c2").value, $("c3").value].map(v => parseInt(v, 10)),
            later_times: parseInt($("later_times").value, 10),
            later_minutes: parseInt($("later_minutes").value, 10),
            rest_start: $("rest_start").value,
            rest_end: $("rest_end").value,
            channel_dashboard: $("channel_dashboard").checked,
            channel_phone: $("channel_phone").checked,
            channel_echo: $("channel_echo").checked,
            receivers: $("receivers").value,
        };
        try {
            fill(await api(`/api/admin/users/${$("person").value}/guidance`, { method: "PUT", body: JSON.stringify(body) }));
            toast("Opgeslagen");
        } catch (err) { toast(err.message, "error"); }
    });
    $("r-add").addEventListener("click", () => {
        blocks.push({
            weekday: parseInt($("r-day").value, 10),
            start_time: $("r-start").value,
            end_time: $("r-end").value,
            caregiver_id: parseInt($("r-who").value, 10),
        });
        saveRoster();
    });
    $("roster-list").addEventListener("click", (e) => {
        const del = e.target.closest(".r-del");
        if (!del) return;
        blocks.splice(parseInt(del.dataset.i, 10), 1);
        saveRoster();
    });
    load();
});
