"""The TAMM (Elm) HTTP client: OAuth2 client credentials, X-User-Id, and
TAMM's answer turned into either JSON or one readable TammError."""
import logging
import time

import requests

_logger = logging.getLogger(__name__)

TIMEOUT = 30
# (token_url, client_id) -> (token, expires at). Per worker process; a token
# lives a few minutes, so losing it on restart costs one extra call.
_TOKENS = {}


class TammError(Exception):
    """TAMM refused or could not be reached. The message is for the operator;
    status is TAMM's HTTP status when it answered."""

    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


class TammClient:

    def __init__(self, env):
        get = env['ir.config_parameter'].sudo().get_param
        self.base_url = (get('ksw_tamm.base_url') or '').rstrip('/')
        self.token_url = get('ksw_tamm.token_url') or ''
        self.client_id = get('ksw_tamm.client_id') or ''
        self.client_secret = get('ksw_tamm.client_secret') or ''
        self.user_id = get('ksw_tamm.user_id') or ''
        # A fixed token, for a test server that takes any (the local mock).
        self.access_token = get('ksw_tamm.access_token') or ''

    def _token(self):
        if not self.token_url:
            if not self.access_token:
                raise TammError('TAMM is not connected: set a token URL and client, or an access token, '
                                'in Settings ▸ TAMM.')
            return self.access_token
        key = (self.token_url, self.client_id)
        token, expires = _TOKENS.get(key, (None, 0))
        if token and expires > time.time() + 30:
            return token
        try:
            res = requests.post(self.token_url, timeout=TIMEOUT, data={
                'grant_type': 'client_credentials',
                'client_id': self.client_id, 'client_secret': self.client_secret})
        except requests.RequestException as e:
            # The operator gets a sentence; the connection detail goes to the log.
            _logger.warning('TAMM login unreachable: %s', e)
            raise TammError('TAMM could not be reached. Try again in a few minutes; if it keeps failing, '
                            'tell IT (details are in the server log).') from e
        if res.status_code != 200:
            raise TammError('TAMM login refused (%s): %s' % (res.status_code, res.text[:300]))
        body = res.json()
        _TOKENS[key] = (body['access_token'], time.time() + int(body.get('expires_in') or 60))
        return body['access_token']

    def call(self, method, path, payload=None, conversation=None, params=None):
        """One TAMM call. Returns the JSON body ({} when empty); raises
        TammError with TAMM's own message when it refuses."""
        if not self.base_url:
            raise TammError('TAMM is not connected: set the API URL in Settings ▸ TAMM.')
        headers = {'Authorization': 'Bearer %s' % self._token(), 'Accept': 'application/json'}
        if self.user_id:
            headers['X-User-Id'] = self.user_id
        if conversation:
            headers['X-Conversation-Id'] = conversation
        url = self.base_url + path
        try:
            res = requests.request(method, url, json=payload, params=params, headers=headers, timeout=TIMEOUT)
        except requests.RequestException as e:
            _logger.warning('TAMM %s %s unreachable: %s', method, path, e)
            raise TammError('TAMM could not be reached. Try again in a few minutes; if it keeps failing, '
                            'tell IT (details are in the server log).') from e
        _logger.info('TAMM %s %s -> %s', method, path, res.status_code)
        if res.status_code >= 400:
            raise TammError(self._error_text(res), status=res.status_code)
        if not res.content:
            return {}
        try:
            return res.json()
        except ValueError:
            return {}

    @staticmethod
    def _error_text(res):
        try:
            body = res.json()
        except ValueError:
            return 'TAMM answered %s: %s' % (res.status_code, res.text[:300])
        message = body.get('message') if isinstance(body, dict) else None
        if isinstance(message, dict):
            message = ' / '.join(v for v in (message.get('ar'), message.get('en')) if v)
        message = message or (body.get('detail') or body.get('title') if isinstance(body, dict) else None)
        return 'TAMM answered %s: %s' % (res.status_code, message or str(body)[:300])
