"""
Test Suite for Dual Theme Support (Dark vs PUCP Institucional).
Verifica la presencia del interruptor de tema, script anti-FOUC,
tokens CSS institucionales PUCP y preservación 100% funcional.
"""

import unittest
from app import create_app

class TestDualThemeSupport(unittest.TestCase):
    def setUp(self):
        self.app = create_app()
        self.client = self.app.test_client()
        self.user_email = "mnavarroi@calidadpucp.pe"
        self.user_password = "admin123"

    def test_login_page_has_theme_toggle_and_anti_fouc(self):
        resp = self.client.get('/login')
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)

        # Script anti-FOUC en <head>
        self.assertIn("localStorage.getItem('sp_system_theme')", html)
        self.assertIn("document.documentElement.setAttribute('data-theme'", html)

        # Botón interruptor de tema flotante
        self.assertIn('id="themeToggleBtn"', html)
        self.assertIn('class="theme-toggle-btn"', html)

        # Inclusión del script theme_toggle.js
        self.assertIn('theme_toggle.js', html)

    def test_dashboard_page_has_theme_toggle_in_header(self):
        # Iniciar sesión
        login_resp = self.client.post('/login', json={
            'email': self.user_email,
            'password': self.user_password
        })
        self.assertEqual(login_resp.status_code, 200)

        # Cargar dashboard de Calidad TI
        dash_resp = self.client.get('/dashboard/calidad-ti')
        self.assertEqual(dash_resp.status_code, 200)
        html = dash_resp.get_data(as_text=True)

        # Script anti-FOUC
        self.assertIn("localStorage.getItem('sp_system_theme')", html)

        # Botón interruptor en navbar
        self.assertIn('id="themeToggleBtn"', html)
        self.assertIn('id="themeToggleLabel"', html)
        self.assertIn('theme_toggle.js', html)

        # Conservación funcional completa
        self.assertIn('id="metricsStickyWrapper"', html)
        self.assertIn('id="searchInput"', html)
        self.assertIn('id="sortFilter"', html)
        self.assertIn('id="btnFirstPage"', html)
        self.assertIn('id="btnLastPage"', html)

    def test_css_files_contain_pucp_tokens(self):
        # Verificar static/css/base.css
        with open('static/css/base.css', 'r', encoding='utf-8') as f:
            base_css = f.read()
        self.assertIn('[data-theme="pucp"]', base_css)
        self.assertIn('#0c2d5c', base_css)  # Azul PUCP
        self.assertIn('#9b1325', base_css)  # Granate PUCP
        self.assertIn('#e6eaf2', base_css)  # Canvas PUCP
        self.assertIn('.theme-toggle-btn', base_css)

        # Verificar static/css/dashboard.css
        with open('static/css/dashboard.css', 'r', encoding='utf-8') as f:
            dash_css = f.read()
        self.assertIn('[data-theme="pucp"]', dash_css)
        self.assertIn('[data-theme="pucp"] .site-hero', dash_css)
        self.assertIn('[data-theme="pucp"] .metrics-sticky-wrapper', dash_css)
        self.assertIn('[data-theme="pucp"] .metric-card-item', dash_css)
        self.assertIn('[data-theme="pucp"] .documents-table', dash_css)
        self.assertIn('[data-theme="pucp"] .table-footer-pagination', dash_css)

        # Verificar static/css/login.css
        with open('static/css/login.css', 'r', encoding='utf-8') as f:
            login_css = f.read()
        self.assertIn('[data-theme="pucp"]', login_css)
        self.assertIn('[data-theme="pucp"] .login-card', login_css)

    def test_api_functionality_remains_intact(self):
        # Iniciar sesión
        self.client.post('/login', json={
            'email': self.user_email,
            'password': self.user_password
        })
        
        # Test API site metrics
        resp = self.client.get('/api/site/data?page=1&page_size=6&sort=size_desc')
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertTrue(data.get('success'))
        self.assertIn('metrics', data['data'])
        self.assertIn('items', data['data'])
        self.assertIn('pagination', data['data'])
        self.assertEqual(data['data']['pagination']['page'], 1)
        self.assertEqual(data['data']['pagination']['page_size'], 6)

if __name__ == '__main__':
    unittest.main()
