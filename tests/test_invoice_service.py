"""
tests/test_invoice_service.py – Unit tests for invoice_service helpers.

Run with:  python -m pytest tests/ -v
"""
import pytest
from app.services.invoice_service import (
    _apply_credit,
    _utility_type_code,
    duplicate_exists,
)


# ── _apply_credit ─────────────────────────────────────────────────────────────────

class TestApplyCredit:

    def test_no_credit_returns_full_amount(self):
        bal, used, remaining, status = _apply_credit(500, 0)
        assert bal == 500
        assert used == 0
        assert status == 'pending'

    def test_partial_credit_reduces_balance(self):
        bal, used, remaining, status = _apply_credit(500, 200)
        assert bal == 300
        assert used == 200
        assert remaining == 0
        assert status == 'partial'

    def test_full_credit_marks_paid(self):
        bal, used, remaining, status = _apply_credit(500, 600)
        assert bal == 0
        assert used == 500
        assert remaining == 100
        assert status == 'paid'

    def test_exact_credit_marks_paid(self):
        bal, used, remaining, status = _apply_credit(300, 300)
        assert bal == 0
        assert status == 'paid'


# ── _utility_type_code ────────────────────────────────────────────────────────────

class TestUtilityTypeCode:

    def test_known_types_return_correct_code(self):
        assert _utility_type_code('water')       == 'W'
        assert _utility_type_code('electricity')  == 'E'
        assert _utility_type_code('gas')          == 'G'
        assert _utility_type_code('internet')     == 'I'

    def test_unknown_type_returns_first_letter(self):
        code = _utility_type_code('steam')
        assert code == 'S'

    def test_case_insensitive(self):
        assert _utility_type_code('WATER') == 'W'
        assert _utility_type_code('Water') == 'W'
