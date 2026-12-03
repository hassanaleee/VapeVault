"""Domain exceptions for VapeVault services."""

from __future__ import annotations


class ServiceError(Exception):
    """Base exception raised by business services."""


class ValidationError(ServiceError):
    """Raised when input fields or business rules fail validation."""


class DuplicateError(ValidationError):
    """Raised when a unique constraint (brand, category, SKU) would be violated."""


class PermissionDeniedError(ServiceError):
    """Raised when the authenticated user lacks the required permission."""


class NotFoundError(ServiceError):
    """Raised when a requested entity does not exist."""


class StockConstraintError(ValidationError):
    """Raised when an inventory operation would result in negative stock."""
