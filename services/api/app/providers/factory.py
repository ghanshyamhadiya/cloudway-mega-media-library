from app.providers.base import CloudProvider, ProviderUnavailableError


class ProviderFactory:
    """Resolves a provider adapter by the persisted account provider name.

    TeraBox is intentionally not registered until an approved official app and
    verified API contract are available. Keeping dispatch here prevents routes
    from silently treating future provider credentials as MEGA sessions.
    """

    def __init__(self, providers: dict[str, CloudProvider]) -> None:
        self._providers = providers

    def get(self, provider: str) -> CloudProvider:
        adapter = self._providers.get(provider.casefold())
        if adapter is None:
            raise ProviderUnavailableError
        return adapter
