"""
Authentication routes.
Functions:
  1. Extract data from the request (form fields, etc.)
  2. Call the appropriate auth_service function.
  3. Flash a message and redirect, or render a template.
"""
from flask import (Blueprint, render_template, request, redirect,
                   url_for, session, flash, current_app)

from ..services import auth_service
from ..services.notification_service import notification_service

auth_bp = Blueprint('auth', __name__)

# Landing page
@auth_bp.route('/')
def index():
    if 'user_id' in session:
        dest = 'admin.dashboard' if session.get('role') == 'admin' else 'tenant.dashboard'
        return redirect(url_for(dest))
    return render_template('index.html')

# Login / Logout
@auth_bp.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        email    = request.form.get('email', '').strip().lower()
        password = request.form.get('password', '')

        user = auth_service.login_user(email, password)
        if user:
            session.update({
                'user_id':   str(user['_id']),
                'email':     user['email'],
                'role':      user['role'],
                'full_name': user['full_name'],
            })
            dest = 'admin.dashboard' if user['role'] == 'admin' else 'tenant.dashboard'
            return redirect(url_for(dest))

        flash('Invalid email or password', 'danger')

    return render_template('auth/login.html')

@auth_bp.route('/logout')
def logout():
    session.clear()
    flash('Logged out successfully', 'info')
    return redirect(url_for('auth.login'))

# Register
@auth_bp.route('/register', methods=['GET', 'POST'])
def register():
    if request.method == 'POST':
        first = request.form.get('first_name', '').strip()
        last  = request.form.get('last_name',  '').strip()
        _, error = auth_service.register_admin(
            email=request.form.get('email', '').strip().lower(),
            password=request.form.get('password', ''),
            full_name=f"{first} {last}".strip(),
            phone=request.form.get('phone', ''),
        )
        if error:
            flash(error, 'danger')
            return render_template('auth/register.html')

        # Send welcome email in background
        full_name = f"{first} {last}".strip()
        login_url = url_for('auth.login', _external=True)
        notification_service.send_welcome_email(
            request.form.get('email', '').strip().lower(),
            full_name,
            login_url,
        )

        flash('Registration successful! Please login.', 'success')
        return redirect(url_for('auth.login'))

    return render_template('auth/register.html')

# Password Reset
@auth_bp.route('/forgot-password', methods=['GET', 'POST'])
def forgot_password():
    if request.method == 'POST':
        email = request.form.get('email', '').strip().lower()
        token = auth_service.create_password_reset_token(
            email, current_app.config['SECRET_KEY'])
        if token:
            # Look up the name for the email (best-effort)
            from ..models.user import user_model
            user = user_model.find_by_email(email)
            notification_service.send_password_reset(
                email, token, user['full_name'] if user else 'User')
        # Always show the same message to avoid revealing whether an email exists
        flash('If that email exists, a reset link has been sent.', 'info')
        return redirect(url_for('auth.login'))

    return render_template('auth/forgot_password.html')


@auth_bp.route('/reset-password/<token>', methods=['GET', 'POST'])
def reset_password(token):
    email = auth_service.verify_reset_token(token, current_app.config['SECRET_KEY'])
    if not email:
        flash('Invalid or expired reset link', 'danger')
        return redirect(url_for('auth.forgot_password'))

    if request.method == 'POST':
        password = request.form.get('password', '')
        confirm  = request.form.get('confirm_password', '')
        if password != confirm:
            flash('Passwords do not match', 'danger')
        elif len(password) < 6:
            flash('Password must be at least 6 characters', 'danger')
        else:
            auth_service.reset_password(token, password)
            flash('Password reset successfully!', 'success')
            return redirect(url_for('auth.login'))

    return render_template('auth/reset_password.html', token=token)
