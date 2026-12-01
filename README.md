# Mayan | Contabilidad de Propinas POS

Módulo `mayan_pos_tip_accounting` para **Odoo 18**, versión `18.0.1.0.2`.
Depende de `point_of_sale` y del módulo existente `pos_utilidades`.

Contabiliza las propinas **en el mismo asiento de la factura de cliente generada
desde el POS**. Reutiliza el producto de propina
seleccionado en el POS (`tip_product_id`) y el cálculo de `pos_utilidades`.
No crea productos, cuentas contables, impuestos ni porcentajes de propina.

## Configuración

1. Instalar el módulo junto a `pos_utilidades`.
2. En **Punto de venta > Configuración > Ajustes**, seleccionar el POS.
3. En **Pago > Propinas**, debajo de **Producto Propina**, seleccionar
   **Cuenta de propinas por pagar**.
4. Seleccionar una cuenta activa de tipo **Pasivos corrientes**, de la compañía
   del POS. La cuenta no debe ser de tipo **Por pagar**: Odoo reserva ese tipo
   para proveedores y no lo admite en una factura de venta.
5. En **Cuenta de ingresos** del producto de propina, usar la misma cuenta de
   pasivo del POS para conservar el asiento nativo de Mayan. Si el producto
   usa una cuenta de tipo **Ingresos** u **Otros ingresos**, el módulo necesita
   una cuenta de gasto en el producto o su categoría para generar el asiento
   adicional. Se aplica la posición fiscal correspondiente.

La cuenta por pagar se guarda por POS en `pos.config.tip_payable_account_id`.
Restaurante, Rancho y Piscina pueden seleccionar la misma cuenta. Se configura
con la sesión cerrada. Dejarla vacía desactiva el registro adicional para las
nuevas facturas de ese POS; las devoluciones conservan las cuentas originales.

El campo hereda directamente de la vista estándar
del POS. Se muestra con **Propinas** habilitado, incluso si la vista de ajustes
de `pos_utilidades` está desactivada. Después de desplegar esta versión, actualizar
`mayan_pos_tip_accounting` en la base de datos y recargar los ajustes del POS.

El porcentaje existente `porcentaje_maximo_propina`, su campo en ajustes
`pos_porcentaje_maximo_propina` y el cálculo al solicitar **Cuenta** o pasar a
**Pago** pertenecen a `pos_utilidades`. Este módulo contabiliza el importe
efectivamente facturado y no vuelve a calcular ese porcentaje.

## Registro contable

Cuando la línea de propina ya contabiliza el importe en la cuenta de pasivo
configurada en el POS, se conserva el asiento nativo. Por ejemplo, un crédito
de Q1.16 a `211402 PROPINAS POR PAGAR PERSONAL MGC` queda registrado una sola
vez, en la línea de propina de la factura. Las devoluciones del POS de una
factura registrada así conservan la cuenta del asiento original.

Si la línea de propina usa una cuenta de **Ingresos** u **Otros ingresos**,
el módulo agrega el gasto y el pasivo por separado. En una propina de **Q10.00**
con 12 % de IVA incluido, la línea reconoce **Q8.93** de ingreso y **Q1.07** de
impuesto. El módulo agrega los siguientes apuntes.

| Cuenta | Debe | Haber |
| --- | ---: | ---: |
| Gasto de propinas | Q8.93 | |
| Propinas por pagar | | Q8.93 |

Se toma directamente el importe sin impuestos de la línea de factura,
incluidos descuentos, signos, redondeos y conversión de moneda de Odoo.
Las líneas adicionales aparecen en **Apuntes contables** y no alteran el
total de la factura, el IVA, el saldo del cliente ni los productos facturados.
No se asigna producto a esos apuntes para que los reportes personalizados no
los cuenten como ventas adicionales de propinas.

Si la línea de propina apunta a una cuenta de pasivo diferente a la seleccionada
en el POS, Odoo solicita revisar la configuración antes de publicar la factura.

## Alcance y devoluciones

- Se aplica al publicar facturas de cliente originadas en el POS configurado.
- Las ventas sin factura no generan este registro adicional al cerrar la
  sesión. Si se facturan posteriormente, se registra en esa factura.
- Las devoluciones desde el POS y las notas de crédito vinculadas revierten
  únicamente la propina incluida en la devolución.
- Cada factura conserva internamente el producto y las cuentas utilizados.
  Cambiar posteriormente la configuración del POS no cambia su devolución.
- Al volver una factura a borrador, Odoo elimina los apuntes adicionales;
  al publicarla otra vez se regeneran con los importes vigentes.
- Duplicar manualmente una factura no convierte la copia en una factura POS.
- La instalación no modifica facturas históricas. No se crean devoluciones
  de gasto/pasivo para facturas antiguas que no tuvieron ese registro.
- Funciona con o sin contabilidad anglosajona y no requiere `account_accountant`.

## Instalación

La raíz de este repositorio es la raíz del addon. Colocarlo en una carpeta
llamada `mayan_pos_tip_accounting` dentro de la ruta de addons, junto a
`pos_utilidades`. Reiniciar Odoo, actualizar la lista de aplicaciones e instalar
**Mayan | Contabilidad de Propinas POS**.

Instalación por consola, con los parámetros de conexión y addons del entorno:

```sh
odoo-bin -d BASE_PRUEBAS -i mayan_pos_tip_accounting --stop-after-init
```

Para actualizar una instalación existente, usar `-u` en lugar de `-i`.

## Validación

Pruebas de lógica sin servidor ni base de datos:

```sh
python3 tests/test_standalone.py
```

Estas pruebas ejecutan los métodos del addon con registros en memoria y
verifican importes, signos, selección de cuentas, conservación de la
configuración original y exclusión de operaciones ajenas. No sustituyen
las pruebas del ORM y los impuestos reales de Odoo.

Pruebas de integración en una base **de pruebas** de Odoo 18:

```sh
odoo-bin -d BASE_PRUEBAS -i mayan_pos_tip_accounting --test-enable \
  --test-tags /mayan_pos_tip_accounting --stop-after-init
```

La suite comprueba facturas con IVA incluido, saldos, apuntes equilibrados,
devoluciones completas y parciales, reinicio a borrador, duplicados, distintas
monedas, selección por POS y rechazo de cuentas de otra compañía.

Antes de activarlo en el entorno final, validar en una copia de Mayan una
factura con propina, una devolución y el resultado FEL/libro fiscal de sus
personalizaciones. El módulo reutiliza los impuestos configurados en Odoo;
no cambia las reglas de la localización fiscal.

Referencias de compatibilidad:

- [Generación de facturas POS en Odoo 18](https://github.com/odoo/odoo/blob/18.0/addons/point_of_sale/models/pos_order.py).
- [Ciclo de apuntes adicionales, borrador y reversión](https://github.com/odoo/odoo/blob/18.0/addons/stock_account/models/account_move.py).
- [Validación de cuentas en facturas](https://github.com/odoo/odoo/blob/18.0/addons/account/models/account_move_line.py).
