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

Pruebas: `python -m pytest -q` (43 pruebas, incluyen casos de ataque y de aislamiento entre tiendas).
GitHub Actions ejecuta estas pruebas automáticamente en cada push y pull request.

## ⚠️ Si ya tenías la versión anterior
Esta versión cambia la estructura de la base de datos. Cierra el servidor, **borra los archivos `farmacia.db*`**
(solo tenías datos de prueba), y vuelve a ejecutar `python -m app.cli create-admin --username admin`.
El comando ahora también crea una tienda inicial y las clasificaciones base, que luego editas desde el sistema.

## Cómo funciona el negocio

- **Un solo NIT** (el de la farmacia) para todas las tiendas.
- **Tiendas:** cada una tiene su stock, sus ventas y su numeración. El dueño las ve juntas o por separado.
- **Clasificaciones:** cada producto **debe** tener una al registrarlo (ej. Medicamentos → factura; Cuidado personal, Mamaderas y bebé, Otros → boleta).
  La clasificación decide el comprobante. Solo el dueño cambia clasificaciones y precios, y queda auditado.
- **Venta mixta:** el cliente ve un solo total, pero al cobrar el sistema genera **una factura** (productos facturables)
  y **una boleta** (el resto), cada una con su número correlativo por tienda.
- **Roles:** `admin` (dueño: todas las tiendas), `encargado` (su tienda: inventario, reportes, anular ventas), `vendedor` (vende y ve sus ventas).

> Los comprobantes son **internos**: tienen numeración, productos y total, pero **no son facturas con validez ante el SIN**.
> Para eso hay que conectar un sistema de facturación habilitado (paso posterior).
> Las clasificaciones iniciales (Medicamentos = factura, resto = boleta) son una suposición: corrígelas en `/categories`.


| Módulo | Funciones |
|---|---|
| Tiendas | Alta de tiendas (cada una con sus contadores de factura y boleta), activar/desactivar |
| Clasificaciones | Definen factura o boleta; cambios solo del dueño y auditados |
| Usuarios | Roles `admin` / `encargado` / `vendedor` ligados a una tienda; clave temporal obligatoria de cambiar |
| Productos | Catálogo común: código, clasificación obligatoria, precio, receta, controlado, stock mínimo |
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
POST /products            {"code":"PARA500","name":"Paracetamol 500 mg","category_id":1,"price_cents":250,"min_stock":20}
POST /inventory/batches   {"store_id":1,"product_id":1,"batch_number":"L1","expiry_date":"2027-12-31","quantity":100}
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
