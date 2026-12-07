# SP Version Guard — M365 SharePoint Storage & Version Optimizer

Sistema empresarial para **auditoría en tiempo real, simulación de ahorro y poda automatizada de versiones históricas** en **Microsoft SharePoint Online (M365)** mediante **Microsoft Graph API**.

Diseñado con arquitectura modular/hexagonal en Python (Flask + Waitress + SQLite), cifrado de credenciales en reposo (`Fernet AES-128-CBC + HMAC-SHA256`), sincronización incremental (**Delta Sync + SSE**) y un **Panel de Administración Global** multi-sitio con programación automática.

> **Rol asumido:** **Analista de Sistemas y Automatización Cloud (Microsoft 365)** *(Practicante de Tecnología)* — Auditoría de almacenamiento en tenant M365, diagnóstico de causa raíz, diseño de arquitectura y desarrollo *end-to-end* de la plataforma automatizada en producción.

---

## 🛠️ Stack Tecnológico

| Capa | Tecnologías |
| :--- | :--- |
| **Backend & Servidor** | `Python 3.11+`, `Flask`, `Waitress` (WSGI producción) |
| **Integración Cloud M365** | `Microsoft Graph API`, `MSAL / OAuth 2.0`, `Microsoft Entra ID (Azure AD)` |
| **Persistencia & Tiempo Real** | `SQLite` (modo WAL concurrente), `Server-Sent Events (SSE)`, `Delta Sync` |
| **Seguridad & Criptografía** | `Cryptography (Fernet AES-128-CBC + HMAC-SHA256)`, `RBAC`, Primer Arranque Atómico (`/setup`) |
| **Frontend** | `HTML5`, `CSS3` (Responsive Grid/Flexbox), `JavaScript (Vanilla ES6+)` |
| **Testing & Automatización** | `pytest`, `Scheduler Worker` propio, scripts `.bat` |

---

## 1. El Problema Real y Diagnóstico

Durante mi etapa como **Practicante de Tecnología**, el entorno organizacional de **Microsoft 365** utilizaba SharePoint Online como gestor documental compartido entre múltiples áreas. El sistema alcanzó el **100% de la cuota del tenant (`1.57 TB / 1.57 TB`)**, disparando una alerta crítica de Microsoft de pasar **todo el tenant a modo de solo lectura** (lo que habría bloqueado la creación y edición de documentos en toda la organización).

![Alerta crítica de cuota saturada en Microsoft 365](docs/screenshots/01_alerta_tenant_saturado.jpg)

### Investigación de Causa Raíz
1. **Identificación del sitio crítico:** Al auditar el Centro de Administración de SharePoint con permisos administrativos, se detectó que el sitio del área de **Marketing** consumía **1,737.54 GB**, concentrando la mayor parte del almacenamiento del tenant.
2. **Descarte de limpieza manual:** La primera alternativa era pedir al área que revisara y migrara o eliminara archivos históricos manualmente, pero esto dependía de semanas de trabajo operativo manual y alto riesgo de pérdida de archivos activos.
3. **Descubrimiento técnico:** Al inspeccionar las bibliotecas a nivel de metadatos, se comprobó que el verdadero causante no eran los archivos actuales, sino la **acumulación masiva de versiones históricas** de documentos pesados (videos, diseños, presentaciones) que el equipo ya no utilizaba.
4. **Limitación nativa de SharePoint:** La política nativa del administrador de SharePoint solo permitía establecer un mínimo de **100 versiones** con eliminación diferida a **30 días**, insuficiente para frenar el bloqueo inminente del tenant.

---

## 2. Solución Implementada e Impacto Medible

Para resolver el incidente de raíz sin depender de intervención manual, desarrollé **SP Version Guard** conectado directamente a **Microsoft Graph API**:

* **Impacto inmediato en producción:** Al ejecutar la poda controlada de versiones históricas (preservando siempre la versión actual activa intacta), el almacenamiento global del tenant bajó de **`1.57 TB` (100% saturado) a `1.23 TB`**, recuperando **~340+ GB inmediatos** y eliminando la alerta de solo lectura.
* **Reducción en el sitio crítico (Marketing):** Bajó de **`1,737.54 GB` a `1,128.03 GB`** sin perder un solo documento vivo del negocio.

![Impacto después de ejecutar la poda de versiones](docs/screenshots/02_impacto_despues_poda.png)

---

## 3. Arquitectura y Capacidades Principales

* **Arquitectura Hexagonal / Modular:** Separación estricta entre dominio (`modules/pruning/`), puertos/adaptadores (`MockVersionPrunerAdapter` vs `SharePointVersionCleanerAdapter`), escáner incremental (`modules/scanner/`) y administración (`modules/admin/`).
* **Delta Sync + Tiempo Real (SSE):** Worker en segundo plano que sincroniza cambios incrementales desde Microsoft Graph cada pocos segundos y notifica al navegador vía *Server-Sent Events*.
* **Modo Simulación vs. Modo Producción Real:**
  * **Simulación:** Calcula de forma segura cuántas versiones se depurarían y exactamente cuántos GB se liberarían según el número `N` de versiones a conservar, sin enviar ningún `DELETE` a Microsoft 365.
  * **Producción Real:** Requiere **doble confirmación de seguridad** en UI y ejecuta eliminaciones concurrentes con manejo automático de *throttling* (`HTTP 429` / `Retry-After`) en Microsoft Graph.
* **Programación Automática (Scheduler Worker) y Logs Auditables:** Permite programar por cada sitio los días de la semana, la hora, el modo (`Simulación` o `Real`) y el límite de versiones a conservar, registrando cada ejecución y el detalle exacto de archivos/versiones depuradas.
* **Seguridad de Grado Empresarial:**
  * Cifrado autenticado en reposo (`Fernet AES-128-CBC + HMAC-SHA256`) para las credenciales de Microsoft Graph en `config/graph_credentials.json`.
  * Pantalla única de primer arranque (`/setup`) con transacción atómica y bloqueo permanente tras crear el primer `superadmin`.
  * Control de acceso por roles (**RBAC**): `superadmin` (global), `admin` (ajuste controlado en su sitio) y `operator` (consulta y operación segura de su sitio).

---

## 4. Cómo Configurar la API de Microsoft Graph (Azure / Entra ID)

Para replicar el sistema en cualquier organización de Microsoft 365, crea una **App Registration** en el portal de Azure:

1. Ingresa a **Microsoft Entra ID (Azure Portal)** → **App registrations** → **New registration**.
2. Copia el **`Directory (tenant) ID`** y **`Application (client) ID`**.
3. Ve a **Certificates & secrets** → **New client secret** y copia el **Value** del secreto.
4. Ve a **API permissions** → **Add a permission** → **Microsoft Graph** → **Application permissions** y agrega:
   * `Files.ReadWrite.All` *(necesario para listar bibliotecas, leer versiones y eliminar versiones históricas vía `DELETE /drives/{driveId}/items/{itemId}/versions/{versionId}`)*.
   * `Sites.Manage.All` *(o `Sites.ReadWrite.All`, para resolver sitios y leer su almacenamiento/papelera)*.
   * `Reports.Read.All` *(para obtener el reporte oficial de uso en M365 por sitio)*.
5. Haz clic en **Grant admin consent** para aprobar los permisos en el tenant.
6. Una vez desplegado el sistema, ingresa estas 3 credenciales directamente desde la web en **`/admin` → `Configuración API (M365)`** y presiona **`Probar Conexión M365`**. *(No necesitas editar código ni archivos JSON manualmente; el sistema las cifra automáticamente en disco).*

---

## 5. Guía de Uso del Sistema

### A. Registrar un Nuevo Sitio SharePoint (`/admin` → `Sitios SharePoint`)
No es necesario buscar IDs internos manualmente. Solo debes ingresar **2 campos obligatorios**:
* **Nombre visible** (ej. `FOR` o `Marketing`)
* **URL del Sitio SharePoint** (ej. `https://tuempresa.sharepoint.com/sites/TuSitio`)

Los campos **Slug**, **Cuota inicial (temporal)** y **Site ID Graph** se resuelven automáticamente consultando a Microsoft Graph, y el worker comienza a catalogar el sitio de inmediato.

![Registro de nuevo sitio SharePoint desde Panel Admin](docs/screenshots/04_registro_sitio_admin.png)

### B. Gestión de Usuarios y Roles (`/admin` → `Usuarios y Roles`)
Puedes crear usuarios asignándolos a un sitio específico y definiendo su rol:
* **`operator`:** Visualiza métricas/archivos de su sitio y puede ejecutar simulaciones/limpiezas manuales en su panel.
* **`admin`:** Además puede ajustar la cantidad de versiones de la regla automática de su sitio respetando el mínimo definido por TI.
* **`superadmin`:** Acceso global a `/admin`, todos los sitios, credenciales API, usuarios, programación y logs.

### C. Modo Simulación y Modo Producción (Panel del Sitio)
* **Simulación:** Selecciona cuántas versiones recientes conservar (ej. `2` versiones) y haz clic en **Simular Limpieza**. El modal mostrará en tiempo real cuántos archivos, versiones y GB exactos se liberarían sin borrar nada.
* **Producción Real:** Apaga el interruptor **SIMULACIÓN** (el sistema exigirá una **2da confirmación de advertencia**), y al ejecutar enviará las órdenes de purga a Microsoft Graph actualizando los contadores y métricas del dashboard en vivo.

![Simulación de limpieza mostrando GB exactos a liberar](docs/screenshots/03_simulacion_limpieza.jpg)

### D. Programación Automática y Logs de Ejecución (`/admin` → `Programación Automática`)
Cada sitio puede automatizarse de forma independiente sin intervención humana:
1. Selecciona el **Modo de ejecución** (`Simulación` para probar el worker o `Modo Real` para producción).
2. Define **Conservar últimas (vers.)**, **Hora (24h)** y **Días de ejecución** (con botón **Todos** para marcar los 7 días con un clic).
3. Marca **`Activo`** y presiona **`Guardar Regla`** (puedes validar al instante con **`Probar Worker Ahora`**).
4. En la pestaña **`Historial y Logs de Limpieza`** (y en **`Historial Poda`** dentro de cada sitio) puedes auditar cada ejecución y ver exactamente **qué archivos y versiones** fueron procesadas.

![Programación automática de limpieza por sitio](docs/screenshots/05_programacion_automatica.png)

---

## 6. Despliegue y Adaptación en Otra Empresa

### Requisitos
* Python **3.10+** y Git.

### Instalación desde cero
```bash
git clone https://github.com/miguelnavarrosc/sp-version-guard.git
cd sp-version-guard
```

1. **Instalar dependencias** (en Windows):
   ```powershell
   .\install_dependencies.bat
   ```
   *(O en Linux/macOS: `python -m venv .venv && source .venv/bin/activate && pip install -r requirements.txt`)*.
2. **Variables de entorno (opcional recomendado):** Copia `.env.example` como `.env` y asigna una `SP_SYSTEM_SECRET_KEY` aleatoria (deja `SEED_PUCP_DEFAULTS=false`).
3. **Iniciar el servidor:**
   ```powershell
   .\start_production.bat
   ```
4. **Primer arranque (`/setup`):**
   * Abre `http://127.0.0.1:5000` (o `http://<IP-servidor>:5000`).
   * Al estar la base de datos vacía, el sistema abrirá la pantalla única **`/setup`** para registrar al `Superadministrador` inicial (después de crearlo, `/setup` queda bloqueado permanentemente).
   * Ingresa a **`Configuración API (M365)`** para guardar tus credenciales de Azure y agrega tus sitios en **`Sitios SharePoint`**.

### Cómo recibir futuras actualizaciones sin perder datos
```powershell
git pull
```
La base de datos (`data/sp_system.sqlite3`), el archivo `.env`, la clave maestra (`config/.master.key`) y las credenciales cifradas (`config/graph_credentials.json`) están protegidos en `.gitignore`, por lo que nunca se sobrescriben al actualizar.
