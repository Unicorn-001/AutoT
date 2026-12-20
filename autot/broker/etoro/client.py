"""Fixed-host transport; never log headers, response bodies or transport errors."""
from dataclasses import dataclass, field
from decimal import Decimal
import json
import math
import os
import re
import time
from uuid import uuid4

import requests
from autot.deployment import local_broker, require_local_broker
from autot.runtime_coordination import coordinated_request


class BrokerError(ValueError):
    def __init__(self, message, *, uncertain=False, operation=None, status=None):
        super().__init__(message)
        self.uncertain = uncertain
        self.operation = operation
        self.status = status


@dataclass(frozen=True)
class Config:
    api_key: str = field(repr=False)
    user_key: str = field(repr=False)
    mode: str = 'demo'
    timeout: float = 10
    retries: int = 2
    account_id: str | None = None

    def __post_init__(self):
        if self.mode != 'demo':
            raise BrokerError('Only ETORO_TRADING_MODE=demo is supported. Real-money execution is disabled.')
        if not math.isfinite(self.timeout) or not 0 < self.timeout <= 60 or not 0 <= self.retries <= 4:
            raise BrokerError('Invalid eToro timeout/retry settings.')

    @classmethod
    @local_broker
    def from_env(cls):
        try:
            return cls(os.getenv('ETORO_API_KEY', ''), os.getenv('ETORO_USER_KEY', ''),
                       os.getenv('ETORO_TRADING_MODE', 'demo'),
                       float(os.getenv('ETORO_TIMEOUT_SECONDS', '10')),
                       int(os.getenv('ETORO_MAX_RETRIES', '2')))
        except (TypeError, ValueError) as error:
            if isinstance(error, BrokerError):
                raise
            raise BrokerError('Invalid eToro timeout/retry settings.') from None

    @property
    def configured(self):
        return bool(self.api_key and self.user_key)


class Client:
    @local_broker
    def __init__(self, config=None, *, session=None, sleep=time.sleep, execution_binding=None):
        self.config = config or Config.from_env()
        self.session = session or requests.Session()
        self.sleep = sleep
        from autot.broker.identity import ExecutionBinding
        self._bound_config = self.config
        self.execution_binding = execution_binding or ExecutionBinding.capture(
            mode=self.config.mode, account_id=self.config.account_id)

    @local_broker
    def require_execution(self, *, journal=None, paper=None):
        from pathlib import Path
        from autot.broker.identity import ExecutionBinding
        from autot.broker.recovery import require_execution_allowed
        binding = self.execution_binding
        if (not isinstance(binding, ExecutionBinding) or self.config != self._bound_config
                or binding.mode != self.config.mode or binding.account_id != self.config.account_id
                or (journal is not None and Path(journal).absolute() != binding.journal)
                or (paper is not None and Path(paper).absolute() != binding.paper)):
            raise BrokerError('Broker recovery quarantine: execution binding changed or mismatched')
        require_execution_allowed(binding)

    def clean(self, value):
        """Redact even a malicious echoed credential before persistence/display."""
        if isinstance(value, dict):
            return {self.clean(k): self.clean(v) for k, v in value.items()
                    if k.lower() not in ('token', 'x-api-key', 'x-user-key', 'authorization')}
        if isinstance(value, list):
            return [self.clean(v) for v in value]
        if isinstance(value, str):
            for secret in (self.config.api_key, self.config.user_key):
                if secret:
                    value = value.replace(secret, '[REDACTED]')
        return value

    def error_detail(self, response):
        """Allow only bounded scalar error fields, never raw bodies or headers."""
        def normalize(value):
            # Remove controls (including Unicode format characters) before any
            # redaction: removing them afterwards can reconstruct a credential.
            return ' '.join(''.join(c for c in value if c.isprintable()).split())

        secrets = {normalize(key) for key in (self.config.api_key, self.config.user_key)}
        if '' in secrets:
            return ''  # Cannot safely match a credential erased by normalization.
        pattern = re.compile('|'.join(re.escape(key) for key in sorted(secrets, key=len, reverse=True)))
        try:
            body = json.loads(response.text)
        except (ValueError, TypeError):
            return ''
        if not isinstance(body, dict):
            return ''
        envelope = body.get('error')
        if isinstance(envelope, dict):
            body = envelope
        parts = []
        for names in (('errorCode', 'code'), ('errorMessage', 'message')):
            value = next((body[k] for k in names if isinstance(body.get(k), (str, int))), None)
            if value is None:
                continue
            value = normalize(str(value))
            # A message can itself contain an echoed header dump. Omit it entirely.
            if re.search(r'x-api-key|x-user-key|authorization|cookie|token', value, re.I):
                continue
            # Replace in one pass, longest first, before truncating so a cutoff
            # cannot leave the beginning of an echoed key visible.
            value = pattern.sub('[REDACTED]', value)[:240]
            if value:
                parts.append(value)
        detail = '; '.join(parts)
        # Joining fields or inserting a replacement marker must not recreate a
        # configured key. Prefer the operation/status-only diagnostic if unsure.
        return '' if any(key in detail for key in secrets) else detail

    @local_broker
    @coordinated_request
    def request(self, method, path, *, params=None, payload=None, request_id=None):
        if self.config.mode != 'demo' or not self.config.configured:
            raise BrokerError('Demo credentials are required.')
        allowed = path.startswith(('/api/v1/market-data/', '/api/v2/market-data/',
                                   '/api/v1/trading/info/demo/', '/api/v2/trading/info/demo/',
                                   '/api/v1/trading/execution/demo/', '/api/v2/trading/execution/demo/'))
        if not allowed or any(x in path for x in ('..', '?', '#', '%', '\\')):
            raise BrokerError('Endpoint is disabled in demo V1.')
        mutation = '/execution/' in path
        if mutation:
            self.require_execution()
        operation = {
            '/api/v1/market-data/search': 'instrument_search',
            '/api/v2/market-data/instruments/search': 'instrument_search',
            '/api/v1/market-data/instruments/rates': 'market_rates',
        }.get(path, 'api_request')
        attempts = 1 if mutation else self.config.retries + 1
        for attempt in range(attempts):
            # A cached client can resume a retry after the launch environment changes.
            require_local_broker()
            headers = {'x-api-key': self.config.api_key, 'x-user-key': self.config.user_key,
                       'x-request-id': request_id or str(uuid4()), 'Content-Type': 'application/json'}
            try:
                response = self.session.request(method, 'https://public-api.etoro.com' + path,
                    headers=headers, params=params, json=payload, timeout=self.config.timeout,
                    allow_redirects=False)
            except requests.RequestException:
                raise BrokerError(f'eToro {operation}: timeout or connection failure.',
                                  uncertain=mutation, operation=operation) from None
            if response.status_code == 429 and attempt + 1 < attempts:
                try:
                    delay = max(2 ** attempt, float(response.headers.get('Retry-After', 0)))
                except ValueError:
                    delay = 2 ** attempt
                if not math.isfinite(delay) or delay > 30:
                    raise BrokerError(f'eToro {operation}: HTTP 429; retry later.',
                                      operation=operation, status=429)
                self.sleep(delay)
                continue
            if not 200 <= response.status_code < 300:
                detail = self.error_detail(response)
                message = f'eToro {operation}: HTTP {response.status_code}.'
                if detail:
                    message += ' ' + detail
                raise BrokerError(message, operation=operation, status=response.status_code,
                                  uncertain=mutation and (response.status_code >= 500 or response.status_code == 408))
            try:
                result = self.clean(json.loads(response.text, parse_float=Decimal))
                if not isinstance(result, dict):
                    raise ValueError()
                return result
            except (ValueError, TypeError):
                raise BrokerError(f'eToro {operation}: invalid response.',
                                  uncertain=mutation, operation=operation, status=response.status_code) from None
