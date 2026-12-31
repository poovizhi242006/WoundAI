import secrets

from flask import Blueprint, current_app, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required, login_user, logout_user

from . import bcrypt, db
from .models import User

bp = Blueprint("auth", __name__)


@bp.route("/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated:
        return redirect(url_for("main.dashboard"))
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        user = User.query.filter_by(email=email).first()
        if user and bcrypt.check_password_hash(user.password_hash, request.form.get("password", "")):
            login_user(user, remember=bool(request.form.get("remember")))
            return redirect(_safe_next(request.args.get("next", "")))
        if user is not None:
            from .notifications import failed_sign_in

            failed_sign_in(user)
        flash("Incorrect email or password.", "error")
    return render_template("login.html")


@bp.route("/register", methods=["GET", "POST"])
def register():
    if current_user.is_authenticated:
        return redirect(url_for("main.dashboard"))
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        role = "doctor" if request.form.get("role") == "doctor" else "patient"
        if not name or "@" not in email:
            flash("Enter your name and a valid email address.", "error")
        elif len(password) < 8:
            flash("Password must be at least 8 characters.", "error")
        elif User.query.filter_by(email=email).first():
            flash("An account with that email already exists.", "error")
        else:
            user = User(
                name=name,
                email=email,
                role=role,
                password_hash=bcrypt.generate_password_hash(password).decode(),
            )
            db.session.add(user)
            db.session.commit()
            login_user(user)
            flash(f"Welcome, {user.name}.", "success")
            return redirect(url_for("main.dashboard"))
    return render_template("register.html")


def _safe_next(nxt):
    return nxt if isinstance(nxt, str) and nxt.startswith("/") and not nxt.startswith("//") else url_for("main.dashboard")


def verify_firebase_id_token(token):
    """Verify a Firebase ID token's signature, audience and issuer. Returns its claims."""
    from google.auth.transport import requests as google_requests
    from google.oauth2 import id_token

    project_id = (current_app.config.get("FIREBASE_CONFIG") or {}).get("projectId")
    if not project_id:
        raise ValueError("Firebase is not configured on the server.")
    claims = id_token.verify_firebase_token(
        token,
        google_requests.Request(),
        audience=project_id,
        clock_skew_in_seconds=current_app.config.get("FIREBASE_CLOCK_SKEW_SECONDS", 60),
    )
    if not claims or claims.get("iss") != f"https://securetoken.google.com/{project_id}":
        raise ValueError("Token was not issued for this Firebase project.")
    return claims


@bp.route("/auth/google", methods=["POST"])
def google_login():
    """Exchange a Firebase (Google sign-in) ID token for an app session."""
    payload = request.get_json(silent=True) or {}
    token = payload.get("id_token")
    if not token or not isinstance(token, str):
        return jsonify(error="Missing Google sign-in token."), 400
    try:
        claims = verify_firebase_id_token(token)
    except Exception as exc:  # invalid / expired token, network failure fetching Google certs
        current_app.logger.warning("Google sign-in rejected: %s", exc)
        if "too early" in str(exc) or "expired" in str(exc).lower():
            return jsonify(error="Google sign-in failed because this computer's clock is wrong. "
                                 "Sync it (Windows: Settings → Time & language → Date & time → Sync now), "
                                 "then try again."), 401
        return jsonify(error="Google sign-in could not be verified. Please try again."), 401

    provider = (claims.get("firebase") or {}).get("sign_in_provider")
    email = (claims.get("email") or "").strip().lower()
    if provider != "google.com" or not email or not claims.get("email_verified"):
        return jsonify(error="A verified Google account email is required."), 401

    uid = claims.get("user_id") or claims.get("sub")
    user = User.query.filter_by(firebase_uid=uid).first()
    if not user:
        user = User.query.filter_by(email=email).first()
        if user:  # existing email/password account: link it to this Google account
            user.firebase_uid = uid
            from .notifications import account_event

            account_event(user, "google_linked", "Google sign-in linked to your account",
                          "Your account can now also be opened with Google sign-in. If you didn't do this, change "
                          "your password in Settings and contact support.", priority="important", icon="key",
                          url="/my/settings#account", action="Account security", key=f"google_linked:{user.id}:{uid}")
        else:
            user = User(
                name=(claims.get("name") or email.split("@")[0])[:120],
                email=email,
                role="patient",
                firebase_uid=uid,
                # Google-only account: random unusable password (they can still sign in with Google).
                password_hash=bcrypt.generate_password_hash(secrets.token_urlsafe(32)).decode(),
            )
            db.session.add(user)
        db.session.commit()
    login_user(user, remember=True)
    flash(f"Signed in as {user.name}.", "success")
    return jsonify(redirect=_safe_next(payload.get("next")))


@bp.route("/logout", methods=["POST"])
@login_required
def logout():
    logout_user()
    return redirect(url_for("auth.login"))
