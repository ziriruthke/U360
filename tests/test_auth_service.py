"""
Unit tests for auth_service.
"""
import pytest
from unittest.mock import patch, MagicMock
from werkzeug.security import generate_password_hash


# Helpers
def make_user(email='test@example.com', password='secret', role='admin', active=True):
    return {
        '_id':       'fake_id',
        'email':     email,
        'password':  generate_password_hash(password),
        'role':      role,
        'full_name': 'Test User',
        'is_active': active,
    }


# login_user
class TestLoginUser:

    @patch('app.services.auth_service.user_model')
    def test_valid_credentials_return_user(self, mock_model):
        mock_model.find_by_email.return_value = make_user()
        from app.services.auth_service import login_user
        result = login_user('test@example.com', 'secret')
        assert result is not None
        assert result['email'] == 'test@example.com'

    @patch('app.services.auth_service.user_model')
    def test_wrong_password_returns_none(self, mock_model):
        mock_model.find_by_email.return_value = make_user()
        from app.services.auth_service import login_user
        result = login_user('test@example.com', 'wrongpassword')
        assert result is None

    @patch('app.services.auth_service.user_model')
    def test_unknown_email_returns_none(self, mock_model):
        mock_model.find_by_email.return_value = None
        from app.services.auth_service import login_user
        result = login_user('nobody@example.com', 'secret')
        assert result is None

    @patch('app.services.auth_service.user_model')
    def test_inactive_user_returns_none(self, mock_model):
        mock_model.find_by_email.return_value = make_user(active=False)
        from app.services.auth_service import login_user
        result = login_user('test@example.com', 'secret')
        assert result is None


# register_admin
class TestRegisterAdmin:

    @patch('app.services.auth_service.user_model')
    def test_duplicate_email_returns_error(self, mock_model):
        mock_model.find_by_email.return_value = make_user()
        from app.services.auth_service import register_admin
        _, error = register_admin('test@example.com', 'pass', 'Name', '0700000000')
        assert error == 'Email already registered'

    @patch('app.services.auth_service.user_model')
    def test_new_email_succeeds(self, mock_model):
        mock_model.find_by_email.return_value = None
        insert_result         = MagicMock()
        insert_result.inserted_id = 'new_id'
        mock_model.create_admin.return_value   = insert_result
        from app.services.auth_service import register_admin
        new_id, error = register_admin('new@example.com', 'pass', 'Name', '0700000000')
        assert error is None
        assert new_id == 'new_id'


# change_password
class TestChangePassword:

    @patch('app.services.auth_service.user_model')
    def test_wrong_current_password(self, mock_model):
        mock_model.find_by_id.return_value = make_user()
        from app.services.auth_service import change_password
        success, error = change_password('fake_id', 'wrongpass', 'newpass123')
        assert not success
        assert 'incorrect' in error.lower()

    @patch('app.services.auth_service.user_model')
    def test_password_too_short(self, mock_model):
        mock_model.find_by_id.return_value = make_user()
        from app.services.auth_service import change_password
        success, error = change_password('fake_id', 'secret', 'abc')
        assert not success
        assert '6' in error

    @patch('app.services.auth_service.user_model')
    def test_valid_change_succeeds(self, mock_model):
        mock_model.find_by_id.return_value = make_user()
        mock_model.update_one.return_value = MagicMock()
        from app.services.auth_service import change_password
        success, error = change_password('fake_id', 'secret', 'newpassword123')
        assert success
        assert error == ''
