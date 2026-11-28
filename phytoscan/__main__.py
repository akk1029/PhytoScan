"""
Run PhytoScan locally:  python -m phytoscan

Production runs gunicorn instead (wsgi.py, deploy/gunicorn.conf.py, Dockerfile).
"""

import os

from phytoscan.factory import create_app

if __name__ == "__main__":
    application = create_app()
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "5000"))
    print(f"PhytoScan starting on http://{host}:{port}  (APP_ENV={application.config['APP_ENV']})")
    # No reloader: it would start a second process and load every model twice.
    application.run(debug=application.config["DEBUG"], host=host, port=port, use_reloader=False)
