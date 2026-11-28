"""
PhytoScan — rice leaf disease detection with sourced, local advice.

    phytoscan.factory    builds the Flask app (create_app)
    phytoscan.api        HTTP routes, one Blueprint per area
    phytoscan.services   the business rules
    phytoscan.database   models, queries, reference data
    phytoscan.ml         loading and running the trained models

create_app is loaded on first use, so the training scripts can import
phytoscan.ml without installing the web stack.
"""


def __getattr__(name):
    if name == "create_app":
        from phytoscan.factory import create_app
        return create_app
    raise AttributeError(f"module 'phytoscan' has no attribute {name!r}")
