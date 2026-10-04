"""API-to-broker transport; the API holds no broker SQL or provider credentials."""
import http.client
from urllib.parse import urlsplit
from .contracts import ContractError, canonical, strict_loads


class ConnectorDispatch:
    def __init__(self, endpoint, token):
        parsed = urlsplit(endpoint)
        if (parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.username
                or parsed.password or parsed.query or parsed.fragment or parsed.path not in ('', '/')
                or parsed.scheme == 'http' and parsed.hostname not in ('127.0.0.1','localhost','connected-broker')
                or not isinstance(token, str) or len(token) < 32):
            raise ValueError('INVALID_CONNECTED_BROKER_CONFIGURATION')
        self.endpoint, self.token = parsed, token

    def __call__(self, tenant, operation_id):
        kind = http.client.HTTPSConnection if self.endpoint.scheme == 'https' else http.client.HTTPConnection
        connection = kind(self.endpoint.hostname, self.endpoint.port, timeout=30)
        try:
            connection.request('POST', '/dispatch', canonical({'tenant_id': tenant, 'operation_id': operation_id}),
                               {'Content-Type': 'application/json', 'Authorization': 'Bearer '+self.token})
            response = connection.getresponse()
            body = response.read(65537)
            if response.status != 200 or len(body) > 65536:
                raise ContractError('CONNECTED_DISPATCH_UNAVAILABLE')
            return strict_loads(body)
        except ContractError:
            raise
        except Exception as exc:
            # The operation's durable state must be inspected. Never replay I/O.
            raise ContractError('CONNECTED_DISPATCH_UNAVAILABLE') from exc
        finally:
            connection.close()
