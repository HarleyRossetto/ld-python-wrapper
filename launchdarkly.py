import logging
from typing import Callable, Optional, Protocol
from ldclient.config import Config
from ldclient import LDClient
from ldclient.integrations import Redis
from ldclient.feature_store import CacheConfig
from ldclient.hook import Hook, Metadata, EvaluationSeriesContext
from ldclient.evaluation import EvaluationDetail

# An action receives the shared kwargs dict and mutates it.
# Multiple actions accumulate state; last write per key wins.
ConfigAction = Callable[[dict], None]


def make_launchdarkly_client(
    sdk_key: str,
    app_id: str,
    app_version: str,
    *actions: ConfigAction,
) -> LDClient:
    kwargs: dict = {"application": {"id": app_id, "version": app_version}}
    for action in actions:
        action(kwargs)
    return LDClient(Config(sdk_key, **kwargs))


# --- Built-in action factories ---

def use_offline(offline: bool = True) -> ConfigAction:
    def action(kwargs: dict) -> None:
        kwargs["offline"] = offline
    return action

# def use_stream(enabled: bool = True, uri: str | None = None) -> ConfigAction:
#     def action(kwargs: dict) -> None:
#         kwargs["stream"] = enabled
#         if uri is not None:
#             kwargs["stream_uri"] = uri
#     return action
#
# def use_events(send: bool = True, flush_interval: float | None = None) -> ConfigAction:
#     def action(kwargs: dict) -> None:
#         kwargs["send_events"] = send
#         if flush_interval is not None:
#             kwargs["flush_interval"] = flush_interval
#     return action

# def use_wrapper(name: str, version: str | None = None) -> ConfigAction:
#     def action(kwargs: dict) -> None:
#         kwargs["wrapper_name"] = name
#         if version is not None:
#             kwargs["wrapper_version"] = version
#     return action

def use_daemon_mode(prefix: str, uri: str = "rediss://my.redis.endpoint:6379", enabled: bool = True) -> ConfigAction:
    def action(kwargs: dict) -> None:
        if enabled:
            kwargs["use_ldd"] = True
            use_persistent_store(prefix=prefix, uri=uri)(kwargs)
        
    return action

def use_persistent_store(prefix: str, uri: str = "rediss://my.redis.endpoint:6379", cache: Optional[CacheConfig] = None) -> ConfigAction:
    resolved_cache = cache if cache is not None else CacheConfig(expiration=30)

    def action(kwargs: dict) -> None:
        store = Redis.new_feature_store(url=uri, prefix=prefix, caching=resolved_cache)
        kwargs["feature_store"] = store
    return action

def use_big_segments(prefix: str, uri: str = "rediss://my.redis.endpoint:6379") -> ConfigAction:
    def action(kwargs: dict) -> None:
        store = Redis.new_big_segment_store(url=uri, prefix=prefix)
        kwargs["big_segments"] = store
    return action

# Hooks
class BeforeEvaluationHook(Protocol):
    """
    The before method is called during the execution of a variation method
    before the flag value has been determined. The method is executed
    synchronously.

    :param series_context: Contains information about the evaluation being performed. This is not mutable.
    :param data: A record associated with each stage of hook invocations.
        Each stage is called with the data of the previous stage for a series.
        The input record should not be modified.
    :return: Data to use when executing the next state of the hook in the evaluation series.
    """
    def __call__(self, hook: Hook, series_context: EvaluationSeriesContext, data: dict) -> dict: ...

def with_before_evaluation_hook(name: str, hook: BeforeEvaluationHook) -> ConfigAction:
    def action(kwargs: dict) -> None:
        
        class BeforeEvaluationHookImpl(Hook):
            @property
            def metadata(self) -> Metadata:
                return Metadata(name=name)

            def before_evaluation(self, series_context: EvaluationSeriesContext, data: dict) -> dict:
                return hook(self, series_context, data)

        kwargs.setdefault("hooks", []).append(BeforeEvaluationHookImpl())
    return action

class AfterEvaluationHook(Protocol):
    """
    The after method is called during the execution of the variation method
    after the flag value has been determined. The method is executed
    synchronously.

    :param series_context: Contains read-only information about the
        evaluation being performed.
    :param data: A record associated with each stage of hook invocations.
        Each stage is called with the data of the previous stage for a series.
    :param detail: The result of the evaluation. This value should not be modified.
    :return: Data to use when executing the next state of the hook in the evaluation series.
    """
    def __call__(self, hook: Hook, series_context: EvaluationSeriesContext, data: dict, detail: EvaluationDetail) -> dict: ...

def with_after_evaluation_hook(name: str, hook: AfterEvaluationHook) -> ConfigAction:
    def action(kwargs: dict) -> None:
        
        class AfterEvaluationHookImpl(Hook):
            @property
            def metadata(self) -> Metadata:
                return Metadata(name=name)

            def after_evaluation(self, series_context: EvaluationSeriesContext, data: dict, detail: EvaluationDetail) -> dict:
                return hook(self, series_context, data, detail)

        kwargs.setdefault("hooks", []).append(AfterEvaluationHookImpl())
    return action

def with_hook(hook: Hook) -> ConfigAction:
    def action(kwargs: dict) -> None:
        kwargs.setdefault("hooks", []).append(hook)
    return action

def with_evaluation_error_log_hook(logger: logging.Logger) -> ConfigAction:
    def error_log_hook(hook: Hook, series_context: EvaluationSeriesContext, data: dict, detail: EvaluationDetail) -> dict:
        if detail.reason["kind"] == "ERROR":
            logger.error(f"Error evaluating flag '{series_context.key}': {detail.reason.get('errorKind', 'unknown error')}")
            logger.error(f"{detail.reason}")
        return data

    return with_after_evaluation_hook("ErrorLoggingHook", error_log_hook)
