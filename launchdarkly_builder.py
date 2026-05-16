import logging
from typing import Optional, Callable
from ldclient.config import Config
from ldclient import LDClient
from ldclient.interfaces import FlagValueChange
from ldclient.context import Context
from ldclient.integrations import Redis
from ldclient.feature_store import CacheConfig
from ldclient.hook import Hook, Metadata, EvaluationSeriesContext
from ldclient.evaluation import EvaluationDetail

from launchdarkly import BeforeEvaluationHook, AfterEvaluationHook, ConfigAction


class LDClientBuilder:
    def __init__(self, sdk_key: str, app_id: str, app_version: str) -> None:
        """
        Creates a new builder for constructing an :class:`ldclient.LDClient`.

        :param sdk_key: The SDK key for your LaunchDarkly environment.
        :param app_id: A unique identifier for the application where the SDK is running,
            for example ``"authentication-service"``. Used only alphanumeric characters,
            hyphens, periods, and underscores. Spaces are converted to hyphens.
            See: https://launchdarkly.com/docs/sdk/features/app-config
        :param app_version: A unique identifier for the version of the application,
            for example a semantic version ``"1.0.0"`` or a full git commit SHA.
            Required when using engineering insights for deployment tracking.
            See: https://launchdarkly.com/docs/sdk/features/app-config
        """
        self._sdk_key = sdk_key
        self._kwargs: dict = {"application": {"id": app_id, "version": app_version}}
        self.__flag_change_listeners = []

    def configure(self, **kwargs) -> LDClientBuilder:
        """
        Sets one or more :class:`ldclient.config.Config` parameters directly by name.
        Any valid keyword argument accepted by ``Config.__init__`` can be passed here.
        Multiple calls merge into the same kwargs dict; last write per key wins.

        Use this as an escape hatch for Config options that do not have a dedicated
        builder method.

        :param kwargs: Keyword arguments matching :class:`ldclient.config.Config` parameters.
        """
        self._kwargs.update(kwargs)
        return self

    def configure_with(self, action: ConfigAction) -> LDClientBuilder:
        """
        Applies a :data:`launchdarkly.ConfigAction` callable to the internal kwargs dict.
        Use this to encapsulate multi-property configuration logic, capture values from
        the surrounding application context (environment variables, config files, other
        subsystems), or pass an inline lambda for one-off overrides.

        Example::

            def use_from_env(kwargs: dict) -> None:
                kwargs["stream_uri"] = os.getenv("LD_STREAM_URI")
                kwargs["flush_interval"] = float(os.getenv("LD_FLUSH_INTERVAL", "5"))

            builder.configure_with(use_from_env)
            builder.configure_with(lambda kw: kw.update({"offline": True}))

        :param action: A callable that receives the shared kwargs dict and mutates it.
        """
        action(self._kwargs)
        return self

    def use_offline(self, enabled: bool = True) -> LDClientBuilder:
        """
        Sets the client to offline mode. In offline mode, all flag evaluations return
        their fallback values and no network requests are made to LaunchDarkly. This is
        suitable for unit testing or on-premises deployments that should not contact
        LaunchDarkly.

        See: https://launchdarkly.com/docs/sdk/features/offline-mode

        :param enabled: Whether to enable offline mode. Defaults to ``True``.
        """
        self._kwargs["offline"] = enabled
        return self

    def use_daemon_mode(self, prefix: str, uri: str = "rediss://my.redis.endpoint:6379") -> LDClientBuilder:
        """
        Configures the client to use the LaunchDarkly Relay Proxy in **daemon mode**.
        In this mode, the SDK does not connect to LaunchDarkly directly. Instead it reads
        flag state from a Redis store that the Relay Proxy keeps up to date. Streaming and
        polling are disabled. Implicitly calls :meth:`use_persistent_store`.

        Use daemon mode when running in serverless environments or with PHP, where
        persistent streaming connections are impractical.

        See: https://docs.launchdarkly.com/home/relay-proxy/using#using-daemon-mode

        :param prefix: A string prefix used to namespace Redis keys, for example ``"myapp"``.
        :param uri: The Redis connection URI. Defaults to ``"rediss://my.redis.endpoint:6379"``.
        """
        self._kwargs["use_ldd"] = True
        return self.use_persistent_store(prefix=prefix, uri=uri)

    def use_proxy_mode(self, stream_uri: str = "https://stream.launchdarkly.prod.org", events_uri: Optional[str] = None, base_uri: Optional[str] = None) -> LDClientBuilder:
        """
        Configures the client to use the LaunchDarkly Relay Proxy in **proxy mode**.
        In proxy mode, the SDK connects to the Relay Proxy instead of directly to
        LaunchDarkly for streaming, events, and polling. This reduces the number of
        outbound connections from your infrastructure to LaunchDarkly.

        If ``events_uri`` or ``base_uri`` are not provided, they default to ``stream_uri``.

        See: https://launchdarkly.com/docs/sdk/features/relay-proxy-configuration

        :param stream_uri: The URI of the Relay Proxy's streaming endpoint.
        :param events_uri: The URI for sending analytics events. Defaults to ``stream_uri``.
        :param base_uri: The URI for the polling/base endpoint. Defaults to ``stream_uri``.
        """
        self._kwargs["stream_uri"] = stream_uri
        self._kwargs["events_uri"] = events_uri if events_uri is not None else stream_uri
        self._kwargs["base_uri"] = base_uri if base_uri is not None else stream_uri
        return self

    def use_persistent_store(self, prefix: str, uri: str = "rediss://my.redis.endpoint:6379", cache: Optional[CacheConfig] = None) -> LDClientBuilder:
        """
        Configures the client to use Redis as a persistent feature store, while still
        maintaining a live connection to LaunchDarkly for updates. The SDK writes flag
        data to Redis and reads from an in-memory cache first, falling back to Redis when
        the cache expires.

        Use this when you want flag data to survive application restarts without
        switching to daemon mode. For daemon mode (no direct LaunchDarkly connection),
        use :meth:`use_daemon_mode` instead.

        See: https://launchdarkly.com/docs/sdk/features/storing-data

        :param prefix: A string prefix used to namespace Redis keys, for example ``"myapp"``.
        :param uri: The Redis connection URI. Defaults to ``"rediss://my.redis.endpoint:6379"``.
        :param cache: Cache TTL configuration. Defaults to :class:`ldclient.feature_store.CacheConfig`
            with a 30-second expiration.
        """
        resolved_cache = cache if cache is not None else CacheConfig(expiration=30)
        self._kwargs["feature_store"] = Redis.new_feature_store(url=uri, prefix=prefix, caching=resolved_cache)
        return self

    def use_big_segments(self, prefix: str, uri: str = "rediss://my.redis.endpoint:6379") -> LDClientBuilder:
        """
        Configures Redis as the persistent store for big segments. Big segments are
        list-based segments or segments synced from external tools that can contain an
        arbitrarily large number of contexts.

        This configuration is separate from :meth:`use_persistent_store` — you may use
        the same or a different Redis instance for big segments and feature flag storage.
        The Relay Proxy or a persistent store integration must be configured to keep the
        big segment store up to date.

        See: https://launchdarkly.com/docs/sdk/features/big-segments

        :param prefix: A string prefix used to namespace Redis keys, for example ``"myapp"``.
        :param uri: The Redis connection URI. Defaults to ``"rediss://my.redis.endpoint:6379"``.
        """
        self._kwargs["big_segments"] = Redis.new_big_segment_store(url=uri, prefix=prefix)
        return self

    def with_before_evaluation_hook(self, name: str, hook: BeforeEvaluationHook) -> LDClientBuilder:
        """
        Adds a hook that runs **before** each flag evaluation. The hook receives the
        evaluation context and a data dict it can populate; the data dict is passed
        forward to the corresponding :meth:`with_after_evaluation_hook`.

        Multiple hooks are executed in registration order.

        See: https://launchdarkly.com/docs/sdk/features/hooks

        :param name: A unique name identifying this hook, used in logging and diagnostics.
        :param hook: A :class:`launchdarkly.BeforeEvaluationHook` callable with the signature
            ``(hook, series_context, data) -> dict``.
        """
        class BeforeEvaluationHookImpl(Hook):
            @property
            def metadata(self) -> Metadata:
                return Metadata(name=name)

            def before_evaluation(self, series_context: EvaluationSeriesContext, data: dict) -> dict:
                return hook(self, series_context, data)

        self._kwargs.setdefault("hooks", []).append(BeforeEvaluationHookImpl())
        return self

    def with_after_evaluation_hook(self, name: str, hook: AfterEvaluationHook) -> LDClientBuilder:
        """
        Adds a hook that runs **after** each flag evaluation, once the flag value has
        been determined. The hook receives the evaluation result via
        :class:`ldclient.evaluation.EvaluationDetail` and the data dict populated by
        the corresponding before-evaluation stage.

        Multiple hooks are executed in reverse registration order (last registered runs first).

        See: https://launchdarkly.com/docs/sdk/features/hooks

        :param name: A unique name identifying this hook, used in logging and diagnostics.
        :param hook: An :class:`launchdarkly.AfterEvaluationHook` callable with the signature
            ``(hook, series_context, data, detail) -> dict``.
        """
        class AfterEvaluationHookImpl(Hook):
            @property
            def metadata(self) -> Metadata:
                return Metadata(name=name)

            def after_evaluation(self, series_context: EvaluationSeriesContext, data: dict, detail: EvaluationDetail) -> dict:
                return hook(self, series_context, data, detail)

        self._kwargs.setdefault("hooks", []).append(AfterEvaluationHookImpl())
        return self

    def with_hook(self, hook: Hook) -> LDClientBuilder:
        """
        Adds a fully implemented :class:`ldclient.hook.Hook` instance directly.
        Use this when you have an existing hook implementation (for example, a
        LaunchDarkly-provided OpenTelemetry tracing hook) and want to register it
        without wrapping it in a builder callback.

        Multiple hooks are accumulated and all registered on the client at build time.

        See: https://launchdarkly.com/docs/sdk/features/hooks

        :param hook: A :class:`ldclient.hook.Hook` instance to register.
        """
        self._kwargs.setdefault("hooks", []).append(hook)
        return self

    def with_evaluation_error_log_hook(self, logger: logging.Logger) -> LDClientBuilder:
        """
        Adds a convenience after-evaluation hook that logs an error whenever a flag
        evaluation returns a result with ``reason.kind == "ERROR"``. The log message
        includes the flag key and the ``errorKind`` from the evaluation reason.

        Internally this registers an :meth:`with_after_evaluation_hook` named
        ``"ErrorLoggingHook"``.

        See: https://launchdarkly.com/docs/sdk/features/hooks

        :param logger: A :class:`logging.Logger` instance to write error messages to.
        """
        def error_log_hook(hook: Hook, series_context: EvaluationSeriesContext, data: dict, detail: EvaluationDetail) -> dict:
            if detail.reason["kind"] == "ERROR":
                logger.error(f"Error evaluating flag '{series_context.key}': errorKind={detail.reason.get('errorKind', 'unknown error')}")
                # logger.error(f"{detail.reason}")
            return data

        return self.with_after_evaluation_hook("ErrorLoggingHook", error_log_hook)


    def with_listener_for_flag_change(self, flagKey: str, ctx: Context, listener: Callable[[FlagValueChange], None]) -> LDClientBuilder:
        """
        Registers a listener that is notified whenever the evaluated value of a specific
        flag changes for a given context. The listener is called with a
        :class:`ldclient.interfaces.FlagValueChange` containing the old and new values.

        Listeners are registered on the client's :attr:`ldclient.LDClient.flag_tracker`
        after :meth:`build` is called, since the client instance is required to register them.

        See: https://launchdarkly.com/docs/sdk/features/flag-changes

        :param flagKey: The key of the feature flag to watch.
        :param ctx: The :class:`ldclient.context.Context` to evaluate the flag against
            when detecting changes.
        :param listener: A callable that receives a :class:`ldclient.interfaces.FlagValueChange`
            when the flag value changes.
        """
        # Cache the listener to be added after the client is built, since the client instance is needed to register the listener
        self.__flag_change_listeners.append((flagKey, ctx, listener))
        return self

    def build(self) -> LDClient:
        """
        Constructs and returns the :class:`ldclient.LDClient` using the accumulated
        configuration. Calls ``Config(sdk_key, **kwargs)`` once with all configured
        parameters, then registers any flag change listeners.

        This method should be called once after all builder methods have been chained.
        """
        client = LDClient(Config(self._sdk_key, **self._kwargs))

        # After the client is created, we can register any flag change listeners that were added to the builder
        for flagKey, ctx, listener in self.__flag_change_listeners:
            client.flag_tracker.add_flag_value_change_listener(flagKey, ctx, listener)

        return client
