"""Payment methods as plugins.

- ``base.py``: the contract (:class:`PaymentProvider`) every method implements.
- ``registry.py``: installed methods, which are switched on (``PAYMENT_PROVIDERS``), their settings.
- ``manual_upi.py``, ``manual_paypal.py``: customer pays us directly; an admin approves.
- ``razorpay.py``: Razorpay payment links, confirmed by webhook.
"""
