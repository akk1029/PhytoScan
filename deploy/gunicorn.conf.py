"""
deploy/gunicorn.conf.py — production server settings (Linux / Docker).

One worker on purpose: every worker process loads every enabled model, so
two workers need twice the memory. Threads handle concurrent requests
inside that one process. Scale out with more containers, not more workers.
"""

import os

bind = f"0.0.0.0:{os.environ.get('PORT', '8000')}"
workers = int(os.environ.get("WEB_WORKERS", "1"))
threads = int(os.environ.get("WEB_THREADS", "4"))
worker_class = "gthread"
# Loading models and the first Grad-CAM can be slow on a small CPU.
timeout = int(os.environ.get("WEB_TIMEOUT", "120"))
graceful_timeout = 30
accesslog = "-"
errorlog = "-"
loglevel = os.environ.get("LOG_LEVEL", "info").lower()
