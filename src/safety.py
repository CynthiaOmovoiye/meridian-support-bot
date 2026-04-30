import re


EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
SKU_PATTERN = re.compile(r"^[A-Z]{3}-\d{4}$")


def is_valid_email(email: str) -> bool:
    return bool(EMAIL_PATTERN.match(email.strip()))


def is_valid_pin(pin: str) -> bool:
    return pin.isdigit() and len(pin) == 4


def is_valid_sku(sku: str) -> bool:
    return bool(SKU_PATTERN.match(sku.strip().upper()))


def can_create_order(is_authenticated: bool, confirmed: bool) -> bool:
    return is_authenticated and confirmed

