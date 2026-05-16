from ldclient import LDClient, Context

class Flags:
    def __init__(self, client: LDClient):
        self._client = client

    def is_xyz_enabled(self, context: Context) -> bool:
        return self._client.variation("xyz", context, False)

    def is_TestFlag_enabled(self, context: Context) -> bool:
        return self._client.variation("TestFlag", context, False)
