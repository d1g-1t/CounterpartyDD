from counterparty_dd.api.app import create_app
from counterparty_dd.core.config import get_settings
from counterparty_dd.core.logging import configure_logging
from counterparty_dd.infrastructure.container import build_container

configure_logging()
app = create_app(build_container(get_settings()))
