from datetime import datetime, timezone
from werkzeug.security import generate_password_hash
from core.database import db

def seed_marketing_user():
    email = "marketing@calidadpucp.pe"
    password = "marketing123"
    full_name = "Operador Marketing"
    role = "operator"
    assigned_site_key = "https://calidadpucp.sharepoint.com/sites/MarketingCalidad"
    pwd_hash = generate_password_hash(password)
    now = datetime.now(timezone.utc).isoformat()

    with db.session_scope() as conn:
        conn.execute("""
            INSERT INTO users (email, password_hash, full_name, role, assigned_site_key, is_active, created_at)
            VALUES (?, ?, ?, ?, ?, 1, ?)
            ON CONFLICT(email) DO UPDATE SET
                password_hash = excluded.password_hash,
                full_name = excluded.full_name,
                role = excluded.role,
                assigned_site_key = excluded.assigned_site_key,
                is_active = 1
        """, (email, pwd_hash, full_name, role, assigned_site_key, now))
    print(f"Usuario {email} creado/actualizado exitosamente para el sitio {assigned_site_key}.")

if __name__ == "__main__":
    seed_marketing_user()
