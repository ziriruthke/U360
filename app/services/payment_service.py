"""
 Payment processing business logic.
FLOW – admin manually verifies a payment:
  1. Atomically mark payment as verified (prevents double-verification).
  2. Apply the payment amount to the invoice balance.
  3. If overpaid, credit the excess to the tenant's account.
  4. If utility invoice is now fully paid, auto-reset meters.
  5. Send confirmation email to tenant.
FLOW – M-Pesa callback (automatic):
  Same shared logic but triggered by Safaricom's callback instead of admin.

"""
from dataclasses import dataclass, field
from datetime import datetime
from bson.objectid import ObjectId
from ..extensions import db
from ..models.payment import payment_model
from ..models.invoice import invoice_model
from .meter_service import meter_service
from .notification_service import notification_service
import logging

logger = logging.getLogger(__name__)


@dataclass
class ServiceResult:
    """Returned by every service method so routes can check success/error cleanly."""
    success: bool
    error:   str  = ''
    data:    dict = field(default_factory=dict)


class PaymentService:

    def verify_payment(self, payment_id, admin_id) -> ServiceResult:
        """Admin manually verifies a pending payment."""
        pay_oid = ObjectId(str(payment_id))
        aid     = ObjectId(str(admin_id))

        # Atomically mark verified (prevents two admins verifying the same payment)
        from pymongo import ReturnDocument
        payment = db.payments.find_one_and_update(
            {'_id': pay_oid, 'owner_admin_id': aid, 'status': {'$ne': 'verified'}},
            {'$set': {'status': 'verified', 'verified_at': datetime.utcnow()}},
            return_document=ReturnDocument.BEFORE,
        )
        if not payment:
            return ServiceResult(False, 'Payment not found or already verified.')

        return self._apply_verified_payment(payment, pay_oid)

    def process_mpesa_callback(self, payment, receipt_number) -> ServiceResult:
        """Process a successful M-Pesa STK callback from Safaricom."""
        pay_oid = payment['_id']
        db.payments.update_one({'_id': pay_oid}, {'$set': {
            'status':                   'verified',
            'mpesa_receipt_number':     receipt_number,
            'mpesa_transaction_code':   receipt_number,
            'verified_at':              datetime.utcnow(),
        }})
        return self._apply_verified_payment(payment, pay_oid)

    def _apply_verified_payment(self, payment, pay_oid) -> ServiceResult:
        """Shared logic: update invoice, credit overpayment, reset meters, notify."""
        invoice = invoice_model.find_by_id(payment['invoice_id'])
        if not invoice:
            return ServiceResult(False, 'Invoice not found.')

        amount        = float(payment.get('amount', 0))
        old_balance   = float(invoice.get('balance', 0))
        credit_amount = max(0.0, amount - old_balance)

        # 1. Update invoice balance
        updated_inv = invoice_model.apply_payment(payment['invoice_id'], amount)

        # 2. Credit any overpayment to the tenant
        if credit_amount > 0:
            db.users.update_one(
                {'_id': payment['tenant_id']},
                {'$inc': {'credit_balance': credit_amount}},
            )
            db.payments.update_one(
                {'_id': pay_oid},
                {'$set': {'overpayment_amount': credit_amount}},
            )

        # 3. Auto-reset meters when a utility invoice is fully paid
        if (updated_inv and updated_inv['status'] == 'paid'
                and invoice.get('invoice_type') == 'utility'):
            reset_count = meter_service.auto_reset_after_payment(
                tenant_id=payment['tenant_id'],
                admin_id=invoice['owner_admin_id'],
                invoice_number=invoice['invoice_number'],
                payment_id=pay_oid,
            )
            logger.info("Auto-reset %d meter(s) after payment %s", reset_count, pay_oid)

        # 4. Send confirmation email
        tenant = db.users.find_one({'_id': payment['tenant_id']})
        if tenant:
            notification_service.send_payment_confirmation(
                email=tenant['email'],
                name=tenant['full_name'],
                invoice_number=invoice['invoice_number'],
                amount=amount,
            )

        return ServiceResult(True, '', {
            'new_balance':   updated_inv['balance'] if updated_inv else 0,
            'status':        updated_inv['status']  if updated_inv else 'unknown',
            'credit_amount': credit_amount,
        })


# Module-level singleton
payment_service = PaymentService()
