"""
Email sending utility.
Renders Jinja2 HTML templates and sends via Flask-Mail.

NOTE: These functions run inside background threads (fired by notification_service).
They need an active Flask app context – this is provided by flask.current_app
which works fine as long as the thread is started within a request context
(which it always is via _send_in_background).
"""
from flask import render_template, current_app
from flask_mail import Message
from ..extensions import mail
from datetime import datetime
import logging

logger = logging.getLogger(__name__)


def _send(msg):
    """Send a Message, wrapping errors so background threads don't die silently."""
    try:
        # Ensure MAIL_DEFAULT_SENDER is set at send time (belt-and-suspenders)
        if not current_app.config.get('MAIL_DEFAULT_SENDER'):
            current_app.config['MAIL_DEFAULT_SENDER'] = current_app.config.get('MAIL_USERNAME', '')
        mail.send(msg)
        return True
    except Exception as exc:
        logger.error("SMTP send failed for <%s>: %s", msg.subject, exc)
        return False


def send_notice_email(recipient_email: str, recipient_name: str,
                      title: str, message: str, priority: str):
    """Send a landlord notice email to a tenant."""
    colors = {'urgent': '#dc3545', 'high': '#fd7e14', 'normal': '#667eea', 'low': '#6c757d'}
    icons  = {'urgent': '🚨',      'high': '⚠️',      'normal': 'ℹ️',      'low': '📢'}

    msg = Message(
        subject    = f"{icons.get(priority, 'ℹ️')} {title}",
        recipients = [recipient_email],
        html       = render_template(
            'emails/notice.html',
            recipient_name=recipient_name,
            title=title,
            message=message,
            priority=priority,
            priority_color=colors.get(priority, '#667eea'),
            priority_icon=icons.get(priority, 'ℹ️'),
            now=datetime.utcnow(),
        ),
    )
    if _send(msg):
        logger.info("Notice email sent to %s", recipient_email)


def send_password_reset_email(email: str, token: str, full_name: str):
    """Send a password-reset link email."""
    msg = Message(
        subject    = "Password Reset Request – Utility360",
        recipients = [email],
        html       = render_template(
            'emails/password_reset.html',
            user_name=full_name,
            reset_token=token,
            now=datetime.utcnow(),
        ),
    )
    if _send(msg):
        logger.info("Password reset email sent to %s", email)
    else:
        raise RuntimeError(f"Failed to send password reset email to {email}")


def send_invoice_notification(tenant_email: str, tenant_name: str,
                              invoice_number: str, amount: str,
                              due_date: str, invoice_type: str = 'utility',
                              period_note: str = ''):
    """Send a new-invoice notification email."""
    icon       = '💡' if invoice_type == 'utility' else '🏠'
    type_label = 'Utility' if invoice_type == 'utility' else 'Rent'

    msg = Message(
        subject    = f"{icon} New {type_label} Invoice #{invoice_number}",
        recipients = [tenant_email],
        html       = render_template(
            'emails/invoice_notification.html',
            tenant_name=tenant_name,
            invoice_number=invoice_number,
            amount=amount,
            due_date=due_date,
            invoice_type=invoice_type,
            period_note=period_note,
            now=datetime.utcnow(),
        ),
    )
    if _send(msg):
        logger.info("Invoice notification sent to %s for %s", tenant_email, invoice_number)


def send_payment_confirmation(tenant_email: str, tenant_name: str,
                              amount: float, invoice_number: str,
                              payment_method: str, receipt_number: str = None):
    """Send a payment-received confirmation email."""
    msg = Message(
        subject    = f"Payment Received – Invoice #{invoice_number}",
        recipients = [tenant_email],
        html       = render_template(
            'emails/payment_received.html',
            tenant_name=tenant_name,
            invoice_number=invoice_number,
            amount=f"{amount:.2f}",
            status='verified',
            payment_method=payment_method,
            receipt_number=receipt_number,
            now=datetime.utcnow(),
        ),
    )
    if _send(msg):
        logger.info("Payment confirmation sent to %s for %s", tenant_email, invoice_number)


def send_payment_reminder(tenant_email: str, tenant_name: str,
                          invoice_number: str, amount: float, due_date: str):
    """Send a payment-reminder email for a pending invoice."""
    msg = Message(
        subject    = f"Payment Reminder – Invoice #{invoice_number}",
        recipients = [tenant_email],
        html       = render_template(
            'emails/payment_reminder.html',
            tenant_name=tenant_name,
            invoice_number=invoice_number,
            amount=amount,
            due_date=due_date,
            now=datetime.utcnow(),
        ),
    )
    if _send(msg):
        logger.info("Payment reminder sent to %s for %s", tenant_email, invoice_number)


def send_overdue_notice(tenant_email: str, tenant_name: str,
                        invoice_number: str, amount: float, days_overdue: int):
    """Send an overdue-payment notice email."""
    msg = Message(
        subject    = f"OVERDUE: Invoice #{invoice_number} – Action Required",
        recipients = [tenant_email],
        html       = render_template(
            'emails/overdue_notice.html',
            tenant_name=tenant_name,
            invoice_number=invoice_number,
            amount=amount,
            days_overdue=days_overdue,
            now=datetime.utcnow(),
        ),
    )
    if _send(msg):
        logger.info("Overdue notice sent to %s for %s", tenant_email, invoice_number)


def send_welcome_email(email: str, full_name: str, login_url: str):
    """Send a welcome email to a newly registered admin."""
    msg = Message(
        subject    = "Welcome to Utility360 - Your account is ready",
        recipients = [email],
        html       = render_template(
            'emails/welcome.html',
            full_name=full_name,
            email=email,
            login_url=login_url,
            now=datetime.utcnow(),
        ),
    )
    if _send(msg):
        logger.info("Welcome email sent to %s", email)


def send_tenant_credentials_email(email: str, full_name: str,
                                   password: str, login_url: str):
    """Send login credentials to a newly added tenant."""
    msg = Message(
        subject    = "Your Utility360 Tenant Account is Ready",
        recipients = [email],
        html       = render_template(
            'emails/tenant_welcome.html',
            full_name=full_name,
            email=email,
            password=password,
            login_url=login_url,
            now=datetime.utcnow(),
        ),
    )
    if _send(msg):
        logger.info("Tenant credentials email sent to %s", email)
