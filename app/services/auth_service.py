"""
Authentication business logic.
Functionss:
  - Validate login credentials -> return user dict or None
  - Register a new admin account
  - Generate and store a password-reset token
  - Validate and consume a password-reset token
"""
from datetime import datetime, timedelta
from werkzeug.security import check_password_hash, generate_password_hash
from itsdangerous import URLSafeTimedSerializer
from ..extensions import db
from ..models.user import user_model
import logging

logger = logging.getLogger(__name__)


def login_user(email, password):
    """
    Validate credentials.
    Returns the user dict on success, None on failure.
    """
    user = user_model.find_by_email(email)
    if user and check_password_hash(user['password'], password) and user.get('is_active', True):
        return user
    return None


def register_admin(email, password, full_name, phone):
    """
    Create a new admin account.
    Returns (inserted_id, error_message).
    error_message is None on success.
    """
    if user_model.find_by_email(email):
        return None, 'Email already registered'
    result = user_model.create_admin(
        email=email,
        password=password,
        full_name=full_name,
        phone=phone,
    )
    # Set up default payment methods for this new admin
    user_model.ensure_payment_methods(result.inserted_id)
    return result.inserted_id, None


def create_password_reset_token(email, secret_key):
    """
    Generate a signed password-reset token and store it in the DB.
    Returns the token string, or None if the email does not exist.
    """
    user = user_model.find_by_email(email)
    if not user:
        return None  # Don't reveal whether the email exists
    serializer = URLSafeTimedSerializer(secret_key)
    token = serializer.dumps(email, salt='password-reset-salt')
    db.password_resets.insert_one({
        'email':      email,
        'token':      token,
        'created_at': datetime.utcnow(),
        'expires_at': datetime.utcnow() + timedelta(hours=1),
        'used':       False,
    })
    return token


def verify_reset_token(token, secret_key, max_age=3600):
    """
    Validate a reset token.
    Returns the email on success, None on failure.
    """
    try:
        serializer = URLSafeTimedSerializer(secret_key)
        email = serializer.loads(token, salt='password-reset-salt', max_age=max_age)
    except Exception:
        return None
    record = db.password_resets.find_one({'token': token, 'used': False})
    return email if record else None


def reset_password(token, new_password):
    """
    Set a new password for the user associated with the token.
    Returns True on success, False if the token is invalid or already used.

    Uses find_one_and_update to atomically claim the token so concurrent
    requests arriving in the same millisecond cannot both succeed.
    """
    record = db.password_resets.find_one_and_update(
        {'token': token, 'used': False},
        {'$set': {'used': True, 'used_at': datetime.utcnow()}},
    )
    if not record:
        return False
    db.users.update_one(
        {'email': record['email']},
        {'$set': {'password': generate_password_hash(new_password)}},
    )
    return True


def change_password(user_id, current_password, new_password):
    """
    Change password after verifying the current one.
    Returns (success: bool, error_message: str).
    """
    from bson.objectid import ObjectId
    user = user_model.find_by_id(user_id)
    if not user:
        return False, 'User not found'
    if not check_password_hash(user['password'], current_password):
        return False, 'Current password is incorrect'
    if len(new_password) < 6:
        return False, 'New password must be at least 6 characters'
    user_model.update_one(
        {'_id': ObjectId(str(user_id))},
        {'$set': {'password': generate_password_hash(new_password)}},
    )
    return True, ''
