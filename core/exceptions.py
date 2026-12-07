class SPSystemException(Exception):
    """Excepción base del sistema SP_System."""
    pass

class AuthenticationError(SPSystemException):
    """Error de autenticación o credenciales inválidas."""
    pass

class PermissionDeniedError(SPSystemException):
    """Error de acceso o sitio no autorizado para el usuario."""
    pass

class SiteNotFoundError(SPSystemException):
    """El sitio solicitado no está registrado en el sistema."""
    pass

class GraphAPIError(SPSystemException):
    """Error al comunicarse con Microsoft Graph API."""
    def __init__(self, message: str, status_code: int = 500):
        super().__init__(message)
        self.status_code = status_code
