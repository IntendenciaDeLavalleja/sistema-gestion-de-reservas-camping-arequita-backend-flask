# Camping Arequita · Backend

Backend modular con Flask, SQLAlchemy, blueprints, y validación estricta.

La [guía de recepción](Manual%20De%20Administrador.md) explica las tareas diarias.

## Setup

### 1. Crear entorno virtual (venv)

La imagen de producción usa Python 3.13. Usá la misma versión para reproducir el entorno local.

```bash
# Windows
py -3.13 -m venv venv
.\venv\Scripts\activate

# Linux/Mac
python3.13 -m venv venv
source venv/bin/activate
```

### 2. Instalar dependencias

```bash
pip install -r requirements.txt
```

Para preparar el panel en desarrollo, ejecutá estos comandos desde la raíz del repositorio con Node.js 24 LTS. La imagen Docker genera estos archivos automáticamente.

```bash
npm ci
npm run build
```

### 3. Configurar variables de entorno

Copiar y renombrar el archivo de ejemplo:

```bash
# Windows
copy .env.example .env

# Linux/Mac
cp .env.example .env
```

Editar el archivo `.env` con tus credenciales de base de datos, correo y MinIO.

Para coordinar los pagos de las pre-reservas, configurá estas variables en `.env`.

- `PAYMENT_PHONE` para consultar dónde pagar (por defecto, +598 4440 2503). El correo de pre-reserva dirige al huésped a recepción por teléfono y omite la dirección para comprobantes.
- `PAYMENT_EMAIL` para recibir comprobantes desde la web (por defecto, info@campingarequita.uy). El portal también permite enviarlos por WhatsApp al +598 92371949.

Variables Redis soportadas:

- `REDIS_URL` (opcional, tiene prioridad si se define).
- `REDIS_HOST` (default `redis`).
- `REDIS_PORT` (default `6379`).
- `REDIS_DB` (default `0`).
- `REDIS_PASSWORD` (opcional).

Si usas password en Redis y no defines `REDIS_URL`, la app construye automáticamente:
`redis://:PASSWORD@HOST:PORT/DB`

### 4. Inicializar Base de Datos

Asegurate de que MariaDB esté corriendo y la base de datos `camping_db` (o la que hayas puesto en .env) exista.

Para una **base nueva** o una actualización que conserve el historial usá las migraciones incluidas. Para configurar los plazos sobre una instalación existente, consultá [Plazos de reservas](#plazos-de-reservas). La limpieza solo está disponible al aplicar la revisión `a13c57be924d` por primera vez.

```bash
flask --app app:create_app db upgrade
flask --app app:create_app db current
```

Solo al aplicar por primera vez la revisión antigua `a13c57be924d`, las pendientes anteriores pasan a un máximo de 24 horas desde el alta. Revisá los vencimientos comunicados y las solicitudes superpuestas si partís de una revisión previa a esa.

#### Plazos de reservas

La actualización desde `7c3e7b894ba2` a `b62fe38cd190` crea únicamente `camping_booking_policy`. Conserva los datos y las columnas de las tablas actuales. La imagen de Flask no migra automáticamente.

1. Verificá el respaldo y la revisión instalada con `flask --app app:create_app db current`. El procedimiento de plazos parte de `7c3e7b894ba2`.
2. Con el código nuevo y la misma conexión de la instalación, ejecutá `flask --app app:create_app db upgrade` sin opciones de limpieza. Comprobá que `db current` y `db heads` coincidan. Si la versión incluye novedades, también se aplicará su migración.
3. Publicá las versiones correspondientes del backend y el portal. Verificá `/ready` y **Reservas → Plazos de reservas**. Mantené los valores iniciales hasta que ambos estén actualizados. Si el backend arranca antes de la migración, la web sigue con 24 horas y calendario abierto y el formulario de ajustes informa que falta la migración.
4. Si se requiere volver a las condiciones iniciales, seleccioná **Por horas** con 24 y **Sin límite**. El cambio afecta a nuevas solicitudes. Para revertir la aplicación se puede conservar la tabla adicional. Una versión antigua desconoce el modo sin vencimiento y podría mostrar el valor interno en registros creados con ese modo.

La disponibilidad pública informa `policy.today`, `policy.last_checkout`, `policy.hold_hours` y `policy.version`. Tanto la última salida como las horas admiten `null` para indicar ausencia de límite. El portal envía `expected_policy_version` al reservar y recibe HTTP 409 si los plazos cambiaron. El servidor comprueba el calendario aun sin ese campo. Las altas y los reintentos usan el plazo de cada reserva.

En la respuesta pública de alta, `expires_at` es un instante UTC o `null` si se deshabilitó el vencimiento. La columna actual es obligatoria y tiene índice. Internamente el modo sin vencimiento se representa con `9999-12-31 23:59:59` para conservar las consultas existentes de cupos y archivo. Para comunicar el plazo usá `payment_deadline`, que traduce ese valor a `None`.

La comprobación de salud de Docker consulta `GET /ready` para verificar el acceso a la base y las columnas que usa el sistema de reservas.

#### Novedades de portada

La revisión `9d73ac1be602` parte de `b62fe38cd190` y solo agrega la tabla `camping_news`. El portal funciona sin banner hasta que se publique una nota. Antes de aplicar la migración, el panel informa que la sección aún no está disponible.

1. Prepará las dos aplicaciones actualizadas. Docker compila los recursos del editor. Si instalás el backend manualmente, ejecutá `npm ci` y `npm run build` en su directorio. Las dos imágenes usan la misma configuración de MinIO y URL pública que las fotos del camping.
2. Verificá el respaldo y la revisión inicial con `flask --app app:create_app db current`. Ejecutá `flask --app app:create_app db upgrade` **sin opciones de limpieza**. Comprobá con `flask --app app:create_app db current` y `flask --app app:create_app db heads` que ambas revisiones sean `9d73ac1be602` para esta versión.
3. Verificá `/ready`, **Más opciones → Novedades** y `GET /api/public/news/banner`. Sin novedad, esa ruta y `GET /api/public/news` devuelven `null`. La primera entrega el título y las URL de las imágenes. La segunda incluye además la fecha y las operaciones de texto enriquecido que se muestran en `/novedades/`.

La edición comprueba la revisión de la nota para evitar sobrescrituras simultáneas. Si falla la carga de las imágenes, la anterior sigue publicada. Si falla el borrado de una imagen sustituida, revisá **Más opciones → Herramientas avanzadas → Archivos del sitio**. Para volver a una versión anterior de la aplicación se puede conservar la tabla. Revertir esta migración borra la novedad.

#### Actualización de Arequita sin reservas anteriores

**La operación elimina el historial completo del camping**, incluidas las reservas activas, futuras y confirmadas. No envía correos de cancelación ni procesa devoluciones. Las cuentas, la auditoría, las fotos, los servicios y los turnos municipales de `reservations` se mantienen. No hace falta modificar los archivos de entorno.

1. Ensayá en una copia. Al hacer el cambio, detené todos los procesos que escriban en la base y verificá un respaldo restaurable. Confirmá la base de destino y la revisión de partida (`b7f7d9c2e41a` o `e24f865dbff3`). Revisá el alcance antes de continuar.

   ```sql
   SELECT DATABASE(), version_num FROM alembic_version;
   SELECT status, COUNT(*) FROM pre_reservations GROUP BY status;
   ```

2. Desde la raíz del backend nuevo ejecutá la actualización una sola vez. Si usás una tarea Docker, el punto de entrada de la imagen inicia Gunicorn. Usá `flask` como punto de entrada de la tarea de migración.

   ```bash
   flask --app app:create_app db upgrade -x reservas_anteriores=eliminar
   flask --app app:create_app db current
   ```

3. Antes de abrir, comprobá que `flask --app app:create_app db current` coincida con `flask --app app:create_app db heads`, que `SELECT COUNT(*) FROM pre_reservations;` devuelva cero y que `GET /ready` responda 200. Revisá los cupos. La revisión `e24f865dbff3` recupera primero las unidades descontadas por reservas confirmadas y activas. Las unidades fuera de servicio siguen deshabilitadas.

Después de esta migración, reiniciar o repetir la actualización no borra reservas nuevas. Si hay un fallo, mantené la pausa y verificá la revisión, ya que MariaDB puede haber aplicado una parte. Para recuperar las reservas eliminadas, restaurá el respaldo antes de reabrir.

### 5. Correr en modo desarrollo
Activar entorno:
```bash
venv\Scripts\activate
```

```bash
flask run
# O usando wsgi.py directamente
python wsgi.py
```

## Rutas y Acceso

El sistema está dividido en dos interfaces principales:

1.  **Tablero Web (Admin Flask)**: 
    - URL: `/admin/`
    - Autenticación: `/admin/login` (Basada en Sesiones y Captcha).
    - Permite administrar cupos, pagos, estadías, alojamientos y contenido.

2.  **App de Escritorio (Electron)**:
    - Autenticación: `/api/auth/login` (Basada en JSON).
    - Uso: Operaciones administrativas remotas desde la aplicación Electron.

## Comandos útiles

- `flask routes`: Ver todas las rutas registradas.
- `flask db upgrade`: Aplicar migraciones pendientes.

### Comandos Personalizados (CLI)

1.  **Crear Usuario Administrador**:
    Crea un admin (o super admin) con username, email, password y flag.
    ```bash
    flask create-admin nombre-de-admin mail-de-admin contraseña-de-admin true/false-super-admin
    ```

2. **Archivar vencimientos** con `flask --app app:create_app archive-expired-pre-reservations`. La disponibilidad se actualiza incluso si no se ejecuta este comando.

## Testing

```bash
python -m pytest -q
```
