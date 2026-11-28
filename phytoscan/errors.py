"""
phytoscan/errors.py — errors as JSON.

Services raise ApiError for anything the person should be told ("that field
does not exist"); register_error_handlers turns it, and every framework error,
into the same JSON shape.
"""

import logging

from flask import Flask, current_app, jsonify
from flask_wtf.csrf import CSRFError
from werkzeug.exceptions import HTTPException


logger = logging.getLogger(__name__)


class ApiError(Exception):
    """An expected failure with a code and message for the client."""

    def __init__(self, code: str, message: str, status: int = 400, **extra):
        super().__init__(message)
        self.code, self.message, self.status, self.extra = code, message, status, extra

    def response(self):
        return jsonify({"error": self.code, "message": self.message, **self.extra}), self.status


def register_error_handlers(app: Flask) -> None:
    """Every error leaves the server as JSON, never as an HTML error page."""

    @app.errorhandler(ApiError)
    def api_error(e):
        return e.response()

    @app.errorhandler(CSRFError)
    def csrf_failed(_e):
        return jsonify({"error": "csrf_failed",
                        "message": "Your session expired. Reload the page and try again."}), 400

    @app.errorhandler(413)
    def too_large(_e):
        mb = current_app.config["MAX_UPLOAD_MB"]
        return jsonify({"error": "file_too_large",
                        "message": f"That image is over {mb} MB. Use a smaller photo."}), 413

    @app.errorhandler(429)
    def rate_limited(e):
        return jsonify({"error": "rate_limited",
                        "message": "Too many attempts in a short time. Wait a minute and try again.",
                        "limit": str(getattr(e, "description", ""))}), 429

    @app.errorhandler(HTTPException)
    def http_error(e):
        return jsonify({"error": (e.name or "error").lower().replace(" ", "_"),
                        "message": e.description}), e.code

    @app.errorhandler(Exception)
    def unhandled(e):
        logger.exception("Unhandled error")
        return jsonify({"error": "server_error",
                        "message": "Something went wrong on the server."}), 500
