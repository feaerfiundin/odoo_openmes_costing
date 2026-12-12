> **Archiviato.** Questo progetto ora è in [feaerfiundin/odoo-modules](https://github.com/feaerfiundin/odoo-modules) (cartella openmes_costing). Questo repository non è più aggiornato.

# OpenMES Costing (Odoo 18)

Odoo module that uses the production cost OpenMES reports for every finished
work order to keep **product costs up to date** and to **find production
anomalies**. It needs the
[OpenMES Connector](https://github.com/feaerfiundin/OpenMES-Odoo-integration)
(`openmes_connector`), whose settlement (cost per work order) is its data source.

## What it does

### 1. Product cost from the median

For each product, over a sliding window (6 months by default), the module
computes the **median** and the **mean** of the unit cost
(*total cost ÷ produced quantity*) of its settled work orders. The **median**
becomes the product's cost (`standard_price`), because a few bad orders cannot
move it.

Counted: orders with a settlement, a cost greater than zero, a produced
quantity, completed in the window, in the company currency (OpenMES amounts are
never converted; *Ignore currency* in the settings overrides this).

The recomputation runs **every time the settlement of an order of the product is
fetched**. What it does with the result depends on the number of orders `n`:

| Orders in the window | Change vs the current cost | Result |
|---|---|---|
| n ≤ 3 | any | **proposed** to a manager |
| 4 ≤ n ≤ 5 | within ±3% | applied automatically |
| 4 ≤ n ≤ 5 | beyond ±3% | proposed |
| n ≥ 6 | within ±5% | applied automatically |
| n ≥ 6 | beyond ±5% | proposed |
| any | product has no cost yet | proposed |

All the numbers are settings (**Sales > OpenMES > Costs > Settings**). A proposal
is a record in **Cost updates** with a *To approve* activity for a manufacturing
manager, who approves or rejects it (*Approve* writes the cost). There is one
proposal per product: a new order refreshes it. Every applied change is kept in
the log with the orders it rested on and posted in the chatter.

### 2. Back to OpenMES

The connector sends the product cost to OpenMES as the **price of a material**.
So when a product that is a **component** of another product changes cost, the
module sends it at once (`_sync_materials`), otherwise the next daily sync does.
A finished product that is not a component has no price in OpenMES: its cost
stays in Odoo. The cycle closes through the components: a semi-finished product's
new cost enters the material cost of the product that uses it, in the orders to
come.

### 3. Analysis and anomalies (Sales > OpenMES > Costs)

| Menu | What |
|---|---|
| **Cost analysis** | pivot, graph and list over the settled orders: unit cost by product and month, material / labour / additional split, scrap rate |
| **Anomalies** | the orders whose unit cost is far from their product's median, with the main driver (materials, labour, additional costs — machines and energy) and the **extra cost** they caused |
| **Product costs** | per product: orders, median, mean, spread, minimum, maximum, current cost, change, anomalies |
| **Cost updates** | the log and the proposals |

**Anomaly rule.** For the orders in the window, with at least *Orders needed to
judge* (5) orders of the product: robust deviation
`z = (unit cost − median) / max(1.4826 × MAD, 2% × median)`, where MAD is the
median absolute deviation. An order is an anomaly when `|z|` exceeds the
*Anomaly threshold* (3). *Extra cost* of an anomaly above the median is
`(unit cost − median) × produced`. The *main driver* is the cost component (per
unit) that rose most above its own median.

## Requirements

Odoo 18 with `openmes_connector`, `mail`; PostgreSQL (the reports are SQL views
using `percentile_cont`).

## Install

Put `openmes_costing` in the addons path, update the apps list and install
**OpenMES Costing**.

## Tests

```bash
./run-tests.sh        # on a throwaway database of the Odoo test stack
```

## License

LGPL-3.
