/**
 * SP_System - Dashboard Controller (dashboard.js)
 * Live metrics, paginated & searchable SharePoint document catalog,
 * sorting, and version map popover.
 */

(() => {
    // Application State
    const state = {
        siteKey: document.querySelector("[data-site-key]")?.dataset.siteKey || "",
        page: 1,
        pageSize: 10,
        query: "",
        category: "all",
        view: "items",
        sort: "size_desc",
        totalPages: 1,
        totalItems: 0,
        activeBytes: 0,
        versionBytes: 0,
        recycleBytes: 0,
        quotaBytes: 0,
        residualBytes: 0,
        overlapBytes: 0,
        coveragePct: 0,
        libraries: [],
        searchTimer: null
    };

    // DOM Elements Cache
    const el = (id) => document.getElementById(id);

    // Helpers
    const num = (value) => Number(value || 0).toLocaleString("es-PE");

    const bytes = (value) => {
        let n = Number(value || 0), i = 0;
        const units = ["B", "KB", "MB", "GB"];
        while (n >= 1024 && i < 3) {
            n /= 1024;
            i++;
        }
        if (i === 3) {
            return `${n.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })} GB`;
        }
        return `${n.toFixed(i === 0 ? 0 : 1)} ${units[i]}`;
    };

    const escapeHtml = (value) => {
        if (value === null || value === undefined) return "";
        const div = document.createElement("div");
        div.textContent = String(value);
        return div.innerHTML;
    };

    const safeUrl = (value) => {
        try {
            if (!value) return "#";
            const url = new URL(value);
            return ["http:", "https:"].includes(url.protocol) ? escapeHtml(url.href) : "#";
        } catch (_) {
            return "#";
        }
    };

    const formatDate = (isoString) => {
        if (!isoString) return "—";
        try {
            const date = new Date(isoString);
            if (Number.isNaN(date.getTime())) return escapeHtml(isoString);
            return date.toLocaleString("es-PE", {
                year: "numeric",
                month: "2-digit",
                day: "2-digit",
                hour: "2-digit",
                minute: "2-digit"
            });
        } catch (_) {
            return escapeHtml(isoString);
        }
    };

    const getExtClass = (ext) => {
        const clean = (ext || "").toLowerCase().replace(/^\./, "");
        if (["mp4", "mov", "avi", "mkv", "wmv"].includes(clean)) return "video";
        if (["docx", "doc", "odt", "txt"].includes(clean)) return "doc";
        if (["xlsx", "xls", "csv"].includes(clean)) return "sheet";
        if (["pdf"].includes(clean)) return "pdf";
        return "";
    };

    // ==========================================================================
    // Render Functions
    // ==========================================================================

    function renderMetrics(m) {
        if (!m) return;
        state.quotaBytes = Number(m.quota_bytes ?? m.storage_used_bytes ?? 0);
        state.recycleBytes = Number(m.recycle_bin_bytes ?? 0);
        if (el("metricRecycle")) el("metricRecycle").textContent = bytes(state.recycleBytes);

        // 1. Uso total informado
        if (el("metricTotal")) {
            el("metricTotal").textContent = bytes(m.quota_bytes ?? m.storage_used_bytes ?? state.quotaBytes);
        }

        // 2. Contenido activo encontrado
        if (el("metricActive")) {
            state.activeBytes = Number(m.active_bytes || 0);
            el("metricActive").textContent = bytes(state.activeBytes);
        }

        // 3. Historial medido
        if (el("metricVersions")) {
            state.versionBytes = Number(m.version_bytes || 0);
            el("metricVersions").textContent = bytes(state.versionBytes);
        }

        // 4. Diferencia no identificada
        if (el("metricResidual")) {
            state.residualBytes = Number(m.residual_unidentified_bytes ?? Math.max(0, state.quotaBytes - (state.activeBytes + state.versionBytes + state.recycleBytes)));
            el("metricResidual").textContent = bytes(state.residualBytes);
        }

        // 5. Superposición / desfase
        if (el("metricOverlap")) {
            state.overlapBytes = Number(m.possible_overlap_bytes || 0);
            el("metricOverlap").textContent = bytes(state.overlapBytes);
        }

        // 6. Documentos encontrados
        if (el("metricItems")) {
            state.totalItems = Number(m.item_count ?? m.total_files ?? 0);
            el("metricItems").textContent = num(state.totalItems);
        }
        if (el("tabCountItems")) {
            el("tabCountItems").textContent = num(m.item_count ?? m.total_files ?? 0);
        }

        // Cobertura confirmada (Destacada en 1ra posición: activo + historial + papelera)
        if (el("metricCoverage") || el("metricIdentified")) {
            const explained = state.activeBytes + state.versionBytes + state.recycleBytes;
            const quota = state.quotaBytes || 1;
            const covPct = m.coverage_pct !== undefined ? Number(m.coverage_pct) : (explained / quota * 100);
            state.coveragePct = Math.min(100, Math.max(0, covPct));
            if (el("metricCoverage")) {
                el("metricCoverage").textContent = `${state.coveragePct.toFixed(2)}%`;
            }

            const fill = el("coverageBarFill");
            if (fill) fill.style.width = `${state.coveragePct.toFixed(2)}%`;

            // Barra segmentada proporcional y leyenda
            const denom = Math.max(explained, 1);
            if (el("segBarActive")) el("segBarActive").style.width = `${(state.activeBytes / denom * 100).toFixed(2)}%`;
            if (el("segBarVersions")) el("segBarVersions").style.width = `${(state.versionBytes / denom * 100).toFixed(2)}%`;
            if (el("segBarRecycle")) el("segBarRecycle").style.width = `${(state.recycleBytes / denom * 100).toFixed(2)}%`;
            if (el("legendActive")) el("legendActive").textContent = bytes(state.activeBytes);
            if (el("legendVersions")) el("legendVersions").textContent = bytes(state.versionBytes);
            if (el("legendRecycle")) el("legendRecycle").textContent = bytes(state.recycleBytes);

            if (el("metricIdentified")) {
                el("metricIdentified").textContent = bytes(explained);
            }
        }
    }

    function renderSync(sync, site) {
        const resources = sync?.resources || [];
        const catalog = resources.find(r => r.resource_key === "__site__");
        const recycle = resources.find(r => r.resource_key === "__recycle__");
        const age = catalog?.last_success_at ? (Date.now() - Date.parse(catalog.last_success_at)) / 1000 : Infinity;
        const fresh = catalog?.status === "complete" && age < Math.max(120, (sync?.interval_seconds || 10) * 4);
        let label = fresh ? "Catálogo sincronizado" : catalog?.status === "syncing" ? "Sincronizando catálogo…" :
            catalog?.status === "partial" || catalog?.status === "error" ? "Sincronización parcial" : "Pendiente de sincronizar";
        if (el("catalogSyncStatus")) el("catalogSyncStatus").textContent = label +
            (catalog?.last_success_at ? " · Última completa: " + formatDate(catalog.last_success_at) : "");
        if (el("recycleSyncStatus")) el("recycleSyncStatus").textContent =
            "Papelera: " + (recycle?.status === "complete" ? "consultada " + formatDate(recycle.last_success_at) :
            recycle?.status === "error" ? "consulta fallida; mostrando último resultado disponible" :
            recycle?.status === "limited" ? "resultado de Graph beta; ambas etapas aún sin verificar" : "pendiente de consulta completa");
        if (el("syncWarning")) el("syncWarning").textContent = resources.filter(r => r.error)
            .map(r => r.resource_key === "__report__" ? "Reporte M365 no disponible" : r.error).join(" · ");
        if (el("metricSource")) el("metricSource").textContent =
            site?.storage_observed_at ? "Reporte M365: " + site.storage_observed_at + " (no instantáneo)" : "Reporte M365 pendiente";
        if (el("metricOverlapSub")) el("metricOverlapSub").textContent = "Comparación con reporte diferido";
    }

    function renderDocumentsTable(items, pagination) {
        const sizeHeading = document.querySelector("#viewPaneItems thead th:nth-child(4)");
        if (sizeHeading) sizeHeading.textContent = state.category === "recycle_bin" ? "Tamaño en papelera" : "Activo";
        const tbody = el("documentsTableBody");
        if (!tbody) return;

        if (!items || items.length === 0) {
            tbody.innerHTML = `
                <tr>
                    <td colspan="9" class="table-empty-cell">
                        <i class="fa-solid fa-folder-open"></i>
                        No se encontraron documentos que coincidan con la búsqueda.
                    </td>
                </tr>
            `;
            updatePaginationUI({ total: 0, page: 1, pages: 1, start: 0, end: 0 });
            return;
        }

        const SVG_FILE = `<svg class="doc-row-icon" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/></svg>`;
        const SVG_GLOBE = `<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="10"/><line x1="2" y1="12" x2="22" y2="12"/><path d="M12 2a15.3 15.3 0 0 1 4 10 15.3 15.3 0 0 1-4 10 15.3 15.3 0 0 1-4-10 15.3 15.3 0 0 1 4-10z"/></svg>`;
        const SVG_FOLDER = `<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z"/></svg>`;
        const SVG_LAYERS = `<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polygon points="12 2 2 7 12 12 22 7 12 2"/><polyline points="2 17 12 22 22 17"/><polyline points="2 12 12 17 22 12"/></svg>`;

        const rowsHtml = items.map((doc) => {
            const ext = (doc.extension || "").replace(/^\./, "").toUpperCase() || "—";
            const extClass = getExtClass(ext);
            const vCount = Number(doc.version_count || 0);
            const vBytes = Number(doc.version_bytes || 0);
            const versionBadge = doc.category === "recycle_bin" ? "No aplica" : doc.version_status === "pending" ? "Pendiente" : vCount > 0
                ? `<span class="version-badge">${num(vCount)} versiones</span>`
                : `<span class="version-badge none">Sin anteriores</span>`;

            const libraryUrl = safeUrl(doc.library_url);
            const libraryHtml = libraryUrl !== "#"
                ? `<a class="library-link" href="${libraryUrl}" target="_blank" rel="noopener">${escapeHtml(doc.library || "Documentos")}</a>`
                : escapeHtml(doc.library || "Documentos");

            // Format file path
            const rawPath = `${doc.parent_path || doc.library || "/"}/${doc.name}`.replace(/\/+/g, "/");
            const fileAddress = rawPath.startsWith("/") ? rawPath : `/${rawPath}`;

            const spUrl = safeUrl(doc.management_url || doc.web_url);
            const folderUrl = safeUrl(doc.folder_url || doc.library_url || doc.web_url);

            const versionButton = (doc.version_status === "done" || vCount > 0)
                ? `<button type="button" class="version-map-button" data-drive-id="${escapeHtml(doc.drive_id)}" data-item-id="${escapeHtml(doc.item_id)}" title="Ver mapa de versiones">
                    ${SVG_LAYERS} <span>Versiones</span>
                   </button>`
                : "";

            const totalBytes = Number(doc.total_bytes || (Number(doc.active_bytes || 0) + vBytes));
            const impactTooltip = vCount > 0
                ? `title="Impacto total: ${bytes(totalBytes)} (Activo: ${bytes(doc.active_bytes)} + Historial: ${bytes(vBytes)})"`
                : `title="Activo: ${bytes(doc.active_bytes)}"`;

            const historyHtml = doc.category === "recycle_bin"
                ? "—"
                : vBytes > 0
                    ? `<span class="history-val-red">${bytes(vBytes)}</span>`
                    : `<span class="history-val-zero">${bytes(0)}</span>`;

            return `
                <tr id="file-row-${escapeHtml(doc.item_id)}" data-item-id="${escapeHtml(doc.item_id)}" data-bytes="${totalBytes}" ${impactTooltip}>
                    <td>
                        <div class="doc-name-cell">
                            ${SVG_FILE}
                            <strong title="${escapeHtml(doc.name)}">${escapeHtml(doc.name)}</strong>
                        </div>
                    </td>
                    <td>
                        <span class="ext-badge ${extClass}">${escapeHtml(ext)}</span>
                    </td>
                    <td>${libraryHtml}</td>
                    <td class="num" title="Activo: ${bytes(doc.active_bytes)}">${bytes(doc.active_bytes)}</td>
                    <td>${versionBadge}</td>
                    <td class="num" ${impactTooltip}>${historyHtml}</td>
                    <td>${formatDate(doc.last_modified)}</td>
                    <td class="location-cell">
                        <a class="location-path library-link" href="${spUrl}" target="_blank" rel="noopener" title="${escapeHtml(fileAddress)}">
                            ${escapeHtml(fileAddress)}
                        </a>
                    </td>
                    <td>
                        <div class="item-actions">
                            <a class="direct-link btn-row-action" href="${spUrl}" target="_blank" rel="noopener">
                                ${SVG_GLOBE} <span>Ver en SharePoint</span>
                            </a>
                            <a class="direct-link btn-row-action" href="${folderUrl}" target="_blank" rel="noopener">
                                ${SVG_FOLDER} <span>Carpeta</span>
                            </a>
                            ${versionButton}
                        </div>
                    </td>
                </tr>
            `;
        }).join("");

        tbody.innerHTML = rowsHtml;
        updatePaginationUI(pagination);
    }

    function updatePaginationUI(p) {
        if (!p) return;
        state.page = Number(p.page || 1);
        state.totalPages = Number(p.pages || 1);
        state.totalItems = Number(p.total || 0);

        const pageInfo = el("itemsPageInfo");
        if (pageInfo) {
            pageInfo.textContent = p.total
                ? `Mostrando ${num(p.start || 1)} – ${num(p.end || state.pageSize)} de ${num(p.total)} documentos`
                : "0 documentos";
        }

        const pageBadge = el("itemsPageBadge");
        if (pageBadge) {
            pageBadge.textContent = `de ${num(state.totalPages)}`;
        }

        const pageDirectInput = el("pageDirectInput");
        if (pageDirectInput) {
            pageDirectInput.value = state.page;
            pageDirectInput.max = state.totalPages;
        }

        const firstBtn = el("btnFirstPage");
        if (firstBtn) firstBtn.disabled = state.page <= 1;

        const prevBtn = el("btnPreviousPage");
        if (prevBtn) prevBtn.disabled = state.page <= 1;

        const nextBtn = el("btnNextPage");
        if (nextBtn) nextBtn.disabled = state.page >= state.totalPages;

        const lastBtn = el("btnLastPage");
        if (lastBtn) lastBtn.disabled = state.page >= state.totalPages;

        renderPaginationNumbers();
    }

    function renderPaginationNumbers() {
        const container = el("paginationPages");
        if (!container) return;

        const P = state.page;
        const T = state.totalPages;

        if (T <= 1) {
            container.innerHTML = `<button type="button" class="pagination-btn pagination-page-btn active" data-page="1">1</button>`;
            return;
        }

        const pagesToShow = new Set();

        if (T <= 9) {
            for (let i = 1; i <= T; i++) pagesToShow.add(i);
        } else {
            // Primeras 3 páginas
            pagesToShow.add(1);
            pagesToShow.add(2);
            pagesToShow.add(3);

            // Ventana alrededor de la página actual
            if (P - 1 >= 1) pagesToShow.add(P - 1);
            pagesToShow.add(P);
            if (P + 1 <= T) pagesToShow.add(P + 1);

            // Si está muy cerca del inicio (ej. P <= 4), incluir 4
            if (P <= 4 && 4 <= T) pagesToShow.add(4);

            // Si está muy cerca del final (ej. P >= T - 3), incluir T - 3
            if (P >= T - 3 && T - 3 >= 1) pagesToShow.add(T - 3);

            // Últimas 3 páginas
            if (T - 2 >= 1) pagesToShow.add(T - 2);
            if (T - 1 >= 1) pagesToShow.add(T - 1);
            pagesToShow.add(T);
        }

        const sorted = Array.from(pagesToShow).sort((a, b) => a - b);

        let html = "";
        let prev = 0;

        for (const pg of sorted) {
            if (prev !== 0 && pg - prev > 1) {
                html += `<span class="pagination-ellipsis" aria-hidden="true">…</span>`;
            }

            const isActive = pg === P;
            const btnClass = `pagination-btn pagination-page-btn ${isActive ? "active" : ""}`.trim();
            const btnLabel = num(pg);
            const btnTitle = `Página ${num(pg)}`;

            html += `<button type="button" class="${btnClass}" data-page="${pg}" title="${btnTitle}" ${isActive ? 'aria-current="page"' : ""}>${btnLabel}</button>`;
            prev = pg;
        }

        container.innerHTML = html;
    }

    // ==========================================================================
    // ==========================================================================
    // Libraries View Renderer
    // ==========================================================================

    function renderLibrariesTable(libs) {
        const tbody = el("librariesTableBody");
        if (!tbody) return;

        if (!libs || libs.length === 0) {
            tbody.innerHTML = `
                <tr>
                    <td colspan="9" class="table-empty-cell">
                        <i class="fa-solid fa-folder-open"></i>
                        No se encontraron bibliotecas asociadas al sitio.
                    </td>
                </tr>
            `;
            return;
        }

        tbody.innerHTML = libs.map(lib => {
            const isVisible = lib.category === "visible";
            const catBadge = isVisible
                ? `<span class="modal-chip active" style="font-size: 10px; padding: 3px 8px;"><i class="fa-solid fa-circle-check"></i> Visible</span>`
                : `<span class="modal-chip purple" style="font-size: 10px; padding: 3px 8px;"><i class="fa-solid fa-eye-slash"></i> Oculto / sistema</span>`;

            return `
                <tr>
                    <td>
                        <strong>${escapeHtml(lib.name)}</strong>
                    </td>
                    <td>Calidad - TI</td>
                    <td>${catBadge}</td>
                    <td>
                        <span class="modal-chip active" style="font-size: 10px; padding: 3px 8px;">
                            ${escapeHtml(lib.status || "completo")}
                        </span>
                    </td>
                    <td class="num">${num(lib.item_count)}</td>
                    <td class="num">${bytes(lib.active_bytes)}</td>
                    <td class="num">${bytes(lib.version_bytes)}</td>
                    <td class="num" style="font-weight: 700; color: #93c5fd;">${bytes(lib.total_bytes)}</td>
                    <td>
                        <a class="direct-link" href="${safeUrl(lib.web_url)}" target="_blank" rel="noopener">
                            <i class="fa-solid fa-arrow-up-right-from-square"></i> Abrir biblioteca
                        </a>
                    </td>
                </tr>
            `;
        }).join("");
    }

    // ==========================================================================
    // Data Fetching
    // ==========================================================================

    let requestSequence = 0;
    let refreshTimer;
    async function loadSiteData(isManual = false) {
        const sequence = ++requestSequence;
        const tbody = el("documentsTableBody");
        if (tbody && !tbody.querySelector(".table-empty-cell")) {
            tbody.style.opacity = "0.6";
        }

        const params = new URLSearchParams({
            site: state.siteKey,
            page: String(state.page),
            page_size: String(state.pageSize),
            sort: state.sort,
            category: state.category
        });

        if (isManual) {
            params.set("refresh", "1");
        }

        if (state.query) {
            params.set("q", state.query);
        }

        try {
            const response = await fetch(`/api/site/data?${params}`, { cache: "no-store" });
            const result = await response.json();
            if (sequence !== requestSequence) return;

            if (tbody) tbody.style.opacity = "1";

            if (result.success && result.data) {
                const data = result.data;
                renderMetrics(data.metrics);
                renderSync(data.sync, data.site);
                if (el("metricLibrariesSub")) el("metricLibrariesSub").textContent = `${data.libraries?.length ?? 0} bibliotecas catalogadas`;
                renderDocumentsTable(data.items, data.pagination);

                // Render dynamic category counters
                if (data.category_counts) {
                    const c = data.category_counts;
                    if (el("countAll")) el("countAll").textContent = num(c.all);
                    if (el("countVisible")) el("countVisible").textContent = num(c.visible);
                    if (el("countVersions")) el("countVersions").textContent = num(c.versions);
                    if (el("countHidden")) el("countHidden").textContent = num(c.system_hidden);
                    if (el("countPreservation")) el("countPreservation").textContent = num(c.preservation_hold);
                    if (el("countRecycle")) el("countRecycle").textContent = num(c.recycle_bin);
                }

                // Render libraries view
                if (data.libraries) {
                    state.libraries = data.libraries;
                    renderLibrariesTable(data.libraries);
                }

                // Update result metadata
                if (el("resultMeta")) {
                    if (state.view === "libraries") {
                        el("resultMeta").textContent = `${data.libraries ? data.libraries.length : 0} bibliotecas encontradas`;
                    } else {
                        el("resultMeta").textContent = `${num(data.pagination ? data.pagination.total : 0)} documentos encontrados`;
                    }
                }

                // Update Export URL
                if (el("btnExport")) {
                    const expParams = new URLSearchParams({
                        view: state.view,
                        category: state.category,
                        site: state.siteKey
                    });
                    if (state.query) expParams.set("q", state.query);
                    el("btnExport").href = `/api/site/export?${expParams}`;
                }

                if (data.site) {
                    if (el("siteTitle")) el("siteTitle").textContent = data.site.name || "Calidad - TI";
                    if (el("portalWebUrl")) el("portalWebUrl").href = safeUrl(data.site.url);
                    if (el("lastUpdated") && data.site.storage_observed_at) {
                        el("lastUpdated").innerHTML = `<i class="fa-regular fa-clock"></i> Reporte M365: ${escapeHtml(data.site.storage_observed_at)}`;
                    }
                }
            } else {
                if (tbody) {
                    tbody.innerHTML = `
                        <tr>
                            <td colspan="9" class="table-empty-cell">
                                <i class="fa-solid fa-circle-exclamation"></i>
                                ${escapeHtml(result.error || "No se pudo cargar el catálogo de documentos.")}
                            </td>
                        </tr>
                    `;
                }
            }
        } catch (err) {
            console.error("Error cargando datos del portal:", err);
            if (tbody) {
                tbody.style.opacity = "1";
                tbody.innerHTML = `
                    <tr>
                        <td colspan="9" class="table-empty-cell">
                            <i class="fa-solid fa-triangle-exclamation"></i>
                            Sin conexión con el servidor. Reintentando en breve…
                        </td>
                    </tr>
                `;
            }
        }
    }

    // ==========================================================================
    // Version Map Popover Modal
    // ==========================================================================

    async function openVersionMap(driveId, itemId) {
        const modal = el("versionMapModal");
        const tbody = el("versionMapBody");
        if (!modal || !tbody) return;

        tbody.innerHTML = `
            <tr>
                <td colspan="6" class="table-empty-cell">
                    <i class="fa-solid fa-circle-notch fa-spin"></i> Cargando historial de versiones…
                </td>
            </tr>
        `;
        modal.classList.remove("hidden");
        document.body.style.overflow = "hidden";

        try {
            const params = new URLSearchParams({ drive_id: driveId, item_id: itemId });
            const response = await fetch(`/api/site/version-map?${params}`, { cache: "no-store" });
            const result = await response.json();

            if (!result.success || !result.data) {
                tbody.innerHTML = `<tr><td colspan="6" class="table-empty-cell">${escapeHtml(result.error || "No se pudieron obtener las versiones.")}</td></tr>`;
                return;
            }

            const data = result.data;
            const file = data.file || {};
            const summary = data.summary || {};

            if (el("versionMapTitle")) {
                el("versionMapTitle").innerHTML = `<i class="fa-solid fa-layer-group"></i> ${escapeHtml(file.name || "Mapa de versiones")}`;
            }
            if (el("versionMapLocation")) {
                el("versionMapLocation").textContent = `${file.parent_path || file.library || "/"}/${file.name || ""}`.replace(/\/+/g, "/");
            }
            if (el("versionFolderUrl")) {
                el("versionFolderUrl").href = safeUrl(file.management_url || file.web_url);
            }

            if (el("versionsMapped")) el("versionsMapped").textContent = num(summary.mapped || 0);
            if (el("versionsKeep")) el("versionsKeep").textContent = num(summary.kept || 0);
            if (el("versionsDelete")) el("versionsDelete").textContent = num(summary.delete_candidates || 0);
            if (el("versionsBytes")) el("versionsBytes").textContent = bytes(summary.delete_candidate_bytes || 0);

            const versions = data.versions || [];
            if (versions.length === 0) {
                tbody.innerHTML = `<tr><td colspan="6" class="table-empty-cell">El archivo no registra versiones anteriores medidas.</td></tr>`;
                return;
            }

            tbody.innerHTML = versions.map((v) => `
                <tr>
                    <td><code>${escapeHtml(v.version_id)}</code></td>
                    <td>${v.is_current ? '<strong style="color:#38bdf8;">Actual</strong>' : `Anterior #${v.version_order}`}</td>
                    <td class="num">${bytes(v.size_bytes)}</td>
                    <td>${formatDate(v.last_modified)}</td>
                    <td>${escapeHtml(v.modified_by || "—")}</td>
                    <td class="${v.delete_candidate ? 'recommend-delete' : 'recommend-keep'}">
                        ${v.delete_candidate ? '<i class="fa-solid fa-trash-arrow-up"></i> Candidata futura' : '<i class="fa-solid fa-check"></i> Conservar'}
                    </td>
                </tr>
            `).join("");

            // Si se detectó que se borraron versiones en SharePoint, refrescar la tabla y las métricas
            if (summary.versions_changed) {
                loadSiteData(false);
            }

        } catch (err) {
            console.error("Error al cargar mapa de versiones:", err);
            tbody.innerHTML = `<tr><td colspan="6" class="table-empty-cell">Error de conexión al cargar versiones.</td></tr>`;
        }
    }

    function closeVersionMap() {
        const modal = el("versionMapModal");
        if (modal) {
            modal.classList.add("hidden");
            document.body.style.overflow = "";
        }
    }

    // ==========================================================================
    // Version Pruning & Simulation Handlers (Hexagonal Architecture)
    // ==========================================================================

    // ==========================================================================
    // Version Pruning & Real Mode Handlers (Hexagonal Architecture)
    // ==========================================================================

    function getSiteKey() {
        return state.siteKey || document.querySelector("[data-site-key]")?.dataset.siteKey || "default";
    }

    function getSavedPruningMode() {
        const key = getSiteKey();
        try {
            return localStorage.getItem(`sp_pruning_mode_${encodeURIComponent(key)}`) 
                || localStorage.getItem(`sp_pruning_mode_${key}`) 
                || null;
        } catch (_) {
            return null;
        }
    }

    function savePruningMode(mode) {
        const key = getSiteKey();
        if (!key) return;
        try {
            localStorage.setItem(`sp_pruning_mode_${encodeURIComponent(key)}`, mode);
            localStorage.setItem(`sp_pruning_mode_${key}`, mode);
        } catch (_) {}
    }

    function getSavedPruningLimit() {
        const key = getSiteKey();
        try {
            return localStorage.getItem(`sp_pruning_limit_${encodeURIComponent(key)}`) 
                || localStorage.getItem(`sp_pruning_limit_${key}`) 
                || null;
        } catch (_) {
            return null;
        }
    }

    function savePruningLimit(limit) {
        const key = getSiteKey();
        if (!key) return;
        try {
            localStorage.setItem(`sp_pruning_limit_${encodeURIComponent(key)}`, limit);
            localStorage.setItem(`sp_pruning_limit_${key}`, limit);
        } catch (_) {}
    }

    function applyPruningModeUI(isSimulation, saveToStorage = true) {
        const badge = el("heroPruningBadge");
        const toggleLabel = el("pruningToggleLabel");
        const btnPruning = el("btnSimulatePruning");
        const btnIcon = el("btnPruningIcon");
        const btnLabel = el("btnPruningLabel");
        const widget = el("heroPruningWidget");
        const switchEl = el("pruningModeSwitch");

        if (switchEl) switchEl.checked = isSimulation;

        if (isSimulation) {
            if (badge) {
                badge.className = "hero-pruning-badge";
                badge.innerHTML = `<i class="fa-solid fa-shield-halved"></i> Modo Simulación Seguro`;
                badge.title = "Modo seguro activo: cero borrados destructivos en SharePoint";
            }
            if (toggleLabel) {
                toggleLabel.className = "pruning-toggle-label";
                toggleLabel.textContent = "Simulación";
            }
            if (btnPruning) {
                btnPruning.classList.remove("btn-hero-prune-real");
                btnPruning.title = "Simular limpieza de versiones para este portal";
            }
            if (btnIcon) btnIcon.className = "fa-solid fa-calculator";
            if (btnLabel) btnLabel.textContent = "Simular Limpieza";
            if (widget) widget.classList.remove("is-real-mode");
        } else {
            if (badge) {
                badge.className = "hero-pruning-badge badge-mode-real";
                badge.innerHTML = `<i class="fa-solid fa-triangle-exclamation"></i> Modo Real (SharePoint)`;
                badge.title = "Atención: La limpieza eliminará versiones permanentemente en SharePoint";
            }
            if (toggleLabel) {
                toggleLabel.className = "pruning-toggle-label label-real";
                toggleLabel.textContent = "Modo Real";
            }
            if (btnPruning) {
                btnPruning.classList.add("btn-hero-prune-real");
                btnPruning.title = "Limpiar versiones antiguas en SharePoint de forma permanente";
            }
            if (btnIcon) btnIcon.className = "fa-solid fa-bolt";
            if (btnLabel) btnLabel.textContent = "Limpiar Versiones (Real)";
            if (widget) widget.classList.add("is-real-mode");
        }

        if (saveToStorage) {
            savePruningMode(isSimulation ? "simulation" : "real");
        }
    }

    function openConfirmRealModal() {
        const modal = el("confirmRealModeModal");
        if (modal) {
            modal.classList.remove("hidden");
            document.body.style.overflow = "hidden";
        }
    }

    function closeConfirmRealModal() {
        const modal = el("confirmRealModeModal");
        if (modal) {
            modal.classList.add("hidden");
            document.body.style.overflow = "";
        }
    }

    function openPruningModal(isSimulation) {
        const modal = el("pruningModal");
        if (!modal) return;

        // Reset modal state
        if (el("pruningProgressArea")) el("pruningProgressArea").classList.remove("hidden");
        if (el("pruningResultArea")) el("pruningResultArea").classList.add("hidden");
        if (el("pruningCurrentFile")) {
            el("pruningCurrentFile").textContent = isSimulation
                ? "Iniciando análisis concurrente multihilo…"
                : "Conectando a Microsoft Graph para limpieza multihilo…";
        }
        if (el("pruningPercentage")) el("pruningPercentage").textContent = "0%";
        if (el("pruningProgressBarFill")) el("pruningProgressBarFill").style.width = "0%";
        if (el("statPruningFiles")) el("statPruningFiles").textContent = "0 / 0";
        if (el("statPruningVersions")) el("statPruningVersions").textContent = "0";
        if (el("statPruningGb")) el("statPruningGb").textContent = "0.0000 GB";

        const lblVersions = el("statPruningVersionsLabel");
        if (lblVersions) lblVersions.textContent = isSimulation ? "Versiones a depurar" : "Versiones eliminadas";
        const lblGb = el("statPruningGbLabel");
        if (lblGb) lblGb.textContent = isSimulation ? "GB que se liberarán" : "GB liberados en SharePoint";

        if (el("pruningModalTitle")) {
            el("pruningModalTitle").textContent = isSimulation
                ? "Simulación de Limpieza de Versiones"
                : "Limpieza Real de Versiones en SharePoint";
        }
        if (el("pruningModalSubtitle")) {
            const siteTitle = (el("siteTitle") ? el("siteTitle").textContent : state.siteKey) || "este portal";
            el("pruningModalSubtitle").textContent = isSimulation
                ? `Analizando versiones en ${siteTitle}…`
                : `Eliminando versiones históricas en ${siteTitle} vía Microsoft Graph…`;
        }
        if (el("pruningSecurityFootnote")) {
            el("pruningSecurityFootnote").innerHTML = isSimulation
                ? `<i class="fa-solid fa-shield-halved"></i> Modo Simulación Seguro: ninguna versión ha sido eliminada de SharePoint.`
                : `<i class="fa-solid fa-triangle-exclamation" style="color:#ef4444;"></i> Modo Real Activo: Versiones históricas eliminadas permanentemente en M365.`;
        }

        modal.classList.remove("hidden");
        document.body.style.overflow = "hidden";
    }

    function closePruningModal() {
        const modal = el("pruningModal");
        if (modal) {
            modal.classList.add("hidden");
            document.body.style.overflow = "";
        }
    }

    async function handlePruningExecution() {
        const switchEl = el("pruningModeSwitch");
        const isSimulation = switchEl ? switchEl.checked : true;
        const btnPruning = el("btnSimulatePruning");
        const keepInput = el("keepVersionsInput");
        let limit = 10;
        if (keepInput) {
            limit = parseInt(keepInput.value, 10);
            if (isNaN(limit) || limit < 1) limit = 10;
            if (limit > 100) limit = 100;
            keepInput.value = limit;
            savePruningLimit(limit);
        }

        if (btnPruning) {
            btnPruning.disabled = true;
            btnPruning.innerHTML = isSimulation
                ? `<i class="fa-solid fa-spinner fa-spin"></i> <span>Simulando…</span>`
                : `<i class="fa-solid fa-spinner fa-spin"></i> <span>Limpiando en SharePoint…</span>`;
        }

        openPruningModal(isSimulation);

        let activeJobId = null;
        let pollTimer = null;

        const stopPolling = () => {
            if (pollTimer) {
                clearInterval(pollTimer);
                pollTimer = null;
            }
        };

        try {
            const endpoint = isSimulation ? "/api/pruning/simulate" : "/api/pruning/execute";
            const resp = await fetch(endpoint, {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({
                    site_key: state.siteKey,
                    keep_last_n: limit,
                    max_workers: 4,
                    async: true
                })
            });

            const result = await resp.json();

            if (!result.success) {
                if (el("pruningCurrentFile")) {
                    el("pruningCurrentFile").textContent = result.error || "Error al procesar la limpieza.";
                }
                return;
            }

            // Manejo de trabajo asíncrono con polling dinámico en tiempo real
            if (result.job_id) {
                activeJobId = result.job_id;

                await new Promise((resolve) => {
                    pollTimer = setInterval(async () => {
                        try {
                            const statusResp = await fetch(`/api/pruning/status?job_id=${activeJobId}&site=${encodeURIComponent(state.siteKey)}`, { cache: "no-store" });
                            const statusData = await statusResp.json();
                            if (statusData.success && statusData.job) {
                                const job = statusData.job;
                                const pct = job.percentage || 0;

                                if (el("pruningPercentage")) el("pruningPercentage").textContent = `${pct}%`;
                                if (el("pruningProgressBarFill")) el("pruningProgressBarFill").style.width = `${pct}%`;

                                if (el("statPruningFiles")) {
                                    el("statPruningFiles").textContent = `${num(job.processed_files || 0)} de ${num(job.total_files || 0)}`;
                                }
                                if (el("statPruningVersions")) {
                                    el("statPruningVersions").textContent = num(job.total_versions_pruned || 0);
                                }
                                if (el("statPruningGb")) {
                                    el("statPruningGb").textContent = `${(job.total_gb_freed || 0).toFixed(4)} GB`;
                                }

                                if (el("pruningCurrentFile")) {
                                    const actionText = isSimulation ? "Evaluando catálogo" : "Eliminando en Graph";
                                    const curr = job.current_file_name ? `: ${job.current_file_name}` : "…";
                                    el("pruningCurrentFile").textContent = `${actionText} (${num(job.processed_files || 0)}/${num(job.total_files || 0)})${curr}`;
                                }

                                if (job.status === "completed" || job.status === "error") {
                                    stopPolling();

                                    if (job.status === "error") {
                                        if (el("pruningCurrentFile")) {
                                            el("pruningCurrentFile").textContent = job.message || "Error al procesar la limpieza.";
                                        }
                                        if (el("pruningResultArea")) {
                                            el("pruningResultArea").classList.remove("hidden");
                                        }
                                        if (el("pruningResultTitle")) {
                                            el("pruningResultTitle").textContent = "Error en el Proceso";
                                        }
                                        if (el("pruningResultMessage")) {
                                            el("pruningResultMessage").textContent = job.message || "Ocurrió un error inesperado al procesar las versiones.";
                                        }
                                        if (el("pruningResultIcon")) {
                                            el("pruningResultIcon").innerHTML = `<i class="fa-solid fa-circle-exclamation" style="color:#ef4444;"></i>`;
                                        }
                                    } else {
                                        if (el("pruningPercentage")) el("pruningPercentage").textContent = "100%";
                                        if (el("pruningProgressBarFill")) el("pruningProgressBarFill").style.width = "100%";
                                        if (el("pruningCurrentFile")) {
                                            el("pruningCurrentFile").textContent = isSimulation
                                                ? "Simulación completada con éxito"
                                                : "Limpieza real finalizada con éxito en SharePoint";
                                        }

                                        if (el("pruningResultArea")) {
                                            el("pruningResultArea").classList.remove("hidden");
                                        }
                                        if (el("pruningResultTitle")) {
                                            el("pruningResultTitle").textContent = isSimulation
                                                ? "Resultado de la Simulación"
                                                : "Resultado de la Limpieza Real en SharePoint";
                                        }
                                        if (el("pruningResultMessage")) {
                                            el("pruningResultMessage").textContent = job.message || "Proceso finalizado.";
                                        }
                                        if (el("pruningResultMeta")) {
                                            const actionLabel = isSimulation ? "Simulación" : "Ejecución Real en SharePoint";
                                            el("pruningResultMeta").innerHTML = `<i class="fa-solid fa-clock"></i> Modo: <strong>${actionLabel}</strong> | Conservadas: última activa + ${limit} anteriores.`;
                                        }
                                        if (el("pruningResultIcon")) {
                                            el("pruningResultIcon").innerHTML = `<i class="fa-solid fa-circle-check"></i>`;
                                        }

                                        if (!isSimulation) {
                                            loadSiteData(false);
                                        }
                                    }

                                    resolve();
                                }
                            }
                        } catch (pollErr) {
                            console.warn("Fallo temporal de polling de poda:", pollErr);
                        }
                    }, 350);
                });
            } else if (result.data) {
                // Fallback sincrónico directo
                const data = result.data;
                if (el("pruningPercentage")) el("pruningPercentage").textContent = "100%";
                if (el("pruningProgressBarFill")) el("pruningProgressBarFill").style.width = "100%";
                if (el("pruningCurrentFile")) {
                    el("pruningCurrentFile").textContent = isSimulation
                        ? "Simulación completada con éxito"
                        : "Limpieza real finalizada con éxito en SharePoint";
                }
                if (el("statPruningFiles")) el("statPruningFiles").textContent = `${num(data.total_files_affected)} de ${num(data.total_files_analyzed)}`;
                if (el("statPruningVersions")) el("statPruningVersions").textContent = num(data.total_versions_pruned);
                if (el("statPruningGb")) el("statPruningGb").textContent = `${(data.total_gb_freed || 0).toFixed(4)} GB`;
                if (el("pruningResultArea")) el("pruningResultArea").classList.remove("hidden");
                if (el("pruningResultTitle")) {
                    el("pruningResultTitle").textContent = isSimulation
                        ? "Resultado de la Simulación"
                        : "Resultado de la Limpieza Real en SharePoint";
                }
                if (el("pruningResultMessage")) el("pruningResultMessage").textContent = data.message;
                if (el("pruningResultMeta")) {
                    const actionLabel = isSimulation ? "Simulación" : "Ejecución Real en SharePoint";
                    el("pruningResultMeta").innerHTML = `<i class="fa-solid fa-clock"></i> Modo: <strong>${actionLabel}</strong> | Conservadas: última activa + ${limit} anteriores.`;
                }
                if (!isSimulation) {
                    loadSiteData(false);
                }
            }

        } catch (err) {
            stopPolling();
            console.error("Error en proceso de poda:", err);
            if (el("pruningCurrentFile")) {
                el("pruningCurrentFile").textContent = "Fallo de conexión al procesar la poda.";
            }
        } finally {
            stopPolling();
            if (btnPruning) {
                btnPruning.disabled = false;
                applyPruningModeUI(isSimulation, false);
            }
        }
    }

    // ==========================================================================
    // Reactive API for SSE Updates
    // ==========================================================================

    window.dashboardAPI = {
        removeDocumentRow: (itemId) => {
            // Repeated events must not subtract totals twice.
            el(`file-row-${itemId}`)?.classList.add("row-deleting");
            window.dashboardAPI.refresh();
        },

        updateMetrics: (m) => {
            renderMetrics(m);
        },

        updatePagination: (p) => {
            updatePaginationUI(p);
        },

        getState: () => ({ ...state }),

        refresh: () => {
            if (refreshTimer) return;
            refreshTimer = setTimeout(() => { refreshTimer = null; loadSiteData(); }, 400);
        },
        siteKey: () => state.siteKey
    };

    // ==========================================================================
    // Event Listeners
    // ==========================================================================

    document.addEventListener("DOMContentLoaded", () => {
        // Search Input (Debounced 300ms)
        const searchInput = el("searchInput");
        if (searchInput) {
            searchInput.addEventListener("input", (e) => {
                clearTimeout(state.searchTimer);
                state.searchTimer = setTimeout(() => {
                    state.query = e.target.value.trim();
                    state.page = 1;
                    loadSiteData();
                }, 300);
            });
        }

        // Sort Selector
        const sortFilter = el("sortFilter");
        if (sortFilter) {
            sortFilter.addEventListener("change", (e) => {
                state.sort = e.target.value;
                state.page = 1;
                loadSiteData();
            });
        }

        // Page Size Selector
        const pageSizeSelect = el("pageSizeSelect");
        if (pageSizeSelect) {
            pageSizeSelect.addEventListener("change", (e) => {
                state.pageSize = Number(e.target.value) || 10;
                state.page = 1;
                loadSiteData();
            });
        }

        // Refresh Button
        const btnRefresh = el("btnRefresh");
        if (btnRefresh) {
            btnRefresh.addEventListener("click", () => {
                const icon = btnRefresh.querySelector("i");
                if (icon) icon.classList.add("fa-spin");
                loadSiteData(true).finally(() => {
                    setTimeout(() => {
                        if (icon) icon.classList.remove("fa-spin");
                    }, 500);
                });
            });
        }

        // Pagination Navigation Buttons
        const firstBtn = el("btnFirstPage");
        if (firstBtn) {
            firstBtn.addEventListener("click", () => {
                if (state.page > 1) {
                    state.page = 1;
                    loadSiteData();
                }
            });
        }

        const prevBtn = el("btnPreviousPage");
        if (prevBtn) {
            prevBtn.addEventListener("click", () => {
                if (state.page > 1) {
                    state.page--;
                    loadSiteData();
                }
            });
        }

        const nextBtn = el("btnNextPage");
        if (nextBtn) {
            nextBtn.addEventListener("click", () => {
                if (state.page < state.totalPages) {
                    state.page++;
                    loadSiteData();
                }
            });
        }

        const lastBtn = el("btnLastPage");
        if (lastBtn) {
            lastBtn.addEventListener("click", () => {
                if (state.page < state.totalPages) {
                    state.page = state.totalPages;
                    loadSiteData();
                }
            });
        }

        // Delegated clicks on dynamic page buttons (First 3, window, Midpoint, Last 3)
        const paginationPages = el("paginationPages");
        if (paginationPages) {
            paginationPages.addEventListener("click", (e) => {
                const btn = e.target.closest(".pagination-page-btn");
                if (!btn) return;
                const targetPage = Number(btn.dataset.page);
                if (targetPage && targetPage !== state.page && targetPage >= 1 && targetPage <= state.totalPages) {
                    state.page = targetPage;
                    loadSiteData();
                }
            });
        }

        // Direct Page Jump Input (Enter or Change)
        const pageDirectInput = el("pageDirectInput");
        if (pageDirectInput) {
            const executeJump = () => {
                const rawVal = parseInt(pageDirectInput.value, 10);
                if (isNaN(rawVal)) {
                    pageDirectInput.value = state.page;
                    return;
                }
                let targetPage = rawVal;
                if (targetPage < 1) targetPage = 1;
                if (targetPage > state.totalPages) targetPage = state.totalPages;
                if (targetPage !== state.page) {
                    state.page = targetPage;
                    loadSiteData();
                } else {
                    pageDirectInput.value = state.page;
                }
            };

            pageDirectInput.addEventListener("keydown", (e) => {
                if (e.key === "Enter") {
                    e.preventDefault();
                    executeJump();
                }
            });

            pageDirectInput.addEventListener("change", () => {
                executeJump();
            });
        }

        // Category Filter Buttons (SysAlm Filter Tabs)
        document.querySelectorAll(".category-btn").forEach(btn => {
            btn.addEventListener("click", () => {
                document.querySelectorAll(".category-btn").forEach(b => b.classList.remove("active"));
                btn.classList.add("active");
                state.category = btn.dataset.category || "all";
                state.page = 1;
                loadSiteData();
            });
        });

        // View Sub-tabs (Documentos encontrados vs Bibliotecas)
        const tabItems = el("tabViewItems");
        const tabLibs = el("tabViewLibraries");
        const paneItems = el("viewPaneItems");
        const paneLibs = el("viewPaneLibraries");

        if (tabItems && tabLibs && paneItems && paneLibs) {
            tabItems.addEventListener("click", () => {
                tabItems.classList.add("active");
                tabLibs.classList.remove("active");
                paneItems.style.display = "block";
                paneLibs.style.display = "none";
                state.view = "items";
                if (el("resultMeta")) el("resultMeta").textContent = `${num(state.totalItems)} documentos encontrados`;
                if (el("btnExport")) {
                    const expParams = new URLSearchParams({ view: "items", category: state.category, site: state.siteKey });
                    if (state.query) expParams.set("q", state.query);
                    el("btnExport").href = `/api/site/export?${expParams}`;
                }
            });

            tabLibs.addEventListener("click", () => {
                tabLibs.classList.add("active");
                tabItems.classList.remove("active");
                paneItems.style.display = "none";
                paneLibs.style.display = "block";
                state.view = "libraries";
                if (el("resultMeta")) el("resultMeta").textContent = `${state.libraries.length} bibliotecas encontradas`;
                if (el("btnExport")) {
                    const expParams = new URLSearchParams({ view: "libraries", category: state.category, site: state.siteKey });
                    if (state.query) expParams.set("q", state.query);
                    el("btnExport").href = `/api/site/export?${expParams}`;
                }
            });
        }

        // Delegate Version Map button clicks
        document.addEventListener("click", (e) => {
            const btn = e.target.closest(".version-map-button");
            if (btn) {
                const driveId = btn.dataset.driveId;
                const itemId = btn.dataset.itemId;
                if (driveId && itemId) {
                    openVersionMap(driveId, itemId);
                }
            }
        });

        // Version Map Modal Close Handlers
        const btnCloseMap = el("btnCloseVersionMap");
        if (btnCloseMap) btnCloseMap.addEventListener("click", closeVersionMap);

        const versionMapModal = el("versionMapModal");
        if (versionMapModal) {
            versionMapModal.addEventListener("click", (e) => {
                if (e.target === versionMapModal) closeVersionMap();
            });
        }

        document.addEventListener("keydown", (e) => {
            if (e.key === "Escape" && versionMapModal && !versionMapModal.classList.contains("hidden")) {
                closeVersionMap();
            }
        });

        // Optimization & Version Pruning Handlers
        if (!state.siteKey) {
            state.siteKey = document.querySelector("[data-site-key]")?.dataset.siteKey || "";
        }

        const keepInput = el("keepVersionsInput");
        const savedLimit = getSavedPruningLimit();
        if (savedLimit && keepInput) {
            const parsedLimit = parseInt(savedLimit, 10);
            if (!isNaN(parsedLimit) && parsedLimit >= 1 && parsedLimit <= 100) {
                keepInput.value = parsedLimit;
            }
        }
        if (keepInput) {
            const clampAndSave = (val) => {
                let limit = parseInt(val, 10);
                if (isNaN(limit) || limit < 1) limit = 1;
                if (limit > 100) limit = 100;
                keepInput.value = limit;
                savePruningLimit(limit);
            };
            keepInput.addEventListener("change", () => clampAndSave(keepInput.value));
            el("btnKeepDec")?.addEventListener("click", () => clampAndSave((parseInt(keepInput.value, 10) || 1) - 1));
            el("btnKeepInc")?.addEventListener("click", () => clampAndSave((parseInt(keepInput.value, 10) || 1) + 1));
        }

        const switchPruningMode = el("pruningModeSwitch");
        if (switchPruningMode) {
            // Restore saved mode without triggering confirmation modal on page reload
            const savedMode = getSavedPruningMode();
            if (savedMode === "real") {
                applyPruningModeUI(false, false);
            } else {
                applyPruningModeUI(true, false);
            }

            switchPruningMode.addEventListener("change", () => {
                if (!switchPruningMode.checked) {
                    // El usuario intenta apagar el modo de simulación -> Revertir visualmente y exigir 2da confirmación
                    switchPruningMode.checked = true;
                    openConfirmRealModal();
                } else {
                    // Volver a Simulación -> Seguro e inmediato
                    applyPruningModeUI(true);
                }
            });
        }

        // 2nd Confirmation Modal Handlers
        const btnCancelReal = el("btnCancelRealMode");
        if (btnCancelReal) {
            btnCancelReal.addEventListener("click", () => {
                closeConfirmRealModal();
                applyPruningModeUI(true);
            });
        }

        const btnCloseConfirmReal = el("btnCloseConfirmRealModal");
        if (btnCloseConfirmReal) {
            btnCloseConfirmReal.addEventListener("click", () => {
                closeConfirmRealModal();
                applyPruningModeUI(true);
            });
        }

        const btnConfirmReal = el("btnConfirmRealMode");
        if (btnConfirmReal) {
            btnConfirmReal.addEventListener("click", () => {
                closeConfirmRealModal();
                applyPruningModeUI(false); // Confirma e ingresa a Modo Real
            });
        }

        const confirmRealModal = el("confirmRealModeModal");
        if (confirmRealModal) {
            confirmRealModal.addEventListener("click", (e) => {
                if (e.target === confirmRealModal) {
                    closeConfirmRealModal();
                    applyPruningModeUI(true);
                }
            });
        }

        document.addEventListener("keydown", (e) => {
            if (e.key === "Escape" && confirmRealModal && !confirmRealModal.classList.contains("hidden")) {
                closeConfirmRealModal();
                applyPruningModeUI(true);
            }
        });

        const btnSimulatePruning = el("btnSimulatePruning");
        if (btnSimulatePruning) {
            btnSimulatePruning.addEventListener("click", handlePruningExecution);
        }

        const btnClosePruning = el("btnClosePruningModal");
        if (btnClosePruning) {
            btnClosePruning.addEventListener("click", closePruningModal);
        }

        const btnOkPruning = el("btnOkPruning");
        if (btnOkPruning) {
            btnOkPruning.addEventListener("click", closePruningModal);
        }

        const pruningModal = el("pruningModal");
        if (pruningModal) {
            pruningModal.addEventListener("click", (e) => {
                if (e.target === pruningModal) closePruningModal();
            });
        }

        document.addEventListener("keydown", (e) => {
            if (e.key === "Escape" && pruningModal && !pruningModal.classList.contains("hidden")) {
                closePruningModal();
            }
        });

        // Programación automática del sitio & Historial (Opción 3 Híbrido)
        const DAY_NAMES = { "0": "Lun", "1": "Mar", "2": "Mié", "3": "Jue", "4": "Vie", "5": "Sáb", "6": "Dom" };
        const userRole = document.querySelector("[data-user-role]")?.dataset.userRole || "operator";

        async function loadSiteAutoSchedule() {
            const chipText = el("siteAutoScheduleText");
            const chip = el("siteAutoScheduleChip");
            try {
                const res = await fetch(`/api/pruning/schedule?site=${encodeURIComponent(state.siteKey)}`, { cache: "no-store" });
                const data = await res.json();
                if (!data.success || !data.schedule) return;
                const sc = data.schedule;
                const daysStr = (sc.days_of_week || "4").split(",").map(d => DAY_NAMES[d.trim()] || d).join(",");
                if (chipText) {
                    if (sc.enabled) {
                        const mLabel = sc.mode === "real" ? "Real" : "Simulación";
                        chipText.textContent = `Auto: ${daysStr} ${sc.run_time} · ${sc.keep_last_n} vers. (${mLabel})`;
                        if (chip) chip.classList.add("active");
                    } else {
                        chipText.textContent = "Auto: Sin programar";
                        if (chip) chip.classList.remove("active");
                    }
                }
                const detailsEl = el("siteScheduleDetails");
                if (detailsEl) {
                    detailsEl.innerHTML = sc.enabled
                        ? `<strong>Limpieza Automática Activa:</strong> ${escapeHtml(daysStr)} a las <strong>${escapeHtml(sc.run_time)}</strong> · Conservar últimas <strong>${sc.keep_last_n}</strong> versiones · Modo: <strong>${sc.mode === "real" ? "Real (SharePoint)" : "Simulación"}</strong>`
                        : `<strong>Limpieza Automática Pausada:</strong> Configurada para ${escapeHtml(daysStr)} ${escapeHtml(sc.run_time)} (conservar ${sc.keep_last_n} vers.). Un Superadministrador puede activarla en Panel Admin.`;
                }
                const editWrap = el("siteScheduleAdminEditWrap");
                const keepSchedInput = el("siteScheduleKeepInput");
                if (editWrap && keepSchedInput) {
                    const canEdit = (userRole === "superadmin") || (userRole === "admin" && sc.allow_site_admin_edit !== 0);
                    if (canEdit) {
                        editWrap.classList.remove("hidden");
                        editWrap.style.display = "flex";
                        keepSchedInput.min = userRole === "admin" ? (sc.min_keep_versions || 3) : 1;
                        keepSchedInput.value = sc.keep_last_n || 10;
                    } else {
                        editWrap.classList.add("hidden");
                    }
                }
            } catch (err) {
                console.warn("No se pudo cargar programación automática del sitio:", err);
            }
        }

        async function loadSitePruningLogs() {
            const tbody = el("siteLogsTableBody");
            const itemsSection = el("siteLogItemsSection");
            if (itemsSection) itemsSection.classList.add("hidden");
            if (!tbody) return;
            tbody.innerHTML = `<tr><td colspan="8">Cargando historial…</td></tr>`;
            try {
                const res = await fetch(`/api/pruning/logs?site=${encodeURIComponent(state.siteKey)}&limit=20`, { cache: "no-store" });
                const data = await res.json();
                const logs = data.logs || [];
                if (!logs.length) {
                    tbody.innerHTML = `<tr><td colspan="8" style="text-align:center; color:var(--text-muted);">Sin ejecuciones registradas para este sitio.</td></tr>`;
                    return;
                }
                tbody.innerHTML = logs.map(l => `
                    <tr>
                        <td><small>${escapeHtml(l.started_at)}</small></td>
                        <td>${l.trigger_type === "scheduled" ? "Automático" : "Manual"}</td>
                        <td>${l.mode === "real" ? "Real" : "Simulación"}</td>
                        <td>${Number(l.keep_last_n || 0)}</td>
                        <td>${Number(l.total_files_affected || 0)}/${Number(l.total_files_analyzed || 0)}</td>
                        <td><strong>${Number(l.total_versions_pruned || 0)}</strong></td>
                        <td>${Number(l.total_gb_freed || 0).toFixed(4)}</td>
                        <td><button type="button" class="btn-site-log-items" data-job="${escapeHtml(l.job_id)}" style="padding:4px 8px; border-radius:4px; border:1px solid var(--border-line); background:var(--surface-input); color:var(--blue-text); cursor:pointer;">Ver</button></td>
                    </tr>
                `).join("");
                tbody.querySelectorAll(".btn-site-log-items").forEach(btn => {
                    btn.addEventListener("click", async () => {
                        const jobId = btn.dataset.job;
                        const itemsBody = el("siteLogItemsBody");
                        if (!itemsSection || !itemsBody) return;
                        itemsSection.classList.remove("hidden");
                        el("siteLogItemsHeading").textContent = `Registros procesados (${jobId})`;
                        itemsBody.innerHTML = `<tr><td colspan="4">Cargando…</td></tr>`;
                        const r = await fetch(`/api/pruning/logs/${encodeURIComponent(jobId)}/items?limit=150`, { cache: "no-store" });
                        const d = await r.json();
                        const items = d.items || [];
                        if (!items.length) {
                            itemsBody.innerHTML = `<tr><td colspan="4" style="text-align:center; color:var(--text-muted);">Sin versiones depuradas en esta ejecución.</td></tr>`;
                            return;
                        }
                        itemsBody.innerHTML = items.map(it => `
                            <tr>
                                <td>${escapeHtml(it.file_name)}</td>
                                <td><code>${escapeHtml(it.version_id)}</code></td>
                                <td>${bytes(it.size_bytes)}</td>
                                <td>${it.action_status === "pruned" ? "Eliminada" : it.action_status === "simulated" ? "Simulada" : "Error"}</td>
                            </tr>
                        `).join("");
                    });
                });
            } catch (err) {
                tbody.innerHTML = `<tr><td colspan="8">Error cargando historial.</td></tr>`;
            }
        }

        const siteLogsModal = el("sitePruningLogsModal");
        const closeSiteLogs = () => {
            if (siteLogsModal) {
                siteLogsModal.classList.add("hidden");
                document.body.style.overflow = "";
            }
        };
        el("btnOpenSitePruningLogs")?.addEventListener("click", () => {
            if (siteLogsModal) {
                siteLogsModal.classList.remove("hidden");
                document.body.style.overflow = "hidden";
                loadSiteAutoSchedule();
                loadSitePruningLogs();
            }
        });
        el("btnCloseSiteLogsModal")?.addEventListener("click", closeSiteLogs);
        el("btnOkSiteLogs")?.addEventListener("click", closeSiteLogs);

        el("btnSaveSiteScheduleKeep")?.addEventListener("click", async () => {
            const val = Number(el("siteScheduleKeepInput")?.value || 10);
            const msgEl = el("siteScheduleEditMsg");
            const res = await fetch("/api/pruning/schedule", {
                method: "PUT",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ site_key: state.siteKey, keep_last_n: val })
            });
            const data = await res.json();
            if (msgEl) {
                msgEl.style.color = data.success ? "var(--green-text)" : "var(--red-text)";
                msgEl.textContent = data.success ? `Actualizado a ${data.keep_last_n} versiones.` : (data.error || "Error");
            }
            if (data.success) loadSiteAutoSchedule();
        });

        // Recover lost events, reconnects and commits from other local processes.
        setInterval(() => { if (!document.hidden) window.dashboardAPI.refresh(); }, 15000);
        document.addEventListener("visibilitychange", () => { if (!document.hidden) window.dashboardAPI.refresh(); });
        loadSiteData();
        loadSiteAutoSchedule();
    });
})();
