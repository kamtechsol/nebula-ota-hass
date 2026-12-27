import habluetooth.util
import pytest

habluetooth.util.recover_adapter = None  # the test plugin patches a name this version lacks

pytest_plugins = "pytest_homeassistant_custom_component"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield
