"""
Notification coordination.
- Decides WHEN and WHAT to send.
- Delegates actual sending to email_helper.
- Creates in-app notification records in the database.

All email methods are NON-BLOCKING: they fire the send in a daemon thread
so HTTP responses return immediately regardless of SMTP latency.
"""
from ..extensions import db
from bson.objectid import ObjectId
from datetime import datetime
import threading
import logging

logger = logging.getLogger(__name__)


def _send_in_background(fn, *args, **kwargs):
    """Run fn(*args, **kwargs) in a daemon thread with a proper Flask app context."""
    from flask import current_app
    try:
        app = current_app._get_current_object()
    except RuntimeError:
        # No active request context (e.g. tests) – run synchronously.
        try:
            fn(*args, **kwargs)
        except Exception as exc:
            logger.error("Background email error in %s: %s", fn.__name__, exc)
        return

    def _run():
        with app.app_context():
            # Push a minimal request context so Jinja2 email templates can call
            # url_for(..., _external=True) without 'SERVER_NAME' being configured.
            with app.test_request_context('/'):
                try:
                    fn(*args, **kwargs)
                except Exception as exc:
                    logger.error("Background email error in %s: %s", fn.__name__, exc)

    t = threading.Thread(target=_run, daemon=True)
    t.start()


class NotificationService:

    # ── Email senders (all non-blocking) ──────────────────────────────────

    def send_welcome_email(self, email, full_name, login_url):
        """Send a welcome email to a newly registered admin (background)."""
        from ..helpers.email_helper import send_welcome_email
        _send_in_background(send_welcome_email, email, full_name, login_url)

    def send_tenant_credentials(self, email, full_name, password, login_url):
        """Send login credentials email to a newly added tenant (background)."""
        from ..helpers.email_helper import send_tenant_credentials_email
        _send_in_background(send_tenant_credentials_email,
                            email, full_name, password, login_url)

    def send_invoice_email(self, email, name, invoice_number, amount, due_date, period_note=''):
        """Send a new-invoice notification email to a tenant (background)."""
        from ..helpers.email_helper import send_invoice_notification
        _send_in_background(send_invoice_notification,
                            email, name, invoice_number, amount, due_date,
                            period_note=period_note)

    def send_payment_confirmation(self, email, name, invoice_number, amount):
        """Send a payment-confirmed email to a tenant (background)."""
        from ..helpers.email_helper import send_payment_confirmation
        _send_in_background(send_payment_confirmation,
                            email, name, float(amount), invoice_number,
                            payment_method='Verified')

    def send_payment_reminder(self, email, name, invoice_number, balance, due_date):
        """Send a payment-reminder email for a pending invoice (background)."""
        from ..helpers.email_helper import send_payment_reminder
        _send_in_background(send_payment_reminder,
                            email, name, invoice_number, balance, due_date)

    def send_overdue_notice(self, email, name, invoice_number, balance, days_overdue):
        """Send an overdue-payment notice email (background)."""
        from ..helpers.email_helper import send_overdue_notice
        _send_in_background(send_overdue_notice,
                            email, name, invoice_number, balance, days_overdue)

    def send_password_reset(self, email, token, name):
        """Send a password-reset link email.
        This one is kept synchronous so we know it was dispatched before redirect."""
        from ..helpers.email_helper import send_password_reset_email
        try:
            send_password_reset_email(email, token, name)
        except Exception as exc:
            logger.error("Password reset email failed (-> %s): %s", email, exc)

    def send_notice_email(self, email, name, title, message, priority):
        """Send a landlord notice email to a tenant (background)."""
        from ..helpers.email_helper import send_notice_email
        _send_in_background(send_notice_email,
                            email, name, title, message, priority)

    # ── In-app notifications ───────────────────────────────────────────────

    def create_in_app_notification(self, admin_id, user_id, notice_id,
                                   title, message, priority='normal'):
        """Store an in-app notification in the database."""
        db.notifications.insert_one({
            'owner_admin_id': ObjectId(str(admin_id)),
            'user_id':        ObjectId(str(user_id)),
            'notice_id':      ObjectId(str(notice_id)),
            'title':          title,
            'message':        message,
            'priority':       priority,
            'is_read':        False,
            'created_at':     datetime.utcnow(),
        })


# Module-level singleton
notification_service = NotificationService()
