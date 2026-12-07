# 🏛️ Especificación Técnica: Arquitectura Event-Driven (EDA) en SP_System

**Versión:** 1.0.0  
**Fecha:** Septiembre 2026  
**Autor:** Software Architect (EDA Specialist)  
**Sistema:** SP_System — Monitor Reactivo de Almacenamiento SharePoint  
**Sitio Piloto Canónico:** `https://calidadpucp.sharepoint.com/sites/InstitutoparalaCalidad-TI` (`Calidad - TI`)

---

## 1. Visión General y Principios de Diseño

El sistema **SP_System** adopta una **Arquitectura Guiada por Eventos (Event-Driven Architecture - EDA)** para reflejar en tiempo real cualquier cambio en el almacenamiento de SharePoint (eliminación de archivos pesados, liberación de versiones, creación de contenido o recálculo de cuotas) sin necesidad de recargas manuales de página ni sobrecarga de consultas recurrentes.

### Principios Fundamentales:
1. **Reactividad Inmediata:** Toda mutación detectada en SharePoint (vía Webhooks de Microsoft Graph o Delta Queries) se propaga al frontend en milisegundos a través de Server-Sent Events (SSE).
2. **Desacoplamiento Absoluto (Pub/Sub):** El ingestor de webhooks y los workers en segundo plano nunca interactúan directamente con los sockets web; publican eventos normalizados en el `EventBus` central en memoria.
3. **Aislamiento Estricto por Sitio (Tenant/Site Multi-Tenancy):** Cada operador solo puede recibir y observar eventos pertenecientes a su `assigned_site_key`. El gestor SSE descarta en el despachador cualquier evento ajeno antes de colocarlo en la cola del cliente.
4. **SLA Estricto de Microsoft Graph (< 3 segundos):** El webhook de Graph responde HTTP 202 inmediatamente, delegando el procesamiento al worker de forma asíncrona.
5. **Garantía de Solo Lectura:** Toda interacción con Microsoft Graph API es exclusivamente `GET`, garantizando la inalterabilidad de los archivos institucionales.

---

## 2. Diagrama de Arquitectura y Flujo de Datos

```mermaid
sequenceDiagram
    autonumber
    participant SP as ☁️ SharePoint / MS Graph
    participant WH as 🚪 Webhook (/api/events/webhook)
    participant DW as ⚙️ Delta Worker (/delta)
    participant EB as 🚌 EventBus (core/event_bus.py)
    participant DB as 🗄️ SQLite WAL (event_log)
    participant SM as 📡 SSEManager (modules/events/sse_manager.py)
    participant FE as 🖥️ Frontend Client (Dashboard EventSource)

    Note over SP,WH: Fase 1: Notificación Push (Webhook)
    SP->>WH: POST /api/events/webhook (Change Notification)
    WH->>EB: publish(GRAPH_WEBHOOK_RECEIVED)
    WH-->>SP: HTTP 202 Accepted (en < 300ms)

    Note over DW,EB: Fase 2: Detección Delta y Publicación de Dominio
    EB->>DW: Activa sincronización de biblioteca
    DW->>SP: GET /drives/{id}/root/delta (Lectura)
    SP-->>DW: Items con @removed: {reason: 'deleted'}
    DW->>EB: publish_file_deleted(site_key, item_id, bytes_freed)
    DW->>EB: publish_storage_recalculated(site_key, total_bytes)

    Note over EB,DB: Fase 3: Auditoría y Despacho
    EB->>DB: INSERT INTO event_log (auditoría histórica)
    EB->>SM: dispatch(event_envelope)

    Note over SM,FE: Fase 4: Filtrado Aislado y Streaming SSE
    SM->>SM: Verifica site_key == user.assigned_site_key
    alt Sitio coincide con Operador
        SM->>FE: event: FILE_DELETED \ndata: {...}
        FE->>FE: Remueve fila y reduce barra de almacenamiento
    else Sitio NO coincide
        SM-->>SM: Evento descartado (Aislamiento Garantizado)
    end
```

---

## 3. Contratos de Eventos y Esquemas JSON

Todos los eventos publicados en el sistema se encapsulan en un sobre estándar (**Envelope**):

```json
{
  "id": "550e8400-e29b-41d4-a716-446655440000",
  "type": "FILE_DELETED",
  "site_key": "https://calidadpucp.sharepoint.com/sites/InstitutoparalaCalidad-TI",
  "timestamp": "2026-09-02T22:45:00.123456Z",
  "data": { ... }
}
```

### 3.1. Evento: `FILE_DELETED`
Emitido cuando se detecta la eliminación de un archivo en SharePoint (liberando espacio activo).

```json
{
  "id": "a1b2c3d4-e5f6-7890-abcd-ef1234567890",
  "type": "FILE_DELETED",
  "site_key": "https://calidadpucp.sharepoint.com/sites/InstitutoparalaCalidad-TI",
  "timestamp": "2026-09-02T22:45:00.123456Z",
  "data": {
    "site_key": "https://calidadpucp.sharepoint.com/sites/InstitutoparalaCalidad-TI",
    "drive_id": "b!SzklupGXyEWURzeKfvsubWM4Ts4bVRBNlpt5ErGDlWDDPqH3FNn7QY4ZSiSEyVVp",
    "item_id": "01ABCD778899",
    "file_name": "Manual_Procesos_Calidad_2025.pdf",
    "library": "Documentos",
    "bytes_freed": 128450560,
    "reason": "deleted",
    "parent_path": "/Documentos/Manuales"
  }
}
```

### 3.2. Evento: `FILE_CREATED`
Emitido cuando se crea o sube un nuevo archivo.

```json
{
  "id": "b2c3d4e5-f6a7-8901-bcde-f12345678901",
  "type": "FILE_CREATED",
  "site_key": "https://calidadpucp.sharepoint.com/sites/InstitutoparalaCalidad-TI",
  "timestamp": "2026-09-02T22:46:15.654321Z",
  "data": {
    "site_key": "https://calidadpucp.sharepoint.com/sites/InstitutoparalaCalidad-TI",
    "drive_id": "b!SzklupGXyEWURzeKfvsubWM4Ts4bVRBNlpt5ErGDlWDDPqH3FNn7QY4ZSiSEyVVp",
    "item_id": "01ABCD990011",
    "file_name": "Politica_Seguridad_TI_v2.docx",
    "library": "Documentos",
    "active_bytes": 4521984,
    "parent_path": "/Documentos/Politicas",
    "web_url": "https://calidadpucp.sharepoint.com/sites/InstitutoparalaCalidad-TI/Documentos/Politicas/Politica_Seguridad_TI_v2.docx",
    "last_modified": "2026-09-02T22:46:10Z"
  }
}
```

### 3.3. Evento: `FILE_UPDATED`
Emitido cuando un archivo sufre modificaciones de tamaño o suma versiones de historial.

```json
{
  "id": "c3d4e5f6-a7b8-9012-cdef-123456789012",
  "type": "FILE_UPDATED",
  "site_key": "https://calidadpucp.sharepoint.com/sites/InstitutoparalaCalidad-TI",
  "timestamp": "2026-09-02T22:47:00.000000Z",
  "data": {
    "site_key": "https://calidadpucp.sharepoint.com/sites/InstitutoparalaCalidad-TI",
    "drive_id": "b!SzklupGXyEWURzeKfvsubWM4Ts4bVRBNlpt5ErGDlWDDPqH3FNn7QY4ZSiSEyVVp",
    "item_id": "01ABCD990011",
    "file_name": "Politica_Seguridad_TI_v2.docx",
    "library": "Documentos",
    "active_bytes": 5242880,
    "bytes_delta": 720896,
    "version_count": 4,
    "version_bytes": 15728640,
    "last_modified": "2026-09-02T22:46:58Z"
  }
}
```

### 3.4. Evento: `STORAGE_RECALCULATED`
Emitido al concluir un ciclo delta o tras depuración masiva, entregando el resumen consolidado de cuota del sitio.

```json
{
  "id": "d4e5f6a7-b8c9-0123-def1-234567890123",
  "type": "STORAGE_RECALCULATED",
  "site_key": "https://calidadpucp.sharepoint.com/sites/InstitutoparalaCalidad-TI",
  "timestamp": "2026-09-02T22:47:02.123456Z",
  "data": {
    "site_key": "https://calidadpucp.sharepoint.com/sites/InstitutoparalaCalidad-TI",
    "total_active_bytes": 9788627873,
    "total_version_bytes": 2367963556,
    "total_used_bytes": 12156591429,
    "storage_quota_bytes": 25000000000,
    "quota_used_percentage": 48.63,
    "files_count": 16976,
    "delta_bytes": -128450560
  }
}
```

---

## 4. Guía de Integración para el Backend Engineer

El Backend Engineer que implemente el **Delta Sync Worker** debe consumir directamente los métodos del `EventBus` importados desde `core.event_bus`:

```python
from core.event_bus import event_bus

# Cuando el Delta Query devuelve un elemento marcado con @removed
if "@removed" in item:
    reason = item["@removed"].get("reason", "deleted")
    # 1. Marcar registro como 'deleted' o remover de la tabla local files
    # ...
    # 2. Publicar evento en el EventBus:
    event_bus.publish_file_deleted(
        site_key=site_key,
        drive_id=drive_id,
        item_id=item["id"],
        file_name=cached_file["name"],
        library=library_name,
        bytes_freed=cached_file["active_bytes"],
        reason=reason,
        parent_path=cached_file.get("parent_path", "")
    )

# Cuando concluye el recorrido de todas las páginas de la biblioteca:
event_bus.publish_storage_recalculated(
    site_key=site_key,
    total_active_bytes=calculated_active,
    total_version_bytes=calculated_versions,
    total_used_bytes=calculated_active + calculated_versions,
    storage_quota_bytes=site_quota_bytes,
    quota_used_percentage=(calculated_used / site_quota_bytes) * 100,
    files_count=total_files,
    delta_bytes=net_bytes_change
)
```

---

## 5. Receptor de Webhook Microsoft Graph (`/api/events/webhook`)

### 5.1. Validación de Suscripción (Handshake)
Cuando Microsoft Graph valida o renueva un webhook, realiza una petición con el parámetro de consulta `validationToken`:
- **Petición:** `GET/POST /api/events/webhook?validationToken=TOKEN_PLANO`
- **Respuesta Requerida:** HTTP 200, `Content-Type: text/plain`, cuerpo con el `validationToken` sin modificar.

### 5.2. Entrega de Notificaciones de Cambio
- **Petición:** `POST /api/events/webhook` con payload JSON conteniendo la clave `"value"`.
- **SLA Obligatorio:** Responder **HTTP 202 Accepted en menos de 3 segundos**.
- **Acción:** Cada notificación se despacha al `event_bus` como `EventType.GRAPH_WEBHOOK_RECEIVED` sin detener el hilo HTTP.

---

## 6. Canal Server-Sent Events (`/api/events/stream`) y Aislamiento de Sitio

### 6.1. Protocolo de Conexión
- **Endpoint:** `GET /api/events/stream`
- **Cabeceras HTTP de Respuesta:**
  - `Content-Type: text/event-stream`
  - `Cache-Control: no-cache, no-transform`
  - `Connection: keep-alive`
  - `X-Accel-Buffering: no`
- **Keep-Alive:** Se emite una línea de comentario `: ping\n\n` cada 15 segundos para evitar que proxys o firewalls corporativos cierren el socket por inactividad.

### 6.2. Reglas de Aislamiento Estricto (Multi-Tenancy)
1. **Usuarios Operadores (`role == 'operator'`):**
   - Su sesión tiene fijo `assigned_site_key` (ej. `https://calidadpucp.sharepoint.com/sites/InstitutoparalaCalidad-TI`).
   - Si intenta pasar un parámetro `?site=...` que no coincida exactamente con su sitio asignado, la API responde con **HTTP 403 Forbidden**.
   - En el despachador en memoria (`SSEManager.dispatch`), todo evento cuyo `site_key` no coincida con el `assigned_site_key` del cliente es **inmediatamente descartado**.
2. **Usuarios Administradores (`role == 'admin'`):**
   - Pueden escuchar eventos globales de cualquier sitio o filtrar pasando el query parameter opcional `?site=...`.

---

## 7. Guía de Integración para el Frontend Engineer

El frontend suscribe la conexión SSE utilizando la API estándar del navegador `EventSource`:

```javascript
// Inicialización en el Dashboard del Operador
const sse = new EventSource("/api/events/stream");

// 1. Mensaje de bienvenida inicial
sse.addEventListener("connected", (e) => {
    const info = JSON.parse(e.data);
    console.log("Conectado al bus de eventos para:", info.assigned_site_key);
});

// 2. Escucha de eliminación reactiva de archivos
sse.addEventListener("FILE_DELETED", (e) => {
    const payload = JSON.parse(e.data);
    const item = payload.data;
    
    // Animación visual de desvanecimiento y remoción de fila
    const row = document.getElementById(`file-row-${item.item_id}`);
    if (row) {
        row.classList.add("fade-out-deleted");
        setTimeout(() => row.remove(), 400);
    }
    
    // Mostrar notificación toast reactiva
    showToast(`Archivo eliminado: ${item.file_name} (Liberados: ${formatBytes(item.bytes_freed)})`, "info");
});

// 3. Escucha de recálculo de almacenamiento del sitio
sse.addEventListener("STORAGE_RECALCULATED", (e) => {
    const payload = JSON.parse(e.data);
    const storage = payload.data;
    
    // Actualizar barra de progreso y etiquetas de cuota
    updateStorageProgress(storage.quota_used_percentage, storage.total_used_bytes, storage.storage_quota_bytes);
});

// 4. Reconexión automática nativa
sse.onerror = (err) => {
    console.warn("Conexión SSE interrumpida. El navegador reintentará automáticamente.", err);
};
```

---

## 8. Persistencia y Auditoría en Base de Datos

Cada evento de dominio (`FILE_DELETED`, `FILE_CREATED`, `FILE_UPDATED`, `STORAGE_RECALCULATED`) se persiste automáticamente en la tabla `event_log` de SQLite WAL:

```sql
CREATE TABLE IF NOT EXISTS event_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    site_key TEXT NOT NULL,
    event_type TEXT NOT NULL,
    item_id TEXT,
    file_name TEXT,
    bytes_affected INTEGER DEFAULT 0,
    details TEXT,
    timestamp TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_events_site ON event_log(site_key, timestamp DESC);
```

El historial se consulta mediante el endpoint REST `GET /api/events/recent?limit=50`, facilitando la carga inmediata del feed de actividad histórica al abrir la aplicación.

---

## 9. Pruebas y Certificación de Calidad

El módulo cuenta con una suite completa de pruebas unitarias y de integración en `tests/test_eda.py`:
- **Comando de Ejecución:**
  ```powershell
  .venv\Scripts\python.exe -m unittest tests/test_eda.py
  ```
- **Escenarios Certificados:**
  1. Publicación de eventos en cola y persistencia en `event_log`.
  2. Aislamiento estricto de sitio entre operadores y bloqueo de eventos ajenos.
  3. Validación de handshake de Microsoft Graph con HTTP 200 y `validationToken`.
  4. Respuesta inmediata HTTP 202 Accepted ante notificaciones push de Graph.
  5. Protección de sesión y HTTP 403 ante solicitudes no autorizadas de streaming.

---

## 10. Meta Arquitectónica: Estrategia "Un SQLite por Sitio"

Para escenarios de aislamiento físico absoluto y expansión multi-portal institucional (ej. `Calidad - TI`, `Marketing`, etc.):

### 10.1. Principio de Aislamiento Físico
* En lugar de almacenar todos los metadatos en un único archivo `data/sp_system.sqlite3`, el sistema permite mapear cada portal a su propia base de datos física:
  * `data/sites/calidad_ti.sqlite3`
  * `data/sites/marketing.sqlite3`
* **Ventajas frente a MySQL:**
  * **Cero costo de servidor:** No requiere infraestructura externa.
  * **Máxima velocidad:** Latencia de lectura local < 3 ms con modo WAL.
  * **Copia y Respaldo Independiente:** Cada portal es un archivo portátil que se puede mover o clonar de manera aislada.

### 10.2. Ejecución Local sin Consumo de Tokens
* **Sincronización Inicial (Paso 4):**
  * La consulta a Microsoft Graph API (`/delta` y `/versions`) se ejecuta **100% en el entorno local de Python**.
  * No pasa por el modelo de lenguaje (LLM) ni consume tokens de la sesión de chat.
  * Se apoya en scripts autónomos ejecutables directamente desde la consola o de fondo en el `start_system.bat`.
