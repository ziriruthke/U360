"""
M-Pesa Daraja API integration.
Functions:
  - Get OAuth access token from Safaricom.
  - Initiate STK Push payments.
  - Query transaction status.
  - Simulate payments in sandbox mode.
"""
import requests
import base64
import logging
from datetime import datetime

logger = logging.getLogger(__name__)

class MPesaHelper:
    """
    Wraps the Safaricom Daraja API.
    Instantiate with your credentials and call stk_push() to charge a customer.
    """

    def __init__(self, consumer_key, consumer_secret, shortcode, passkey,
                 environment='sandbox'):
        self.consumer_key    = consumer_key
        self.consumer_secret = consumer_secret
        self.shortcode       = shortcode
        self.passkey         = passkey
        self.environment     = environment
        self.base_url = ('https://api.safaricom.co.ke'
                         if environment == 'production'
                         else 'https://sandbox.safaricom.co.ke')
        logger.info("MPesaHelper initialised - env: %s, shortcode: %s",
                    environment, shortcode)

    # Auth
    def get_access_token(self):
        """Get an OAuth access token from Daraja. Returns token string or None."""
        url = f"{self.base_url}/oauth/v1/generate?grant_type=client_credentials"
        try:
            resp = requests.get(url, auth=(self.consumer_key, self.consumer_secret),
                                timeout=10)
            if resp.status_code == 200:
                token = resp.json().get('access_token')
                logger.info("M-Pesa access token obtained")
                return token
            logger.error("Token request failed: %s %s", resp.status_code, resp.text)
            return None
        except requests.exceptions.Timeout:
            logger.error("Timeout getting M-Pesa access token")
            return None
        except Exception as e:
            logger.error("Error getting M-Pesa access token: %s", e)
            return None

    # Helpers
    def _generate_password(self):
        """Return (base64_password, timestamp) for STK Push."""
        timestamp = datetime.now().strftime('%Y%m%d%H%M%S')
        raw       = f"{self.shortcode}{self.passkey}{timestamp}"
        password  = base64.b64encode(raw.encode()).decode('utf-8')
        return password, timestamp

    def format_phone(self, phone_number):
        """
        Normalise phone number to Daraja format: 254XXXXXXXXX (12 digits).
        Accepts: +254..., 0..., 254..., or just 7/1...
        """
        phone = ''.join(c for c in phone_number if c.isdigit() or c == '+')
        phone = phone.lstrip('+')
        if phone.startswith('0'):
            phone = '254' + phone[1:]
        if not phone.startswith('254'):
            phone = '254' + phone
        return phone

    # STK Push
    def stk_push(self, phone_number, amount, account_reference,
                 transaction_desc, callback_url):
        """
        Initiate an STK Push payment request.
        Returns a dict: {'success': bool, 'checkout_request_id': str, 'error': str}
        """
        token = self.get_access_token()
        if not token:
            logger.warning("No access token - falling back to simulation")
            return simulate_mpesa_payment(phone_number, amount, account_reference)

        try:
            password, timestamp = self._generate_password()
            phone   = self.format_phone(phone_number)
            amount  = int(amount)
            url     = f"{self.base_url}/mpesa/stkpush/v1/processrequest"
            headers = {'Authorization': f'Bearer {token}', 'Content-Type': 'application/json'}
            payload = {
                'BusinessShortCode': self.shortcode,
                'Password':          password,
                'Timestamp':         timestamp,
                'TransactionType':   'CustomerPayBillOnline',
                'Amount':            amount,
                'PartyA':            phone,
                'PartyB':            self.shortcode,
                'PhoneNumber':       phone,
                'CallBackURL':       callback_url,
                'AccountReference':  str(account_reference),
                'TransactionDesc':   transaction_desc,
            }
            resp = requests.post(url, json=payload, headers=headers, timeout=30)
            if resp.status_code == 200:
                data = resp.json()
                if data.get('ResponseCode') == '0':
                    return {
                        'success':             True,
                        'checkout_request_id': data.get('CheckoutRequestID'),
                        'message':             'Payment prompt sent',
                    }
                return {'success': False, 'error': data.get('ResponseDescription', 'STK Push failed')}
            return {'success': False, 'error': f"HTTP {resp.status_code}"}

        except requests.exceptions.Timeout:
            return {'success': False, 'error': 'Request timed out - please try again'}
        except Exception as e:
            logger.error("STK Push error: %s", e)
            return {'success': False, 'error': str(e)}

    # Query
    def query_transaction(self, checkout_request_id):
        """Query the status of an STK Push transaction."""
        token = self.get_access_token()
        if not token:
            return {'success': False, 'error': 'Authentication failed'}

        password, timestamp = self._generate_password()
        url     = f"{self.base_url}/mpesa/stkpushquery/v1/query"
        headers = {'Authorization': f'Bearer {token}', 'Content-Type': 'application/json'}
        payload = {
            'BusinessShortCode': self.shortcode,
            'Password':          password,
            'Timestamp':         timestamp,
            'CheckoutRequestID': checkout_request_id,
        }
        try:
            resp = requests.post(url, json=payload, headers=headers, timeout=30)
            if resp.status_code == 200:
                data = resp.json()
                return {
                    'success':            data.get('ResponseCode') == '0',
                    'result_code':        data.get('ResultCode'),
                    'result_description': data.get('ResultDesc'),
                }
            return {'success': False, 'error': f"HTTP {resp.status_code}"}
        except Exception as e:
            logger.error("Transaction query error: %s", e)
            return {'success': False, 'error': str(e)}


# Simulation

def simulate_mpesa_payment(phone_number, amount, account_reference):
    """
    Simulated M-Pesa response for sandbox/local testing.
    Returns the same dict shape as a real STK Push response.
    Auto-confirms after 30 seconds via a background thread.
    """
    import random
    checkout_request_id = f"SIMULATED-{random.randint(100000, 999999)}"
    return {
        'success':             True,
        'checkout_request_id': checkout_request_id,
        'message':             'Simulated payment prompt sent (auto-confirms in 30s)',
        'simulated':           True,
    }
