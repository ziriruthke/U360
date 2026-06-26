// ============================================
// PAYMENT SYSTEM
// Handles all payment methods including M-Pesa STK Push simulation
// ============================================

let paymentModal;
let paymentMethods = [];
let currentInvoiceId;
let currentInvoiceBalance;

// M-Pesa session state
let mpesaState = {
    initiated: false,         // STK push was sent
    paymentId: null,          // MongoDB _id of the pending payment doc
    checkoutId: null,         // checkout_request_id
    pollInterval: null,       // setInterval handle for status polling
    countdownInterval: null,  // setInterval handle for countdown timer
};

// Field requirements for each payment method
const FIELD_REQUIREMENTS = {
    mpesa: ['mpesa_phone'],
    bank_transfer: ['bank_name', 'bank_ref', 'bank_date', 'bank_file'],
    cheque: ['cheque_num', 'cheque_bank', 'cheque_date', 'cheque_file'],
    cash: ['cash_receipt', 'cash_date']
};

// ============================================
// INITIALIZATION
// ============================================
document.addEventListener('DOMContentLoaded', function () {
    const modalEl = document.getElementById('paymentModal');
    if (modalEl) {
        paymentModal = new bootstrap.Modal(modalEl);
        modalEl.addEventListener('hidden.bs.modal', resetMpesaState);
    } else {
        console.error('Payment modal element not found');
        return;
    }

    loadPaymentMethods();
    setupPaymentForm();
    setupAmountValidation();
    initMpesaStkButton();
});

// ============================================
// LOAD PAYMENT METHODS
// ============================================
function loadPaymentMethods() {
    fetch('/api/payment-methods')
        .then(r => r.ok ? r.json() : Promise.reject(r.status))
        .then(data => {
            if (data.success && data.methods && data.methods.length > 0) {
                paymentMethods = data.methods;
                populatePaymentMethods(data.methods);
            } else {
                showError('No payment methods are currently available. Please contact management.');
            }
        })
        .catch(() => showError('Failed to load payment methods. Please refresh the page.'));
}

// ============================================
// POPULATE PAYMENT METHOD DROPDOWN
// ============================================
function populatePaymentMethods(methods) {
    const select = document.getElementById('payment_method');
    if (!select) return;

    select.innerHTML = '<option value="">-- Select payment method --</option>';
    methods.forEach(method => {
        const option = document.createElement('option');
        option.value = method.method_type;
        option.textContent = method.method_name || method.name;
        option.dataset.instructions = method.instructions || '';
        option.dataset.promptMessage = method.prompt_message || '';
        select.appendChild(option);
    });

    select.addEventListener('change', handleMethodChange);
}

// ============================================
// HANDLE PAYMENT METHOD CHANGE
// ============================================
function handleMethodChange(e) {
    const value = e.target.value;
    hideAllFields();
    if (!value) return;

    const option = e.target.selectedOptions[0];
    const fieldsDiv = document.getElementById(`${value}_fields`);
    if (fieldsDiv) {
        fieldsDiv.style.display = 'block';
        setRequired(value, true);
        setTimeout(() => fieldsDiv.scrollIntoView({ behavior: 'smooth', block: 'nearest' }), 100);
    }

    const instructionsDiv = document.getElementById('payment_instructions');
    const instructionsText = document.getElementById('instructionsText');
    if (option.dataset.instructions && instructionsDiv && instructionsText) {
        instructionsDiv.style.display = 'block';
        instructionsText.innerHTML = option.dataset.instructions.replace(/\n/g, '<br>');
    }

    const promptDiv = document.getElementById('methodPrompt');
    if (option.dataset.promptMessage && promptDiv) {
        promptDiv.textContent = option.dataset.promptMessage;
    }
}

function hideAllFields() {
    document.querySelectorAll('.payment-fields').forEach(div => {
        div.style.display = 'none';
        div.querySelectorAll('input, textarea, select').forEach(input => {
            input.required = false;
            if (input.type !== 'file') input.value = '';
            else input.value = null;
        });
    });
    const instructionsDiv = document.getElementById('payment_instructions');
    if (instructionsDiv) instructionsDiv.style.display = 'none';
    const promptDiv = document.getElementById('methodPrompt');
    if (promptDiv) promptDiv.textContent = '';
}

function setRequired(method, isRequired) {
    (FIELD_REQUIREMENTS[method] || []).forEach(fieldId => {
        const el = document.getElementById(fieldId);
        if (el) el.required = isRequired;
    });
}

// ============================================
// AMOUNT VALIDATION
// ============================================
function setupAmountValidation() {
    const amountInput = document.getElementById('amount');
    if (!amountInput) return;
    amountInput.addEventListener('input', function () { this.setCustomValidity(''); });
}

// ============================================
// OPEN PAYMENT MODAL
// ============================================
function openPaymentModal(invoiceId, invoiceNumber, balance) {
    if (!paymentModal) { alert('Payment system not ready. Please refresh the page.'); return; }

    currentInvoiceId = invoiceId;
    currentInvoiceBalance = balance;

    const form = document.getElementById('paymentForm');
    if (form) form.reset();
    hideAllFields();
    resetMpesaState();

    document.getElementById('invoiceId').value = invoiceId;
    document.getElementById('amount').value = balance.toFixed(2);
    document.getElementById('balanceAmount').textContent = balance.toFixed(2);

    if (invoiceNumber) {
        document.getElementById('invoiceNumber').value = invoiceNumber;
        document.getElementById('invoiceNumberDisplay').style.display = 'block';
    } else {
        document.getElementById('invoiceNumberDisplay').style.display = 'none';
    }

    paymentModal.show();
}

// ============================================
// SETUP PAYMENT FORM SUBMISSION
// ============================================
function setupPaymentForm() {
    const form = document.getElementById('paymentForm');
    if (!form) return;

    form.addEventListener('submit', function (e) {
        e.preventDefault();
        const paymentMethod = document.getElementById('payment_method')?.value;

        if (paymentMethod === 'mpesa') {
            if (mpesaState.initiated) {
                showSuccess('Payment already submitted — please wait for confirmation.');
            } else {
                showError('Please use the "Pay with M-Pesa" button to initiate payment.');
            }
            return;
        }

        if (validateForm()) submitPayment();
    });
}

// ============================================
// FORM VALIDATION
// ============================================
function validateForm() {
    const amount = parseFloat(document.getElementById('amount').value);
    const paymentMethod = document.getElementById('payment_method').value;

    if (!amount || amount <= 0) return showError('Please enter a valid amount');
    if (!paymentMethod) return showError('Please select a payment method');

    for (let fieldId of (FIELD_REQUIREMENTS[paymentMethod] || [])) {
        const el = document.getElementById(fieldId);
        if (!el) continue;
        if (el.type === 'file') {
            if (!el.files || el.files.length === 0) return showError('Please upload the required file');
            if (el.files[0].size > 5 * 1024 * 1024) return showError('File size must be less than 5MB');
        } else {
            if (!el.value || !el.value.trim()) {
                const label = el.previousElementSibling?.textContent || fieldId;
                return showError(`Please fill in: ${label.replace('*', '').trim()}`);
            }
        }
    }

    if (['bank_transfer', 'cheque', 'cash'].includes(paymentMethod)) {
        const dateField = document.getElementById(
            paymentMethod === 'bank_transfer' ? 'bank_date' :
            paymentMethod === 'cheque' ? 'cheque_date' : 'cash_date'
        );
        if (dateField && dateField.value) {
            const today = new Date(); today.setHours(0, 0, 0, 0);
            if (new Date(dateField.value) > today) return showError('Payment date cannot be in the future');
        }
    }

    return true;
}

// ============================================
// SUBMIT NON-MPESA PAYMENT
// ============================================
function submitPayment() {
    const btn = document.getElementById('submitPaymentBtn');
    const spinner = document.getElementById('paymentSpinner');
    const form = document.getElementById('paymentForm');

    btn.disabled = true;
    spinner.classList.remove('d-none');
    btn.querySelector('i.fa-paper-plane')?.classList.add('d-none');

    fetch(`/tenant/invoice/${currentInvoiceId}/pay`, { method: 'POST', body: new FormData(form) })
        .then(r => r.json())
        .then(data => {
            btn.disabled = false;
            spinner.classList.add('d-none');
            btn.querySelector('i.fa-paper-plane')?.classList.remove('d-none');

            if (data.success) {
                showSuccess(data.message || 'Payment submitted successfully! Awaiting admin verification.');
                paymentModal.hide();
                setTimeout(() => window.location.reload(), 2000);
            } else {
                showError(data.message || 'Payment submission failed. Please try again.');
            }
        })
        .catch(() => {
            btn.disabled = false;
            spinner.classList.add('d-none');
            btn.querySelector('i.fa-paper-plane')?.classList.remove('d-none');
            showError('Failed to submit payment. Please check your connection and try again.');
        });
}

// ============================================
// M-PESA STK PUSH
// ============================================
function initMpesaStkButton() {
    const btn = document.getElementById('mpesa_stk_btn');
    if (!btn) return;
    btn.addEventListener('click', e => { e.preventDefault(); initiateStkPush(); });
}

async function initiateStkPush() {
    if (mpesaState.initiated) {
        showError('Payment already submitted. Please wait for confirmation.');
        return;
    }

    const phoneEl  = document.getElementById('mpesa_phone');
    const amountEl = document.getElementById('amount');

    if (!phoneEl || !amountEl || !currentInvoiceId) return showError('Missing payment details. Refresh and try again.');

    const phone  = phoneEl.value.trim();
    const amount = parseFloat(amountEl.value);

    if (!/^254\d{9}$/.test(phone)) return showError('Invalid phone number. Use format: 254XXXXXXXXX');
    if (!amount || amount <= 0)    return showError('Invalid amount');

    const stkBtn = document.getElementById('mpesa_stk_btn');
    stkBtn.disabled = true;
    setMpesaStatus('info', '<i class="fas fa-spinner fa-spin me-1"></i>Submitting payment request…');

    try {
        const resp = await fetch('/api/mpesa/stk-push', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ invoice_id: currentInvoiceId, amount, phone_number: phone })
        });
        const data = await resp.json();

        if (resp.ok && data.success) {
            mpesaState.initiated  = true;
            mpesaState.checkoutId = data.checkout_request_id;
            mpesaState.paymentId  = data.payment_id || null;
            showMpesaWaitingUI();
        } else {
            stkBtn.disabled = false;
            if (data.already_paid) {
                setMpesaStatus('danger', '<i class="fas fa-check-circle me-1"></i>This invoice has already been paid.');
                showError(data.error || 'Invoice already paid.');
                setTimeout(() => window.location.reload(), 2000);
            } else {
                setMpesaStatus('danger', `<i class="fas fa-times-circle me-1"></i>${data.error || 'Failed to initiate payment.'}`);
                showError(data.error || 'Failed to initiate payment.');
            }
        }
    } catch (err) {
        stkBtn.disabled = false;
        setMpesaStatus('danger', '<i class="fas fa-times-circle me-1"></i>Network error. Please try again.');
        showError('Network error initiating payment.');
        console.error('STK Push error:', err);
    }
}

// ============================================
// MPESA WAITING UI  - show submitted state then redirect
// ============================================
function showMpesaWaitingUI() {
    const mpesaCard = document.querySelector('#mpesa_fields .card-body');
    if (!mpesaCard) return;

    mpesaCard.innerHTML = `
        <div id="mpesa_waiting" class="text-center py-4">
            <div class="mb-3">
                <i class="fas fa-check-circle text-success" style="font-size:3.5rem;"></i>
            </div>
            <h5 class="fw-bold text-success mb-1">Payment Submitted!</h5>
            <p class="text-muted mb-3">
                Your payment has been received and is<br>
                <strong>awaiting admin verification.</strong>
            </p>
            <div class="alert alert-info text-start" style="font-size:.875rem;">
                <i class="fas fa-info-circle me-1"></i>
                You will receive an email confirmation once your payment is verified by the property manager.
            </div>
            <p class="text-muted small">Redirecting to your invoices…</p>
        </div>
    `;

    // Lock submit button
    const submitBtn = document.getElementById('submitPaymentBtn');
    if (submitBtn) submitBtn.disabled = true;

    // Close modal and reload after 2.5s
    setTimeout(() => {
        paymentModal.hide();
        window.location.reload();
    }, 2500);
}

function stopPolling() {
    if (mpesaState.pollInterval)      { clearInterval(mpesaState.pollInterval);      mpesaState.pollInterval = null; }
    if (mpesaState.countdownInterval) { clearInterval(mpesaState.countdownInterval); mpesaState.countdownInterval = null; }
}

function resetMpesaState() {
    stopPolling();
    mpesaState.initiated  = false;
    mpesaState.paymentId  = null;
    mpesaState.checkoutId = null;
}

function restoreMpesaForm(cardBody) {
    cardBody.innerHTML = `
        <div class="alert alert-info">
            <i class="fas fa-info-circle"></i>
            Enter your M-Pesa phone number and click <strong>"Pay with M-Pesa"</strong> to initiate payment.
        </div>
        <div class="mb-3">
            <label for="mpesa_phone" class="form-label">
                <strong>Your M-Pesa Phone Number</strong>
                <span class="text-danger">*</span>
            </label>
            <input type="tel" class="form-control" id="mpesa_phone" name="phone_number"
                   placeholder="254712345678" pattern="254[0-9]{9}">
            <small class="text-muted">Format: 254XXXXXXXXX</small>
        </div>
        <div class="mb-3 d-flex align-items-start gap-2">
            <button id="mpesa_stk_btn" type="button" class="btn btn-success">
                <i class="fas fa-bolt me-2"></i> Pay with M-Pesa
            </button>
            <div id="mpesa_status" class="mt-1 text-muted small">&nbsp;</div>
        </div>
    `;
    const btn = document.getElementById('mpesa_stk_btn');
    if (btn) btn.addEventListener('click', e => { e.preventDefault(); initiateStkPush(); });
    const submitBtn = document.getElementById('submitPaymentBtn');
    if (submitBtn) submitBtn.disabled = false;
}

function setMpesaStatus(type, html) {
    const el = document.getElementById('mpesa_status');
    if (!el) return;
    el.className = `mt-1 small text-${type}`;
    el.innerHTML = html;
}

// ============================================
// UTILITY FUNCTIONS
// ============================================
function showError(message) {
    if (window.Utility360?.showToast) window.Utility360.showToast(message, 'danger');
    else alert('Error: ' + message);
    return false;
}

function showSuccess(message) {
    if (window.Utility360?.showToast) window.Utility360.showToast(message, 'success');
    else alert(message);
}

function formatCurrency(amount) {
    return `KES ${parseFloat(amount).toFixed(2)}`;
}

// ============================================
// EXPORTS
// ============================================
window.openPaymentModal = openPaymentModal;
window.PaymentSystem = { openModal: openPaymentModal, formatCurrency };

console.log('payment.js loaded');
