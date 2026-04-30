from src.safety import can_create_order, is_valid_email, is_valid_pin, is_valid_sku


def test_login_validation():
    assert is_valid_email("customer@example.com")
    assert not is_valid_email("not-an-email")
    assert is_valid_pin("1234")
    assert not is_valid_pin("12345")


def test_sku_validation():
    assert is_valid_sku("MON-0054")
    assert not is_valid_sku("monitor")


def test_order_creation_requires_auth_and_confirmation():
    assert can_create_order(True, True)
    assert not can_create_order(True, False)
    assert not can_create_order(False, True)

