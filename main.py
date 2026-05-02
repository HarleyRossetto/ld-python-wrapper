import launchdarkly
import flags
from ldclient.context import Context

client = launchdarkly.make_launchdarkly_client("sdk-abcd1234")
myFlags = flags.Flags(client)

def main():
    context = Context.builder("user-key-123").build()

    if myFlags.is_xyz_enabled(context):
        print("Feature XYZ is enabled for this user.")
