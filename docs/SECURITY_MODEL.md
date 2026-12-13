# SCC — Security Model

## 1. Objetivo

Evitar que agentes, modelos o herramientas ejecuten operaciones
fuera de sus permisos y límites establecidos.

## 2. Identidad

Toda operación debe asociarse a un actor identificable:
usuario, agente, servicio o proceso.

## 3. Autorización

Aplicar mínimo privilegio.
Los permisos deben limitarse por proyecto, recurso y operación.

## 4. Aprobaciones

Requerir aprobación explícita para:
- Eliminación de datos.
- Operaciones destructivas.
- Cambios de permisos.
- Acceso a secretos.
- Publicaciones sensibles.
- Acciones externas irreversibles.

## 5. Sandbox

El código no confiable debe ejecutarse con límites de:
- Sistema de archivos.
- Procesos.
- CPU.
- RAM.
- Tiempo.
- Red.
- Acceso a secretos.

Un contenedor sin configuración de aislamiento suficiente
no debe considerarse automáticamente un sandbox seguro.

## 6. Secretos

No almacenar secretos en código, logs o memoria ordinaria.
Usar mecanismos de gestión de secretos y permisos explícitos.

## 7. Auditoría

Registrar actor, operación, recurso, decisión, resultado,
aprobación y evidencia.

## 8. Fallos

Ante un fallo de seguridad:
- Detener la operación.
- Preservar evidencias.
- Revocar permisos afectados.
- Registrar incidente.
- Exigir revisión antes de reanudar.

## 9. Principio

Ningún agente puede ampliar sus propios privilegios.
