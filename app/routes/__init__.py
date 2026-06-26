"""
Shared route utilities.
Contains:
  - Auth decorators (login_required, admin_required, tenant_required)
  - Rate limiter decorator
  - Small helper functions used across multiple route files
"""
import time
import random
import string
from collections import defaultdict
from functools import wraps
from flask import session, redirect, url_for, flash, request, jsonify
from bson.objectid import ObjectId
from ..extensions import db


#  Auth decorators
def login_required(f):
    """Redirect to login if no user session."""
    @wraps(f)
    def inner(*args, **kwargs):
        if 'user_id' not in session:
            flash('Please login first', 'warning')
            return redirect(url_for('auth.login'))
        return f(*args, **kwargs)
    return inner


def admin_required(f):
    """Redirect if user is not a logged-in admin."""
    @wraps(f)
    def inner(*args, **kwargs):
        if 'user_id' not in session or session.get('role') != 'admin':
            flash('Property Manager access required', 'danger')
            return redirect(url_for('auth.login'))
        return f(*args, **kwargs)
    return inner


def tenant_required(f):
    """Redirect if user is not a logged-in tenant."""
    @wraps(f)
    def inner(*args, **kwargs):
        if 'user_id' not in session or session.get('role') != 'tenant':
            flash('Tenant access required', 'danger')
            return redirect(url_for('auth.login'))
        return f(*args, **kwargs)
    return inner


# Rate limiter
_rate_limits: dict = defaultdict(list)
_last_cleanup = time.time()


def rate_limit(max_calls, time_window):
    """Allow at most max_calls per time_window seconds per IP address."""
    def decorator(f):
        @wraps(f)
        def inner(*args, **kwargs):
            global _last_cleanup
            now = time.time()
            # Periodically clean up old entries
            if now - _last_cleanup > 300:
                cutoff = now - 3600
                for key in list(_rate_limits):
                    _rate_limits[key] = [t for t in _rate_limits[key] if t > cutoff]
                    if not _rate_limits[key]:
                        del _rate_limits[key]
                _last_cleanup = now

            ip   = request.remote_addr or 'unknown'
            key  = f"rl:{ip}:{f.__name__}"
            hits = [t for t in _rate_limits[key] if t > now - time_window]
            if len(hits) >= max_calls:
                return jsonify({'success': False,
                                'error': 'Too many requests. Please wait.'}), 429
            hits.append(now)
            _rate_limits[key] = hits
            return f(*args, **kwargs)
        return inner
    return decorator


# Convenience helpers
def current_admin_id():
    """Return the logged-in admin's ObjectId."""
    return ObjectId(session['user_id'])


def current_tenant_id():
    """Return the logged-in tenant's ObjectId."""
    return ObjectId(session['user_id'])


def generate_meter_number(meter_type: str, property_name: str) -> str:
    """Generate a unique meter number like 'LAK-W042', retrying on collision."""
    prefix  = property_name[:3].upper()
    lengths = {'water': 3, 'gas': 5, 'electricity': 7}
    length  = lengths.get(meter_type, 4)
    for _ in range(20):  # Up to 20 attempts before giving up
        digits  = ''.join(random.choices(string.digits, k=length))
        number  = f"{prefix}-{meter_type[0].upper()}{digits}"
        if not db.meters.find_one({'meter_number': number}):
            return number
    # Fallback: append a uuid fragment to guarantee uniqueness
    import uuid
    return f"{prefix}-{meter_type[0].upper()}{uuid.uuid4().hex[:length].upper()}"


def allowed_file(filename: str, file_stream=None) -> bool:
    """
    Return True if the file has an allowed extension AND its MIME type matches.
    Pass file_stream (a seekable file-like object) to enable MIME type checking
    via python-magic.  Falls back to extension-only check if magic is unavailable.
    """
    from flask import current_app
    ext = filename.rsplit('.', 1)[1].lower() if '.' in filename else ''
    if ext not in current_app.config['ALLOWED_EXTENSIONS']:
        return False

    if file_stream is not None:
        try:
            import magic
            header = file_stream.read(2048)
            file_stream.seek(0)
            mime = magic.from_buffer(header, mime=True)
            allowed_mimes = {
                'png': 'image/png',
                'jpg': 'image/jpeg',
                'jpeg': 'image/jpeg',
                'gif': 'image/gif',
                'pdf': 'application/pdf',
            }
            expected = allowed_mimes.get(ext)
            if expected and mime != expected:
                return False
        except ImportError:
            pass  # python-magic not installed; extension check is sufficient

    return True


def log_audit(admin_id, action, resource_type, status, details=None):
    """Write an audit log entry – logs a WARNING if the DB write fails."""
    from datetime import datetime
    import logging as _logging
    _logger = _logging.getLogger(__name__)
    try:
        db.audit_logs.insert_one({
            'admin_id':      admin_id,
            'action':        action,
            'resource_type': resource_type,
            'status':        status,
            'details':       details or {},
            'timestamp':     datetime.utcnow(),
        })
    except Exception as exc:
        _logger.warning("Audit log write failed (action=%s): %s", action, exc)
