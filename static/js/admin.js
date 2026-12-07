/**
 * SP_System - Global Admin Controller (admin.js)
 */
(() => {
    const el = (id) => document.getElementById(id);
    const DAYS = [
        { k: "0", label: "Lun" },
        { k: "1", label: "Mar" },
        { k: "2", label: "Mié" },
        { k: "3", label: "Jue" },
        { k: "4", label: "Vie" },
        { k: "5", label: "Sáb" },
        { k: "6", label: "Dom" }
    ];

    let cachedSites = [];

    function esc(val) {
        const d = document.createElement("div");
        d.textContent = val ?? "";
        return d.innerHTML;
    }

    function fmtBytes(b) {
        const n = Number(b || 0);
        if (n < 1024) return `${n} B`;
        if (n < 1024 ** 2) return `${(n / 1024).toFixed(1)} KB`;
        if (n < 1024 ** 3) return `${(n / (1024 ** 2)).toFixed(2)} MB`;
        return `${(n / (1024 ** 3)).toFixed(4)} GB`;
    }

    function showFeedback(msg, isError = false) {
        const box = el("adminFeedback");
        if (!box) return;
        box.textContent = msg;
        box.className = `admin-feedback show ${isError ? "err" : "ok"}`;
        setTimeout(() => box.classList.remove("show"), 6000);
    }

    async function loadSitesAndSchedules() {
        const res = await fetch("/api/admin/sites", { cache: "no-store" });
        const data = await res.json();
        if (!data.success) return;
        cachedSites = data.sites || [];
        renderSchedules(cachedSites);
        renderSitesTable(cachedSites);
        populateSiteSelects(cachedSites);
    }

    function populateSiteSelects(sites) {
        const userSiteSel = el("newUserSite");
        if (userSiteSel) {
            userSiteSel.innerHTML = sites.map(s => `<option value="${esc(s.site_key)}">${esc(s.name)}</option>`).join("");
        }
        const logsFilter = el("logsSiteFilter");
        if (logsFilter) {
            const current = logsFilter.value || "*";
            logsFilter.innerHTML = `<option value="*">Todos los sitios</option>` +
                sites.map(s => `<option value="${esc(s.site_key)}">${esc(s.name)}</option>`).join("");
            logsFilter.value = current;
        }
    }

    function renderSchedules(sites) {
        const grid = el("schedulesGrid");
        if (!grid) return;
        grid.innerHTML = sites.map((s, idx) => {
            const sc = s.schedule || {};
            const selectedDays = (sc.days_of_week || "4").split(",").map(d => d.trim());
            const allChecked = DAYS.every(d => selectedDays.includes(d.k)) ? "checked" : "";
            const daysHtml = `<label class="day-pill" style="border-color: var(--blue-border); color: var(--blue-text);"><input type="checkbox" class="sched-day-all" ${allChecked}> <strong>Todos</strong></label>` +
                DAYS.map(d => {
                    const checked = selectedDays.includes(d.k) ? "checked" : "";
                    return `<label class="day-pill"><input type="checkbox" class="sched-day" value="${d.k}" ${checked}> ${d.label}</label>`;
                }).join("");

            const modeSim = (sc.mode || "simulation") === "simulation" ? "selected" : "";
            const modeReal = sc.mode === "real" ? "selected" : "";
            const enabledChecked = sc.enabled ? "checked" : "";
            const allowEditChecked = sc.allow_site_admin_edit !== 0 ? "checked" : "";
            const lastInfo = sc.last_run_at
                ? `Última ejecución: <strong>${esc(sc.last_run_at)}</strong> (${esc(sc.last_status || "—")}) — ${esc(sc.last_message || "")}`
                : "Sin ejecuciones programadas registradas aún.";

            return `
            <div class="schedule-card" data-site-key="${esc(s.site_key)}" id="schedCard_${idx}">
                <div class="schedule-card-head">
                    <div>
                        <div class="schedule-card-title">${esc(s.name)}</div>
                        <div class="schedule-card-url">${esc(s.site_key)}</div>
                    </div>
                    <label class="day-pill" style="background: var(--surface-card);">
                        <input type="checkbox" class="sched-enabled" ${enabledChecked}>
                        <strong>Activo</strong>
                    </label>
                </div>

                <div class="schedule-form-row">
                    <div class="form-field">
                        <label>Modo de ejecución</label>
                        <select class="sched-mode">
                            <option value="simulation" ${modeSim}>Simulación (Probar Worker)</option>
                            <option value="real" ${modeReal}>Modo Real (SharePoint)</option>
                        </select>
                    </div>
                    <div class="form-field">
                        <label>Conservar últimas (vers.)</label>
                        <input type="number" class="sched-keep" min="1" max="100" value="${Number(sc.keep_last_n || 10)}">
                    </div>
                    <div class="form-field">
                        <label>Hora (24h)</label>
                        <input type="time" class="sched-time" value="${esc(sc.run_time || "22:00")}">
                    </div>
                </div>

                <div class="form-field">
                    <label>Días de ejecución</label>
                    <div class="days-picker">${daysHtml}</div>
                </div>

                <div class="schedule-form-row">
                    <div class="form-field">
                        <label>Mínimo permitido (sitio)</label>
                        <input type="number" class="sched-min-keep" min="1" max="50" value="${Number(sc.min_keep_versions || 3)}">
                    </div>
                    <div class="form-field" style="justify-content:flex-end;">
                        <label class="day-pill">
                            <input type="checkbox" class="sched-allow-edit" ${allowEditChecked}>
                            Admin del sitio puede ajustar # vers.
                        </label>
                    </div>
                </div>

                <div class="schedule-last-run">${lastInfo}</div>

                <div class="schedule-actions">
                    <button type="button" class="btn-admin-warning btn-run-worker-now">
                        <i class="fa-solid fa-play"></i> Probar Worker Ahora
                    </button>
                    <button type="button" class="btn-admin-primary btn-save-schedule">
                        <i class="fa-solid fa-floppy-disk"></i> Guardar Regla
                    </button>
                </div>
            </div>`;
        }).join("");

        grid.querySelectorAll(".sched-day-all").forEach(allBox => {
            allBox.addEventListener("change", () => {
                const card = allBox.closest(".schedule-card");
                card.querySelectorAll(".sched-day").forEach(dayBox => {
                    dayBox.checked = allBox.checked;
                });
            });
        });

        grid.querySelectorAll(".sched-day").forEach(dayBox => {
            dayBox.addEventListener("change", () => {
                const card = dayBox.closest(".schedule-card");
                const allBox = card.querySelector(".sched-day-all");
                if (allBox) {
                    const dayBoxes = Array.from(card.querySelectorAll(".sched-day"));
                    allBox.checked = dayBoxes.every(b => b.checked);
                }
            });
        });

        grid.querySelectorAll(".btn-save-schedule").forEach(btn => {
            btn.addEventListener("click", async () => {
                const card = btn.closest(".schedule-card");
                const siteKey = card.dataset.siteKey;
                const days = Array.from(card.querySelectorAll(".sched-day:checked")).map(i => i.value);
                const payload = {
                    site_key: siteKey,
                    enabled: card.querySelector(".sched-enabled").checked,
                    mode: card.querySelector(".sched-mode").value,
                    keep_last_n: Number(card.querySelector(".sched-keep").value || 10),
                    run_time: card.querySelector(".sched-time").value || "22:00",
                    days_of_week: days,
                    min_keep_versions: Number(card.querySelector(".sched-min-keep").value || 3),
                    allow_site_admin_edit: card.querySelector(".sched-allow-edit").checked
                };
                const res = await fetch("/api/admin/schedules", {
                    method: "PUT",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify(payload)
                });
                const data = await res.json();
                showFeedback(data.message || data.error, !data.success);
                if (data.success) loadSitesAndSchedules();
            });
        });

        grid.querySelectorAll(".btn-run-worker-now").forEach(btn => {
            btn.addEventListener("click", async () => {
                const card = btn.closest(".schedule-card");
                const siteKey = card.dataset.siteKey;
                btn.disabled = true;
                try {
                    const res = await fetch("/api/admin/schedules/run-now", {
                        method: "POST",
                        headers: { "Content-Type": "application/json" },
                        body: JSON.stringify({ site_key: siteKey })
                    });
                    const data = await res.json();
                    showFeedback(data.message || data.error, !data.success);
                    setTimeout(() => {
                        loadSitesAndSchedules();
                        loadLogs();
                    }, 1500);
                } finally {
                    btn.disabled = false;
                }
            });
        });
    }

    function renderSitesTable(sites) {
        const tbody = el("sitesTableBody");
        if (!tbody) return;
        tbody.innerHTML = sites.map(s => {
            const isActive = s.status === "active";
            const badge = isActive
                ? `<span class="pill pill-green">Activo</span>`
                : `<span class="pill pill-red">Inactivo</span>`;
            const nextStatus = isActive ? "inactive" : "active";
            const btnLabel = isActive ? "Desactivar" : "Activar";
            return `
            <tr>
                <td><strong>${esc(s.name)}</strong></td>
                <td><code>${esc(s.slug || "")}</code></td>
                <td><small>${esc(s.url)}</small></td>
                <td>${Number(s.storage_used_gb ?? s.storage_quota_gb ?? 0).toFixed(2)} GB</td>
                <td>${badge}</td>
                <td style="display:flex; gap:6px; flex-wrap:wrap;">
                    <a href="/dashboard/${esc(s.slug)}" class="btn-admin-secondary" style="text-decoration:none;">Abrir</a>
                    <button type="button" class="btn-admin-secondary btn-toggle-site" data-site="${esc(s.site_key)}" data-next="${nextStatus}">${btnLabel}</button>
                    <button type="button" class="btn-admin-danger-outline btn-delete-site" data-site="${esc(s.site_key)}" data-name="${esc(s.name)}" data-url="${esc(s.url)}">
                        <i class="fa-solid fa-trash"></i> Eliminar
                    </button>
                </td>
            </tr>`;
        }).join("");

        tbody.querySelectorAll(".btn-toggle-site").forEach(btn => {
            btn.addEventListener("click", async () => {
                const res = await fetch("/api/admin/sites/status", {
                    method: "PUT",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify({ site_key: btn.dataset.site, status: btn.dataset.next })
                });
                const data = await res.json();
                showFeedback(data.message || data.error, !data.success);
                if (data.success) loadSitesAndSchedules();
            });
        });

        tbody.querySelectorAll(".btn-delete-site").forEach(btn => {
            btn.addEventListener("click", () => openDeleteSiteModal(btn.dataset.site, btn.dataset.name, btn.dataset.url));
        });
    }

    let pendingDeleteSiteKey = null;

    function openDeleteSiteModal(siteKey, siteName, siteUrl) {
        const modal = el("deleteSiteModal");
        if (!modal) return;
        pendingDeleteSiteKey = siteKey;
        if (el("deleteSiteNameLabel")) el("deleteSiteNameLabel").textContent = siteName || siteKey;
        if (el("deleteSiteUrlLabel")) el("deleteSiteUrlLabel").textContent = siteUrl || siteKey;
        modal.classList.remove("hidden");
    }

    function closeDeleteSiteModal() {
        pendingDeleteSiteKey = null;
        el("deleteSiteModal")?.classList.add("hidden");
    }

    el("btnCancelDeleteSite")?.addEventListener("click", closeDeleteSiteModal);
    el("btnCancelDeleteSiteX")?.addEventListener("click", closeDeleteSiteModal);
    el("deleteSiteModal")?.addEventListener("click", (e) => {
        if (e.target === el("deleteSiteModal")) closeDeleteSiteModal();
    });

    el("btnConfirmDeleteSite")?.addEventListener("click", async () => {
        if (!pendingDeleteSiteKey) return;
        const btn = el("btnConfirmDeleteSite");
        const targetKey = pendingDeleteSiteKey;
        if (btn) btn.disabled = true;
        try {
            const res = await fetch("/api/admin/sites", {
                method: "DELETE",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ site_key: targetKey })
            });
            const data = await res.json();
            showFeedback(data.message || data.error, !data.success);
            closeDeleteSiteModal();
            if (data.success) loadSitesAndSchedules();
        } catch (err) {
            showFeedback("Error al eliminar el sitio.", true);
        } finally {
            if (btn) btn.disabled = false;
        }
    });

    async function loadLogs() {
        const siteFilter = el("logsSiteFilter")?.value || "*";
        const res = await fetch(`/api/pruning/logs?site=${encodeURIComponent(siteFilter)}&limit=50`, { cache: "no-store" });
        const data = await res.json();
        const tbody = el("logsTableBody");
        if (!tbody) return;
        const logs = data.logs || [];
        if (!logs.length) {
            tbody.innerHTML = `<tr><td colspan="10" style="text-align:center; color:var(--text-muted);">No hay ejecuciones registradas aún.</td></tr>`;
            return;
        }
        tbody.innerHTML = logs.map(l => {
            const originPill = l.trigger_type === "scheduled"
                ? `<span class="pill pill-purple"><i class="fa-solid fa-robot"></i> Automático</span>`
                : `<span class="pill pill-blue"><i class="fa-solid fa-hand-pointer"></i> Manual</span>`;
            const modePill = l.mode === "real"
                ? `<span class="pill pill-red">Real</span>`
                : `<span class="pill pill-green">Simulación</span>`;
            const statusPill = l.status === "completed"
                ? `<span class="pill pill-green">Completado</span>`
                : l.status === "error"
                    ? `<span class="pill pill-red">Error</span>`
                    : `<span class="pill pill-amber">En curso</span>`;
            return `
            <tr>
                <td><small>${esc(l.started_at)}</small></td>
                <td><strong>${esc(l.site_name || l.site_key)}</strong><br><small style="color:var(--text-muted);">${esc(l.triggered_by || "")}</small></td>
                <td>${originPill}</td>
                <td>${modePill}</td>
                <td>${Number(l.keep_last_n || 0)}</td>
                <td>${Number(l.total_files_affected || 0)} / ${Number(l.total_files_analyzed || 0)}</td>
                <td><strong>${Number(l.total_versions_pruned || 0)}</strong></td>
                <td>${Number(l.total_gb_freed || 0).toFixed(4)} GB</td>
                <td>${statusPill}</td>
                <td>
                    <button type="button" class="btn-admin-secondary btn-view-items" data-job="${esc(l.job_id)}" data-site="${esc(l.site_name || "")}">
                        <i class="fa-solid fa-magnifying-glass"></i> Ver registros
                    </button>
                </td>
            </tr>`;
        }).join("");

        tbody.querySelectorAll(".btn-view-items").forEach(btn => {
            btn.addEventListener("click", () => openLogItemsModal(btn.dataset.job, btn.dataset.site));
        });
    }

    async function openLogItemsModal(jobId, siteName) {
        const modal = el("logItemsModal");
        if (!modal) return;
        el("logItemsModalTitle").textContent = `Registros procesados — ${siteName} (${jobId})`;
        el("logItemsModalMeta").textContent = "Cargando archivos y versiones…";
        el("logItemsTableBody").innerHTML = "";
        modal.classList.remove("hidden");

        const res = await fetch(`/api/pruning/logs/${encodeURIComponent(jobId)}/items?limit=300`, { cache: "no-store" });
        const data = await res.json();
        const items = data.items || [];
        el("logItemsModalMeta").textContent = `Mostrando ${items.length} registros de versiones afectados en esta ejecución.`;
        if (!items.length) {
            el("logItemsTableBody").innerHTML = `<tr><td colspan="6" style="text-align:center; color:var(--text-muted);">No hubo versiones candidatas a limpiar en esta ejecución.</td></tr>`;
            return;
        }
        el("logItemsTableBody").innerHTML = items.map(it => {
            const actPill = it.action_status === "pruned"
                ? `<span class="pill pill-red">Eliminada</span>`
                : it.action_status === "simulated"
                    ? `<span class="pill pill-blue">Simulada</span>`
                    : `<span class="pill pill-amber">Error</span>`;
            return `
            <tr>
                <td><strong>${esc(it.file_name)}</strong></td>
                <td><small>${esc(it.parent_path || "/")}</small></td>
                <td><code>${esc(it.version_id)}</code></td>
                <td>${fmtBytes(it.size_bytes)}</td>
                <td>${actPill}</td>
                <td><small>${esc(it.logged_at)}</small></td>
            </tr>`;
        }).join("");
    }

    async function loadUsers() {
        const res = await fetch("/api/admin/users", { cache: "no-store" });
        const data = await res.json();
        const tbody = el("usersTableBody");
        if (!tbody) return;
        const users = data.users || [];
        tbody.innerHTML = users.map(u => {
            const activePill = u.is_active
                ? `<span class="pill pill-green">Activo</span>`
                : `<span class="pill pill-red">Inactivo</span>`;
            const rolePill = u.role === "superadmin"
                ? `<span class="pill pill-purple">superadmin</span>`
                : u.role === "admin"
                    ? `<span class="pill pill-blue">admin</span>`
                    : `<span class="pill pill-amber">operator</span>`;
            const nextState = u.is_active ? 0 : 1;
            const toggleTxt = u.is_active ? "Desactivar" : "Activar";
            return `
            <tr>
                <td>${u.id}</td>
                <td><strong>${esc(u.email)}</strong></td>
                <td>${esc(u.full_name)}</td>
                <td>${rolePill}</td>
                <td><small>${esc(u.assigned_site_key)}</small></td>
                <td>${activePill}</td>
                <td>
                    <button type="button" class="btn-admin-secondary btn-toggle-user" data-id="${u.id}" data-active="${nextState}">${toggleTxt}</button>
                </td>
            </tr>`;
        }).join("");

        tbody.querySelectorAll(".btn-toggle-user").forEach(btn => {
            btn.addEventListener("click", async () => {
                const res = await fetch(`/api/admin/users/${btn.dataset.id}`, {
                    method: "PUT",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify({ is_active: Number(btn.dataset.active) })
                });
                const data = await res.json();
                showFeedback(data.message || data.error, !data.success);
                if (data.success) loadUsers();
            });
        });
    }

    async function loadCredentials() {
        try {
            const res = await fetch("/api/admin/credentials", { cache: "no-store" });
            const data = await res.json();
            if (!data.success) return;
            if (el("credTenantId")) el("credTenantId").value = data.tenant_id || "";
            if (el("credClientId")) el("credClientId").value = data.client_id || "";
            if (el("credClientSecret")) el("credClientSecret").value = "";
            const hint = el("credSecretHint");
            if (hint) {
                hint.textContent = data.has_secret
                    ? `Secreto actual guardado: ${data.client_secret_masked} (dejar vacío para conservarlo)`
                    : "Aún no hay Client Secret configurado.";
            }
            const pill = el("credStatusPill");
            if (pill) {
                pill.className = `pill ${data.configured ? "pill-green" : "pill-amber"}`;
                pill.textContent = data.configured ? "Configurada" : "Pendiente";
            }
        } catch (err) {
            console.warn("Error cargando credenciales:", err);
        }
    }

    document.addEventListener("DOMContentLoaded", () => {
        // Tabs
        document.querySelectorAll(".admin-tab-btn").forEach(btn => {
            btn.addEventListener("click", () => {
                document.querySelectorAll(".admin-tab-btn").forEach(b => b.classList.remove("active"));
                document.querySelectorAll(".admin-tab-pane").forEach(p => p.classList.remove("active"));
                btn.classList.add("active");
                const pane = el(`tab-${btn.dataset.tab}`);
                if (pane) pane.classList.add("active");
                if (btn.dataset.tab === "logs") loadLogs();
                if (btn.dataset.tab === "users") loadUsers();
                if (btn.dataset.tab === "credentials") loadCredentials();
            });
        });

        el("formGraphCredentials")?.addEventListener("submit", async (e) => {
            e.preventDefault();
            const payload = {
                tenant_id: el("credTenantId").value.trim(),
                client_id: el("credClientId").value.trim(),
                client_secret: el("credClientSecret").value.trim()
            };
            const res = await fetch("/api/admin/credentials", {
                method: "PUT",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify(payload)
            });
            const data = await res.json();
            showFeedback(data.message || data.error, !data.success);
            if (data.success) loadCredentials();
        });

        el("btnTestGraphCredentials")?.addEventListener("click", async () => {
            const btn = el("btnTestGraphCredentials");
            btn.disabled = true;
            try {
                const res = await fetch("/api/admin/credentials/test", { method: "POST" });
                const data = await res.json();
                showFeedback(data.message || data.error, !data.success);
            } finally {
                btn.disabled = false;
            }
        });

        el("btnReloadSchedules")?.addEventListener("click", loadSitesAndSchedules);
        el("btnReloadLogs")?.addEventListener("click", loadLogs);
        el("logsSiteFilter")?.addEventListener("change", loadLogs);
        el("btnCloseLogItemsModal")?.addEventListener("click", () => el("logItemsModal")?.classList.add("hidden"));

        el("formCreateSite")?.addEventListener("submit", async (e) => {
            e.preventDefault();
            const payload = {
                name: el("newSiteName").value.trim(),
                url: el("newSiteUrl").value.trim(),
                slug: el("newSiteSlug").value.trim(),
                storage_quota_gb: Number(el("newSiteQuota").value || 25),
                site_id: el("newSiteId").value.trim()
            };
            const res = await fetch("/api/admin/sites", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify(payload)
            });
            const data = await res.json();
            showFeedback(data.message || data.error, !data.success);
            if (data.success) {
                e.target.reset();
                loadSitesAndSchedules();
            }
        });

        el("formCreateUser")?.addEventListener("submit", async (e) => {
            e.preventDefault();
            const payload = {
                email: el("newUserEmail").value.trim(),
                full_name: el("newUserName").value.trim(),
                password: el("newUserPass").value,
                role: el("newUserRole").value,
                assigned_site_key: el("newUserSite").value
            };
            const res = await fetch("/api/admin/users", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify(payload)
            });
            const data = await res.json();
            showFeedback(data.message || data.error, !data.success);
            if (data.success) {
                e.target.reset();
                loadUsers();
            }
        });

        loadSitesAndSchedules();
        loadLogs();
    });
})();
