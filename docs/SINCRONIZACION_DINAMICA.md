# Sincronización dinámica — cambios y verificación

## Implementado

- Inventario inicial completo (sin `token=latest`) y checkpoint independiente por biblioteca.
- Se consultan todas las bibliotecas accesibles y las conocidas previamente. Una biblioteca omitida o inaccesible no se elimina por inferencia: se informa el error.
- Delta paginado, última aparición de cada ID, recuperación por enumeración completa ante HTTP 400/410 del cursor.
- Altas, modificaciones, restauraciones y bajas locales idempotentes. Rutas de descendientes recalculadas al renombrar o mover carpetas.
- Proyección y checkpoint guardados en una transacción. Los eventos de dominio se publican después del commit; un fallo anterior conserva el checkpoint para reintentar.
- Historiales paginados, excluyendo la versión actual del peso histórico. Enriquecimiento en lotes de hasta 40 archivos y cuatro lectores concurrentes; los pendientes se reintentan. Se conserva la regla informativa de SysAlm: mantener las tres versiones más recientes. No se elimina ninguna versión en Microsoft 365.
- Papelera consultada hasta agotar la paginación. Solo se reemplaza su copia local después de una respuesta completa y válida. Un error no equivale a papelera vacía.
- Las bajas delta no se confunden con transacciones oficiales de papelera; se evita duplicar sus conteos y pesos. Los registros inferidos antiguos dejan de mostrarse como papelera oficial.
- Consultas, exportación, rutas y eventos limitados al portal del usuario. Se corrigió la posibilidad de disfrazar una ruta ajena usando un parámetro `site` propio. SSE vuelve a comprobar usuario activo y asignación.
- La interfaz consulta métricas autoritativas después de eventos y al reconectar; también se recupera cada 15 segundos de avisos perdidos. No resta bytes en el navegador por cada aviso duplicado.
- Solicitudes de sincronización persistidas en SQLite; worker consumidor y bloqueo de sistema operativo compartido entre procesos locales. No es un broker distribuido ni event sourcing. Para despliegue en varios servidores haría falta un broker compartido.
- Webhook con desafío GET/POST, validación de `clientState` y procesamiento diferido. La suscripción Microsoft 365 no se crea ni renueva automáticamente porque el cliente externo permanece de solo lectura. Sin webhook configurado se mantiene el sondeo delta.

## Limitación real pendiente: papelera completa

Comprobación de solo lectura realizada el 7 de septiembre de 2026:

- La URL y el ID configurados identifican el mismo portal Calidad - TI.
- Graph beta devolvió **0 elementos, una página**. Esto no permite confirmar los elementos adicionales que el usuario ve en SharePoint.
- La consulta directa `/_api/site/RecycleBin` respondió **HTTP 401: Unsupported app only token** con la credencial app-only actual.

Por ello, el resultado Graph se etiqueta como **alcance limitado**, no como certificación de ambas etapas. La interfaz muestra esta advertencia incluso si Graph responde HTTP 200.

Se añadió un cliente REST opcional para consultar la colección con `ItemState` y diferenciar primera y segunda etapa. Para activarlo, el administrador debe disponer de un certificado registrado en la aplicación Entra ID y de permisos de SharePoint autorizados para este portal. No se han creado certificados, concedido permisos ni cambiado las credenciales existentes.

Microsoft exige certificado para este acceso app-only a SharePoint REST: [documentación oficial](https://learn.microsoft.com/en-us/sharepoint/dev/solution-guidance/security-apponly-azuread). El endpoint Graph usado es beta: [contrato y advertencia de Microsoft](https://learn.microsoft.com/en-us/graph/api/recyclebin-list-items?view=graph-rest-beta).

Variables opcionales para el proceso (no se carga `.env` automáticamente):

```powershell
$env:SP_SYSTEM_SP_CERTIFICATE_KEY_PATH = 'D:\Certificados\aplicacion-sharepoint.pem'
$env:SP_SYSTEM_SP_CERTIFICATE_THUMBPRINT = '<huella del certificado registrado>'
# Solo si la clave PEM está cifrada: SP_SYSTEM_SP_CERTIFICATE_PASSPHRASE
# No compartir la clave privada, contraseña ni tokens en el chat.
```

El cliente usa el `tenant_id` y `client_id` del archivo de credenciales existente. La ruta debe apuntar a la clave privada PEM; no basta un archivo CER público. Si REST está configurado pero falla, se conserva el último resultado y se señala el error, sin degradar silenciosamente a una fuente de menor alcance.

Para notificaciones push, definir `SP_SYSTEM_WEBHOOK_CLIENT_STATE` con el mismo valor secreto de una suscripción administrada externamente. El endpoint público HTTPS será `/api/events/webhook`. El sondeo normal no requiere esta configuración.

## Almacenamiento y actualización

El contenido activo, historial medido y peso de papelera son conceptos separados. La papelera puede contener carpetas, otras clases de elementos y transacciones repetidas con el mismo nombre; no se deduplica por nombre. El reporte M365 tiene su propia fecha de actualización y no es una medición instantánea. El sistema no promete que mover un archivo a la papelera libere inmediatamente ese peso de la cuota reportada.

Los totales de archivos activos se actualizan al terminar cada transacción de biblioteca. La primera enumeración puede tardar más que el intervalo de sondeo. Los historiales pueden quedar pendientes temporalmente, y ese estado es visible.

## Activación local

Los cambios están en el código; la instancia que ya estaba abierta no fue reiniciada. Detenerla de forma normal y ejecutar `start_system.bat` para cargar la nueva versión. No mantener simultáneamente instancias antiguas, pues no conocen el bloqueo ni el nuevo modelo de datos. `run.py` y `app.py` usan ahora las mismas rutas; ambos inician el monitor cuando se ejecutan directamente.

La migración SQLite es aditiva: crea tablas de sincronización y columnas auxiliares, sin borrar usuarios ni inventario al arrancar. La primera reconciliación conserva bajas locales como tombstones y sustituye solo la copia derivada de la papelera cuando la fuente responde correctamente.

Configurar `SP_SYSTEM_SECRET_KEY` con un secreto propio para sesiones persistentes. Sin esa variable se genera una clave aleatoria por proceso; tras reiniciar será necesario iniciar sesión nuevamente. Las contraseñas existentes no fueron cambiadas. Eliminar o cambiar las credenciales iniciales conocidas antes de exponer el servicio fuera del equipo.

Para WSGI importado (sin ejecutar estos entrypoints), iniciar explícitamente `delta_worker`; importar la fábrica no arranca accesos externos automáticamente.

## Pruebas reproducibles

Resultado final: **35 pruebas Python y 4 pruebas JavaScript aprobadas**; verificación de sintaxis de ambos scripts JavaScript aprobada.

```powershell
.venv\Scripts\python.exe -B -m unittest discover -s tests -p test_dynamic_sync.py -v
node --test tests/test_dashboard_state.cjs
node --check static/js/dashboard.js
node --check static/js/sse_listener.js
```

La suite Python crea una base temporal, bloquea la red y simula Graph/SharePoint. Debe ejecutarse por separado: los tests antiguos dependen del inventario existente y algunos modifican la base global. La nueva suite rechaza ejecutarse si la base ya fue importada antes de configurar el aislamiento.

Las pruebas JavaScript usan objetos DOM simulados, no un navegador real. No pudo completarse la revisión visual porque el navegador de la sesión no estaba disponible. Las únicas llamadas reales a Microsoft fueron consultas GET y autenticación OAuth; no se crearon, borraron, movieron ni restauraron archivos en SharePoint.
