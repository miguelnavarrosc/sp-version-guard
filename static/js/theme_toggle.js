/**
 * SP_System - Theme Toggle Controller (Dark vs Corporate Light)
 * Permite alternar entre el tema oscuro por defecto y el tema claro corporativo,
 * persistiendo la preferencia en localStorage.
 */

(function () {
    'use strict';

    const STORAGE_KEY = 'sp_system_theme';
    const THEME_DARK = 'dark';
    const THEME_CORPORATE = 'corporate';

    function getCurrentTheme() {
        return localStorage.getItem(STORAGE_KEY) || THEME_DARK;
    }

    function updateToggleButtonUI(theme) {
        const toggleBtn = document.getElementById('themeToggleBtn');
        const toggleLabel = document.getElementById('themeToggleLabel');
        if (!toggleBtn) return;

        const isCorp = theme === THEME_CORPORATE;
        toggleBtn.setAttribute('aria-pressed', isCorp ? 'true' : 'false');
        toggleBtn.setAttribute('data-active-theme', theme);
        toggleBtn.title = isCorp ? 'Cambiar a Tema Oscuro' : 'Cambiar a Tema Corporativo';

        if (toggleLabel) {
            toggleLabel.textContent = isCorp ? 'Tema Claro' : 'Tema Oscuro';
        }
    }

    function applyTheme(theme, save = true) {
        const targetTheme = (theme === THEME_CORPORATE) ? THEME_CORPORATE : THEME_DARK;
        document.documentElement.setAttribute('data-theme', targetTheme);
        if (save) {
            try {
                localStorage.setItem(STORAGE_KEY, targetTheme);
            } catch (e) {
                console.warn('[SP_System Theme] No se pudo guardar en localStorage:', e);
            }
        }
        updateToggleButtonUI(targetTheme);
    }

    function initTheme() {
        const savedTheme = getCurrentTheme();
        applyTheme(savedTheme, false);

        const toggleBtn = document.getElementById('themeToggleBtn');
        if (toggleBtn) {
            toggleBtn.addEventListener('click', function (e) {
                e.preventDefault();
                const current = document.documentElement.getAttribute('data-theme') || THEME_DARK;
                const next = (current === THEME_CORPORATE) ? THEME_DARK : THEME_CORPORATE;
                applyTheme(next, true);
            });
        }
    }

    // Exponer función global por si se requiere invocar programáticamente
    window.spThemeManager = {
        getTheme: getCurrentTheme,
        setTheme: applyTheme,
        toggleTheme: function () {
            const current = document.documentElement.getAttribute('data-theme') || THEME_DARK;
            applyTheme(current === THEME_CORPORATE ? THEME_DARK : THEME_CORPORATE, true);
        }
    };

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', initTheme);
    } else {
        initTheme();
    }
})();
