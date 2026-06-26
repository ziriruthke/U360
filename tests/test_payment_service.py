"""
tests/test_payment_service.py – Unit tests for payment_service.

Run with:  python -m pytest tests/ -v
"""
import pytest
from unittest.mock import patch, MagicMock


class TestVerifyPayment:

    @patch('app.services.payment_service.db')
    def test_already_verified_payment_returns_error(self, mock_db):
        """Atomically trying to verify an already-verified payment returns failure."""
        # find_one_and_update returns None when no doc matches (already verified)
        mock_db.payments.find_one_and_update.return_value = None
        from app.services.payment_service import PaymentService
        svc    = PaymentService()
        result = svc.verify_payment('some_payment_id', 'some_admin_id')
        assert not result.success
        assert 'already verified' in result.error.lower()

    @patch('app.services.payment_service.invoice_model')
    @patch('app.services.payment_service.db')
    def test_missing_invoice_returns_error(self, mock_db, mock_inv_model):
        """If the invoice linked to the payment is missing, return failure."""
        fake_payment = {
            '_id':        'pay_id',
            'invoice_id': 'inv_id',
            'tenant_id':  'tenant_id',
            'amount':     200,
        }
        mock_db.payments.find_one_and_update.return_value = fake_payment
        mock_inv_model.find_by_id.return_value = None  # Invoice gone

        from app.services.payment_service import PaymentService
        svc    = PaymentService()
        result = svc.verify_payment('pay_id', 'admin_id')
        assert not result.success
        assert 'invoice' in result.error.lower()
