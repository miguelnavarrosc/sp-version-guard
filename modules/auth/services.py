from flask import session
import logging
from core.auth import verify_user_credentials, get_current_user
from core.exceptions import AuthenticationError

logger = logging.getLogger(__name__)

class AuthService:
    """Servicios de autenticación y gestión de sesiones de usuario."""

    @staticmethod
    def login(email: str, password: str) -> dict:
        """Valida credenciales y establece la sesión del usuario."""
        if not email or not password:
            raise AuthenticationError("El correo y la contraseña son obligatorios.")

        user = verify_user_credentials(email=email, password=password)

        # Establecer sesión en Flask si hay contexto de request activo
        from flask import has_request_context
        if has_request_context():
            session.clear()
            session.permanent = True
            session["user_id"] = user["id"]
            session["email"] = user["email"]
            session["role"] = user["role"]
            session["assigned_site_key"] = user["assigned_site_key"]
            session["full_name"] = user["full_name"]

        logger.info("Sesión iniciada exitosamente para usuario %s (%s)", user["email"], user["role"])
        return user

    @staticmethod
    def logout() -> None:
        """Cierra la sesión del usuario actual."""
        user_email = session.get("email")
        session.clear()
        if user_email:
            logger.info("Sesión cerrada para usuario %s", user_email)

    @staticmethod
    def get_current_user_profile() -> dict | None:
        """Obtiene la información del usuario autenticado."""
        return get_current_user()

auth_service = AuthService()
