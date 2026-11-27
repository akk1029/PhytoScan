"""
wsgi.py — the production entry point.

    gunicorn -c gunicorn.conf.py wsgi:app

Creating the app here (not in app.py) keeps `import app` cheap for tests and
CLI commands, which should not load every model.
"""

from app import create_app

app = create_app()
