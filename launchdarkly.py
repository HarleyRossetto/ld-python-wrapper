from typing import Callable, Optional
from ldclient.config import Config
from ldclient import LDClient

Setup = Callable[[Config], Config]

def make_launchdarkly_client(sdk_key, setup: Optional[Setup] = None) -> LDClient:
    from ldclient import LDClient
    from ldclient.config import Config

    config = Config(sdk_key)

    if setup is not None:
        config = setup(config)

    client = LDClient(config)
    return client
