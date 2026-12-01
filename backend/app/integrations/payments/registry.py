"""Provider-neutral payment provider registry keyed by `provider_code`."""

from app.integrations.payments.base import (
    CheckoutInitiationRequest,
    CheckoutInitiationResult,
    ProviderCode,
    ProviderCredentialsConfig,
    ProviderStatusResult,
    UnifiedPaymentProvider,
)
from app.integrations.payments.mpesa.daraja import DarajaMpesaAdapter
from app.integrations.payments.pesapal.adapter import PesapalAdapter


class UnsupportedPaymentProviderError(KeyError):
    """Raised when dispatching to an unregistered or unknown payment provider_code."""


class PaymentProviderRegistry:
    """Registry that dispatches payment operations by `provider_code` without leaking
    provider-specific credentials or behavior across providers."""

    def __init__(self) -> None:
        self._providers: dict[str, UnifiedPaymentProvider] = {}

    def register(self, provider: UnifiedPaymentProvider) -> None:
        code = provider.provider_code.strip().upper()
        if not code:
            raise ValueError("Provider code cannot be empty.")
        self._providers[code] = provider

    def get(self, provider_code: str) -> UnifiedPaymentProvider:
        normalized = (provider_code or "").strip().upper()
        provider = self._providers.get(normalized)
        if provider is None:
            raise UnsupportedPaymentProviderError(
                f"Unsupported payment provider: {provider_code!r}"
            )
        return provider

    def supported_providers(self) -> tuple[str, ...]:
        return tuple(sorted(self._providers.keys()))

    def initiate_checkout(
        self,
        provider_code: ProviderCode | str,
        config: ProviderCredentialsConfig,
        request: CheckoutInitiationRequest,
    ) -> CheckoutInitiationResult:
        provider = self.get(provider_code)
        return provider.initiate_checkout(config, request)

    def query_transaction_status(
        self,
        provider_code: ProviderCode | str,
        config: ProviderCredentialsConfig,
        provider_checkout_id: str,
    ) -> ProviderStatusResult:
        provider = self.get(provider_code)
        return provider.query_transaction_status(config, provider_checkout_id)


def build_default_payment_provider_registry() -> PaymentProviderRegistry:
    """Construct the standard WiFlow payment provider registry (MPESA_DARAJA + PESAPAL)."""
    registry = PaymentProviderRegistry()
    registry.register(DarajaMpesaAdapter())
    registry.register(PesapalAdapter())
    return registry
