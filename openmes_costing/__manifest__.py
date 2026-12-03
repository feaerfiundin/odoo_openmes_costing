{
    "name": "OpenMES Costing",
    "summary": "Median and mean production cost per product from OpenMES, automatic cost updates and cost analysis",
    "description": """
Uses the production cost that OpenMES reports for every finished work order
(the settlement fetched by the OpenMES Connector) to keep the cost of the
products up to date and to find production anomalies.

* The median and the mean unit cost of each product over a sliding window of
  work orders (6 months by default).
* The median becomes the product cost: applied automatically when the change
  is small, proposed to a manager when it is not, by rules that depend on how
  many orders the median rests on. Every change is logged.
* A component's new cost reaches OpenMES at once, as the material price.
* Cost analysis (pivot, graph, list) and an anomaly report: orders far from the
  median of their product, the cost component that moved and the extra cost.
""",
    "version": "18.0.1.0.0",
    "category": "Manufacturing",
    "author": "Feaer User",
    "license": "LGPL-3",
    "depends": ["openmes_connector", "mail"],
    "data": [
        "security/openmes_costing_security.xml",
        "security/ir.model.access.csv",
        "views/openmes_costing_config_views.xml",
        "views/openmes_cost_update_views.xml",
        "views/openmes_cost_analysis_views.xml",
        "views/openmes_costing_menus.xml",
    ],
    "installable": True,
    "application": False,
}
