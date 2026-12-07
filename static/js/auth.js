/**
 * SP_System - Authentication Script (auth.js)
 * Handles asynchronous login submissions, error feedback, and redirect.
 */

document.addEventListener("DOMContentLoaded", () => {
    const loginForm = document.getElementById("loginForm");
    const emailInput = document.getElementById("email");
    const passwordInput = document.getElementById("password");
    const btnSubmit = document.getElementById("btnSubmit");
    const btnText = document.getElementById("btnText");
    const loginError = document.getElementById("loginError");
    const errorMessage = document.getElementById("errorMessage");

    if (!loginForm) return;

    function showError(message) {
        if (loginError && errorMessage) {
            errorMessage.textContent = message || "Error al autenticar credenciales.";
            loginError.classList.remove("hidden");
        }
    }

    function hideError() {
        if (loginError) {
            loginError.classList.add("hidden");
        }
    }

    function setLoading(isLoading) {
        if (!btnSubmit) return;
        if (isLoading) {
            btnSubmit.classList.add("loading");
            btnSubmit.disabled = true;
            if (btnText) btnText.textContent = "Verificando acceso…";
        } else {
            btnSubmit.classList.remove("loading");
            btnSubmit.disabled = false;
            if (btnText) {
                btnText.innerHTML = '<i class="fa-solid fa-right-to-bracket"></i> Ingresar al Sistema';
            }
        }
    }

    loginForm.addEventListener("submit", async (e) => {
        e.preventDefault();
        hideError();

        const email = (emailInput?.value || "").trim();
        const password = passwordInput?.value || "";

        if (!email || !password) {
            showError("Por favor ingrese su correo electrónico institucional y contraseña.");
            return;
        }

        setLoading(true);

        try {
            const response = await fetch("/login", {
                method: "POST",
                headers: {
                    "Content-Type": "application/json",
                    "Accept": "application/json"
                },
                body: JSON.stringify({ email, password })
            });

            const data = await response.json().catch(() => ({}));

            if (response.ok && data.success) {
                // Success redirect
                const destination = data.redirect || "/";
                window.location.href = destination;
            } else {
                setLoading(false);
                const errorMsg = data.error || (response.status === 401 
                    ? "Credenciales incorrectas o usuario inactivo." 
                    : "No se pudo completar el inicio de sesión.");
                showError(errorMsg);
                if (passwordInput) {
                    passwordInput.value = "";
                    passwordInput.focus();
                }
            }
        } catch (err) {
            setLoading(false);
            console.error("Error en petición de login:", err);
            showError("Sin conexión con el servidor. Verifique que SP_System esté en ejecución.");
        }
    });
});
