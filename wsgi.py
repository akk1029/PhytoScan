"""
wsgi.py — the production entry point.

    gunicorn -c deploy/gunicorn.conf.py wsgi:app

Creating the app here keeps importing the package cheap for tests and CLI
commands, which should not load every model.
"""

from phytoscan.factory import create_app

app = create_app()
