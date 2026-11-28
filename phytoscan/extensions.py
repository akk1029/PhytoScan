"""Flask extensions, created once and bound to the app in create_app()."""

from flask import jsonify
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from flask_login import LoginManager
from flask_migrate import Migrate
from flask_wtf.csrf import CSRFProtect


migrate = Migrate()
limiter = Limiter(key_func=get_remote_address)
csrf = CSRFProtect()
login_manager = LoginManager()
login_manager.session_protection = "strong"


@login_manager.unauthorized_handler
def _unauthorized():
    return jsonify({"error": "not_signed_in", "message": "Sign in to continue."}), 401


@login_manager.user_loader
def _load_user(user_id: str):
    from phytoscan.database.models import User, db
    uid, _, version = str(user_id).partition(".")
    try:
        u = db.session.get(User, int(uid))
        wanted = int(version or 0)               # ids without a version are from before it existed
    except (TypeError, ValueError):
        return None
    if u is None or (u.session_version or 0) != wanted:
        return None
    return u
