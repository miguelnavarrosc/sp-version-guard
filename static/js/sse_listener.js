/** Site-scoped events invalidate the authoritative server snapshot. */
(() => {
    let source;
    const setStatus = (text, connected) => {
        const label = document.getElementById("runStatusText");
        if (label) label.textContent = text;
        const badge = document.getElementById("runStatus");
        if (badge) badge.className = "badge status " + (connected ? "live" : "pending");
    };
    document.addEventListener("DOMContentLoaded", () => {
        const site = window.dashboardAPI?.siteKey() || "";
        source = new EventSource("/api/events/stream?" + new URLSearchParams({site}));
        source.addEventListener("connected", () => {
            setStatus("Canal de eventos conectado", true);
            window.dashboardAPI?.refresh();
        });
        for (const type of ["FILE_CREATED", "FILE_UPDATED", "FILE_DELETED",
                            "DELTA_SYNC_STARTED", "DELTA_SYNC_COMPLETED",
                            "RECYCLE_BIN_SYNCED", "STORAGE_RECALCULATED"]) {
            source.addEventListener(type, () => window.dashboardAPI?.refresh());
        }
        source.onerror = () => setStatus("Reconectando eventos…", false);
    });
    window.addEventListener("beforeunload", () => source?.close());
})();
