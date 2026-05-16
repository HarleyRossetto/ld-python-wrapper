import launchdarkly
import time
import flags
import os
from ldclient.context import Context
import logging

from launchdarkly_builder import LDClientBuilder

l = logging.getLogger("error_logger")
someGlobalContext = Context.builder("my-app").set("version", "1.0.0").build()

# client = launchdarkly.make_launchdarkly_client("sdk-fee58be4-0a0c-424b-8c48-b6cbdca9126a", 
#                                               "myapp",
#                                               "1.0.0",
#                                                # launchdarkly.use_daemon_mode(prefix="myapp"),
#                                                # lambda kwargs: kwargs.update({"offline": True})
#                                                launchdarkly.use_big_segments(prefix="myapp"),
#                                                launchdarkly.with_evaluation_error_log_hook(l)
#                                                )

client = (LDClientBuilder(os.getenv("LD_SDK_KEY", "NOT_FOUND"), "myapp", "1.0.0") 
          .with_evaluation_error_log_hook(l)
          .with_listener_for_flag_change("TestFlag", someGlobalContext, lambda context: print(f"Flag TestFlag changed from {context.old_value} to {context.new_value}"))
             .build()
)

myFlags = flags.Flags(client)


if __name__ == "__main__":
    context = Context.builder("user-key-123").build()

    if myFlags.is_TestFlag_enabled(context):
        print("Feature TestFlag is enabled for this user.")
    else:
        print("Feature TestFlag is disabled for this user.")

    myFlags.is_xyz_enabled(context)

    while True:
        # sleep for 5 seconds to allow time for any flag change events to be processed
        time.sleep(5)
        

