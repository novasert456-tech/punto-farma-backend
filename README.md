# Sistema de Farmacia (API)

Backend para gestión y ventas de farmacia con **varias tiendas** y **clasificador de comprobantes (factura / boleta)**. FastAPI + SQLAlchemy. Sin HTML: se usa por API
(en desarrollo tienes la interfaz interactiva en `/docs`).

## Inicio rápido en Windows
Después de instalar (ver abajo), basta con **doble clic en `iniciar.bat`**: usa la clave guardada en `.secret_key`
(no la compartas ni la subas a ningún repositorio) y abre el sistema en `http://127.0.0.1:8000/docs`.

## Instalación y arranque

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

export FARMACIA_SECRET_KEY="$(python -c 'import secrets; print(secrets.token_urlsafe(48))')"
export FARMACIA_ENV=development            # en producción: production (oculta /docs)
python -m app.cli create-admin --username admin   # pide la contraseña sin mostrarla
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Pruebas: `python -m pytest -q` (53 pruebas, incluyen casos de ataque, jerarquía, solicitudes, compras centrales y tablero).
GitHub Actions ejecuta estas pruebas automáticamente en cada push y pull request.

## ⚠️ Si ya tenías la versión anterior
No borres ni reemplaces tu base de datos anterior. Esta versión usa por defecto `farmacia_v2.db` para no
abrir accidentalmente una base con un esquema distinto. La importación desde Excel todavía no está implementada;
se definirá una plantilla y se validarán los datos antes de cargar nada.

## Cómo funciona el negocio

- **Central:** el usuario `admin` representa la oficina central y no tiene NIT ni opera como tienda.
- **Negocios y ubicaciones:** cada `POST /stores` crea una Tienda/negocio con NIT opcional y una ubicación operativa.
  `POST /stores/{store_id}/branches` crea una sucursal operativa que hereda el negocio y NIT de su matriz.
  Stock y usuarios se asignan por ubicación; la sucursal no puede tener otra sucursal dependiente.
- **Catálogo actual:** productos y precios todavía son comunes a todo el sistema. La separación del catálogo y los
  precios por Tienda matriz es una brecha pendiente; las sucursales deberán compartir el catálogo de su matriz.
- **NIT:** cada negocio puede guardar un NIT distinto; la Central no tiene registro fiscal. Una sucursal no guarda
  un NIT propio. Los comprobantes actuales siguen siendo internos y no se presentan al SIN.
- **Clasificaciones:** cada producto **debe** tener una al registrarlo (ej. Medicamentos → factura; Cuidado personal, Mamaderas y bebé, Otros → boleta).
  La clasificación decide el comprobante. Solo el dueño cambia clasificaciones y precios, y queda auditado.
- **Venta mixta:** el cliente ve un solo total, pero el sistema genera **un comprobante interno** para productos facturables
  y **una boleta** (el resto), cada una con su número correlativo por tienda.
- **Roles actuales:** `admin` (alcance global), `encargado` (una ubicación: inventario, reportes, anular ventas),
  `vendedor` (vende y ve sus ventas). Los roles adicionales del diseño siguen pendientes.
- **Dueño en Central:** el usuario `admin` trabaja desde Central, asigna personal a ubicaciones y tiene una vista
  consolidada de todas las Tiendas/Sucursales. Central no es una entidad fiscal.
- **Compras centralizadas:** las ubicaciones envían solicitudes de reposición; Central aprueba o rechaza.
  Central crea, aprueba y envía la orden a la distribuidora, y registra el pago. Todo se recibe físicamente
  primero en el inventario no fiscal de Central para revisar cantidades, lotes, vencimientos y estado.
- **Destino contable:** cada línea de compra lleva su Tienda/Sucursal destino. Las facturas del proveedor se
  registran por destino y se valida el NIT digitado contra el NIT de ese negocio; una sucursal hereda el NIT
  de su matriz. Central paga, pero no se registra como comprador fiscal ni como venta/ingreso de la tienda.
- **Recepción y despacho:** solo las unidades aceptadas ingresan al inventario central. Las rechazadas guardan
  cantidad y motivo. Luego Central transfiere los lotes aceptados al destino de cada línea; cada salida y entrada
  queda en movimientos de stock y auditoría.
- **Contabilidad mensual:** `/procurement/accounting/monthly` devuelve las facturas por ubicación y las
  recepciones físicas relacionadas, para preparar la entrega al contador. La carga de archivos, almacenamiento
  seguro de escaneos y exportación Excel/PDF aún no están implementados. El pago se registra como movimiento
  central, separado de caja/ventas de la ubicación.

> Los comprobantes son **internos**: tienen numeración, productos y total, pero **no son facturas con validez ante el SIN**.
> Para eso hay que conectar un sistema de facturación habilitado (paso posterior).
> Las clasificaciones iniciales (Medicamentos = factura, resto = boleta) son una suposición: corrígelas en `/categories`.

### Jerarquía disponible en la API

- `POST /stores` crea un negocio/Tienda y su ubicación matriz. Acepta `name`, `address`, `legal_name` y `nit`;
  el NIT es opcional, se almacena como texto y no se valida contra el SIN.
- `POST /stores/{store_id}/branches` crea una sucursal operativa con el mismo `business_id` de la Tienda matriz.
- `GET /businesses` y `PATCH /businesses/{business_id}` permiten al administrador central consultar y actualizar
  los datos del negocio. La Central no se crea como negocio.
- Cada sucursal tiene `store_id` propio para stock y asignación de usuarios. El catálogo/precio aún es global y
  está pendiente de separarse por negocio; la meta acordada es compartirlo entre matriz y sucursales del mismo negocio.

### Flujo disponible de solicitudes y compras

1. Una persona encargada de la ubicación crea `POST /procurement/stock-requests`; Central consulta
   `GET /procurement/stock-requests` y usa `/approve` o `/reject`.
2. Central crea una orden en `POST /procurement/orders`, con el destino en cada línea. Cuando proviene de una
   solicitud aprobada, la línea incluye `stock_request_line_id`; el servidor valida destino, producto y cantidad
   aprobada restante.
3. La orden nace en borrador. Central registra la decisión con `POST /procurement/orders/{id}/approve`; solo
   después puede enviarla a la distribuidora con `/place`.
4. Central registra la revisión física con `/orders/{id}/receipts`, indicando cantidad recibida y aceptada por lote.
   Las diferencias/rechazos requieren motivo; solo lo aceptado suma al stock central.
5. Se registra cada factura del proveedor en `/orders/{id}/invoices` con `store_id` y `buyer_nit`. Central registra
   los pagos en `/invoices/{id}/payments`. Las facturas y recepciones mensuales se consultan en
   `/accounting/monthly?year=...&month=...&store_id=...`.
6. Central distribuye lo aceptado con `/order-lines/{line_id}/dispatch`. El destino queda fijado por la línea
   de compra y no puede cambiarse durante el despacho.

Los endpoints registran metadata/referencias; no cargan ni verifican archivos reales de factura, no conectan con
el banco ni emiten documentos ante el SIN. La asignación contable y el tratamiento de compras para negocios sin
NIT deben confirmarse con el contador antes de producción.

### Monitoreo del Dueño

`GET /reports/central-dashboard` (solo `admin`) entrega el resumen diario consolidado y el detalle por Tienda y
Sucursal: ventas, stock bajo, personal activo, solicitudes pendientes, saldo de facturas de compra y órdenes por
estado. Devuelve también qué secciones aún no existen (`cash_and_shift_closures`, estado SIN, sincronización
offline y registro de controlados) para no presentar datos incompletos como si fueran cero. Es el contrato API
para una futura pantalla web de Central; esta API todavía no está conectada a una interfaz gráfica.


| Módulo | Funciones |
|---|---|
| Negocios y ubicaciones | Tiendas con NIT opcional, sucursales que heredan negocio/NIT, stock y usuarios por ubicación |
| Clasificaciones | Definen factura o boleta; cambios solo del dueño y auditados |
| Usuarios | Roles `admin` / `encargado` / `vendedor` ligados a una tienda; clave temporal obligatoria de cambiar |
| Productos | Catálogo todavía común: código, clasificación obligatoria, precio, receta, controlado, stock mínimo |
| Inventario | Stock por tienda: ingreso por lote con vencimiento, ajustes con motivo, historial de movimientos |
| Ventas | **FEFO** (sale primero el lote que vence antes), no vende vencidos, descuento repartido entre comprobantes, anulación con devolución de stock |
| Reportes | Stock bajo, por vencer, resumen de ventas por fecha, medio de pago y tipo de comprobante, top productos; consolidado por tienda para el dueño |
| Auditoría | Registro de logins, ventas, anulaciones, cambios de precio y de stock |

Dinero en **centavos enteros** (Bs): `250` = Bs 2,50. Nunca floats.
Las fechas/horas se guardan en UTC; "hoy", los vencimientos y los reportes por día usan la hora del negocio (`FARMACIA_TZ_OFFSET_HOURS`, Bolivia = -4). Quien muestre horas en una pantalla debe convertir de UTC a hora local.

## Flujo básico

```bash
# 1. login
curl -X POST localhost:8000/auth/login -d "username=admin&password=TU_CLAVE"
# 2. producto -> lote -> venta (usa el token como Bearer)
GET  /categories         (ver los ids de las clasificaciones)
POST /products            {"code":"TEST-SKU-001","name":"Producto de prueba","category_id":1,"price_cents":250,"min_stock":20}
POST /inventory/batches   {"store_id":1,"product_id":1,"batch_number":"LOTE-TEST-001","expiry_date":"2027-12-31","quantity":100}
POST /sales               {"store_id":1,"items":[{"product_id":1,"quantity":2}],"payment_method":"efectivo"}
# El dueño indica store_id; encargado y vendedor usan siempre la suya (si piden otra: 403).
```

## Seguridad implementada (y dónde mirarla)

| Medida | Archivo |
|---|---|
| Contraseñas con Argon2id, política de 12+ caracteres, rehash automático | `security.py` |
| JWT con algoritmo fijo, expiración, y revocación (`token_version`): logout, cambio de clave, desactivación o cambio de rol cierran sesiones | `security.py`, `deps.py` |
| Bloqueo de cuenta tras 5 fallos (15 min) + límite por IP en login | `routers/auth.py` |
| Mismo mensaje de error y tiempo similar para usuario inexistente (anti-enumeración) | `routers/auth.py` |
| Control de acceso por rol **y por tienda** en cada endpoint; el vendedor solo ve sus ventas, el encargado las de su tienda (anti-IDOR, 404 uniforme) | `deps.py`, `services.py`, `routers/sales.py` |
| El tipo de comprobante y el precio salen de la base de datos, nunca del cliente | `routers/sales.py` |
| Numeración correlativa atómica por tienda y tipo | `services.py` |
| Validación estricta (`extra="forbid"`, límites) → anti mass-assignment | `schemas.py` |
| Precio y totales siempre calculados en el servidor | `routers/sales.py` |
| UPDATE atómico de stock: no se puede sobrevender con ventas simultáneas | `routers/sales.py`, `routers/inventory.py` |
| SQL parametrizado (ORM) y comodines de búsqueda escapados | `routers/products.py` |
| Auditoría sin secretos; clave de la app obligatoria (falla cerrado) | `audit.py`, `config.py` |
| Cabeceras de seguridad, CORS cerrado por defecto, `/docs` apagado en producción, TrustedHost | `main.py` |

## Para ponerlo en tu servidor

1. Detrás de HTTPS (nginx o Caddy). Con proxy: `uvicorn ... --proxy-headers --forwarded-allow-ips=IP_DEL_PROXY`.
2. `FARMACIA_ENV=production`, `FARMACIA_ALLOWED_HOSTS=tudominio.com`, clave en variable de entorno (nunca en el código ni en git).
3. Base de datos: SQLite sirve para una sola farmacia pequeña. Para más, PostgreSQL (`FARMACIA_DATABASE_URL`) y migraciones con Alembic.
4. El límite de login en memoria vale para un solo proceso; con varios workers pon el límite en el proxy o en Redis.
5. Copias de seguridad diarias de la base de datos, probadas con una restauración real.
6. Firewall: solo 80/443 (y SSH con llave).

## Límites que debes conocer

- Las tiendas aún **no se transfieren mercadería** entre sí (se puede agregar como módulo).
- Anular una venta devuelve el stock y marca la venta, pero la anulación de una factura real ante el SIN es otro trámite.
- No hay interfaz gráfica todavía (próximo paso: app de celular y páginas web).
- No hay 2FA, ni recuperación de clave por correo (el admin resetea).
- No hay facturación fiscal (SIN/Facturación en línea): las "ventas" son registros internos.
- Los tokens duran 30 min y no hay refresh token: al expirar hay que volver a iniciar sesión.
- La normativa de medicamentos controlados en Bolivia (libros de registro, AGEMED) debe validarla quien corresponda; aquí solo se exige receta y cliente.

## Ejercicios para practicar seguridad

1. Intenta evadir cada prueba de `tests/test_api.py` y comprueba por qué falla.
2. Ataca tu propia API con Burp Suite o OWASP ZAP; revisa el OWASP API Security Top 10.
3. Quita `algorithms=[...]` de `decode_access_token` en una rama y escribe un test que lo explote.
4. Lanza dos ventas simultáneas del último stock (hilos o `ab`) y confirma que solo una pasa.
5. Añade 2FA (TOTP) o refresh tokens rotativos.
