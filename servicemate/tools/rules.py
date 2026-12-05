# STUB — owner: B — replace with the real implementation
"""Business rules. Each check raises BusinessRuleError with a customer-friendly reason."""
from __future__ import annotations


class BusinessRuleError(Exception):
    """A booking/cancel request breaks a business rule (never retried)."""
