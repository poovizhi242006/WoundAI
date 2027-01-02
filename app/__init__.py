import os
import secrets

from flask import Flask, abort, request, session
from flask_bcrypt import Bcrypt
from flask_login import LoginManager
from flask_sqlalchemy import SQLAlchemy

db = SQLAlchemy()
bcrypt = Bcrypt()
login_manager = LoginManager()


def create_app(config_object="config.Config", **overrides):
    app = Flask(__name__)
    app.config.from_object(config_object)
    app.config.update(overrides)
    os.makedirs(app.config["UPLOAD_FOLDER"], exist_ok=True)

    db.init_app(app)
    bcrypt.init_app(app)
    login_manager.init_app(app)
    login_manager.login_view = "auth.login"
    login_manager.login_message_category = "info"
    login_manager.login_message = None   # no "Please log in" pop-up: the sign-in page already says what to do

    from .auth import bp as auth_bp
    from .chat import bp as chat_bp
    from .portal import bp as portal_bp
    from .routes import bp as main_bp

    app.register_blueprint(auth_bp)
    app.register_blueprint(main_bp)
    app.register_blueprint(portal_bp)
    app.register_blueprint(chat_bp)
    from .treatment import bp as care_bp

    app.register_blueprint(care_bp)
    from .journal import bp as journal_bp

    app.register_blueprint(journal_bp)
    from .settings import bp as settings_bp

    app.register_blueprint(settings_bp)
    from .reminders import bp as reminders_bp

    app.register_blueprint(reminders_bp)
    from .notifications import bp as notif_bp
    from .support import bp as support_bp, staff_bp

    app.register_blueprint(notif_bp)
    app.register_blueprint(support_bp)
    app.register_blueprint(staff_bp)
    from .family import bp as family_bp, RELATIONS, SEXES, active_patient, people

    app.register_blueprint(family_bp)

    @app.context_processor
    def _family_ctx():
        def family():
            from flask_login import current_user
            if not current_user.is_authenticated or current_user.role != "patient":
                return {"people": [], "active": None}
            return {"people": people(), "active": active_patient()}
        return {"family": family, "family_relations": RELATIONS, "family_sexes": SEXES}
    _install_csrf(app)
    _install_filters(app)

    with app.app_context():
        from . import models  # noqa: F401  (register tables)

        db.create_all()
        _add_missing_columns()

    from .analysis.segmentation import WoundSegmenter

    app.extensions["segmenter"] = WoundSegmenter(app.config.get("UNET_WEIGHTS"))
    return app


def _add_missing_columns():
    """Tiny forward-only migration: add columns introduced after a database was created."""
    from sqlalchemy import inspect, text

    wanted = {
        "users": {"firebase_uid": "VARCHAR(128)"},
        "scans": {
            "calibrated": "BOOLEAN DEFAULT 0",
            "ai_analysis": "TEXT",
            "ai_model": "VARCHAR(80)",
            "ai_analyzed_at": "DATETIME",
            "parent_id": "INTEGER REFERENCES scans(id)",
            "scale_source": "VARCHAR(20)",
            "wound_check": "VARCHAR(20)",
            "wound_check_at": "DATETIME",
            "scale_confirmed_at": "DATETIME",
            "excluded_from_tracking": "BOOLEAN NOT NULL DEFAULT 0",
            "excluded_at": "DATETIME",
            "excluded_by": "INTEGER REFERENCES users(id)",
        },
        "scaffold_treatments": {
            "dressing_type": "VARCHAR(120)", "performed_by": "VARCHAR(120)", "observations": "TEXT",
            "next_due": "DATE", "next_status": "VARCHAR(20)", "archived": "BOOLEAN DEFAULT 0", "updated_at": "DATETIME",
        },
        "medications": {
            "wound_id": "INTEGER REFERENCES wounds(id)", "route": "VARCHAR(60)", "end_date": "DATE", "notes": "TEXT",
            "archived": "BOOLEAN DEFAULT 0", "updated_at": "DATETIME",
            "category": "VARCHAR(20)", "adherence": "VARCHAR(20)", "stop_reason": "VARCHAR(20)",
        },
        "treatments": {"frequency": "VARCHAR(80)", "instructions": "TEXT"},
        "care_reminders": {
            "snoozed_until": "DATETIME", "description": "TEXT", "repeat": "VARCHAR(10) DEFAULT 'none'",
            "repeat_every": "INTEGER DEFAULT 1", "repeat_days": "VARCHAR(20)", "end_on": "DATE",
            "status": "VARCHAR(12) DEFAULT 'active'", "paused_on": "DATE", "cancelled_at": "DATETIME",
            "original_due_on": "DATE", "original_due_time": "VARCHAR(5)", "tz": "VARCHAR(64)",
            "notify": "BOOLEAN DEFAULT 1", "source": "VARCHAR(12) DEFAULT 'self'", "parent_id": "INTEGER",
        },
        "patients": {"relation": "VARCHAR(30)", "age_years": "INTEGER", "age_on": "DATE"},
        "user_preferences": {"timezone": "VARCHAR(64)", "browser_alerts": "BOOLEAN DEFAULT 0", "demo_mode": "BOOLEAN NOT NULL DEFAULT 0"},
    }
    insp = inspect(db.engine)
    with db.engine.begin() as conn:
        for table, cols in wanted.items():
            have = {c["name"] for c in insp.get_columns(table)}
            for name, ddl in cols.items():
                if name not in have:
                    conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}"))


def _install_csrf(app):
    """Minimal session-based CSRF protection for every state-changing request."""

    def csrf_token():
        if "_csrf" not in session:
            session["_csrf"] = secrets.token_hex(16)
        return session["_csrf"]

    app.jinja_env.globals["csrf_token"] = csrf_token
    app.jinja_env.globals["firebase_config"] = (
        app.config.get("FIREBASE_CONFIG") if (app.config.get("FIREBASE_CONFIG") or {}).get("apiKey") else None
    )
    app.jinja_env.globals["ai_enabled"] = lambda: bool(app.config.get("OPENROUTER_API_KEY"))

    @app.before_request
    def _check_csrf():
        if app.config.get("CSRF_DISABLED"):
            return
        if request.method in ("POST", "PUT", "PATCH", "DELETE"):
            sent = request.form.get("csrf_token") or request.headers.get("X-CSRF-Token") or ""
            if not secrets.compare_digest(sent, session.get("_csrf", "")):
                abort(400, description="Invalid or missing CSRF token. Reload the page and try again.")


def _install_filters(app):
    @app.template_filter("num")
    def num(value, digits=1):
        if value is None:
            return "—"
        return f"{value:.{digits}f}"

    @app.template_filter("datefmt")
    def datefmt(value, fmt="%d %b %Y"):
        if not value:
            return "—"
        if "%I" in fmt or "%p" in fmt:   # 12-hour clock without a leading zero: "4:27 PM"
            h = getattr(value, "hour", 0)
            fmt = fmt.replace("%I", str(h % 12 or 12)).replace("%p", "AM" if h < 12 else "PM")
        return value.strftime(fmt)

    @app.url_defaults
    def _static_version(endpoint, values):
        """?v=<file time> on CSS/JS links, so browsers load a changed file without needing Ctrl+F5."""
        if endpoint == "static" and "filename" in values and "v" not in values:
            path = os.path.join(app.static_folder, values["filename"])
            # files only: a folder link (e.g. img/scaffold/ + a file name added in the template) must stay as it is
            if os.path.isfile(path):
                values["v"] = int(os.path.getmtime(path))

    from .analysis.segmentation import review_message

    app.add_template_filter(review_message, "review_message")  # why an outline was not measured
    from .analysis.plain import plain_review_message

    app.add_template_filter(plain_review_message, "review_message_plain")  # the same, in simple words
