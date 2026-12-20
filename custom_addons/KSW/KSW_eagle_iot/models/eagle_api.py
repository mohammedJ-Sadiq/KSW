"""Thin client for the Eagle-IoT REST API (https://api.eagle-iot.com).

Facts about the API this client relies on (verified against the live API,
Nov 2026, not documented by the vendor):

* ``POST /v2/user/login`` with ``email``, ``password`` and ``short_name``
  (the tenant) returns ``{"token": <JWT>, "ttl": <expiry, epoch ms>}``.
  The token lives about 12 hours and goes in ``Authorization: Bearer``.
* Every answer is wrapped as ``{"code", "message", "data": {"ok", "reply"}}``.
* Lists are paged through **request headers**, not query parameters:
  ``x-page`` / ``x-size`` (``-1`` / ``-1`` returns everything),
  ``x-keyword``, ``x-sortby``, ``x-sortin``. Without them a list stops at
  10 rows and query parameters such as ``?limit=`` are silently ignored.
  ``/v2/reports/history`` rejects ``-1`` and must be paged with numbers.
"""
import logging
import time

import requests

from odoo import _, api, models
from odoo.exceptions import AccessError, UserError

_logger = logging.getLogger(__name__)

DEFAULT_URL = 'https://api.eagle-iot.com'
PARAM = 'KSW_eagle_iot.%s'
TOKEN_MARGIN_MS = 5 * 60 * 1000      # refresh a token 5 minutes before it expires
TIMEOUT = 60


class EagleApiError(UserError):
    """The Eagle API answered, but not with a usable result."""

    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


class KswEagleApi(models.AbstractModel):
    _name = 'ksw.eagle.api'
    _description = 'Eagle-IoT API client'

    # ------------------------------------------------------------------
    # Access
    # ------------------------------------------------------------------
    @api.model
    def _check_user(self):
        """Every public (RPC-reachable) method of this module starts here.

        An AbstractModel has no ACL rows, so ``call_kw`` lets any logged-in
        user reach its public methods; the group check is the only gate.
        """
        if not self.env.su and not self.env.user.has_group('KSW_eagle_iot.group_eagle_user'):
            raise AccessError(_('You need the Eagle IoT / User access right to use the Eagle-IoT integration.'))

    @api.model
    def _check_manager(self):
        if not self.env.su and not self.env.user.has_group('KSW_eagle_iot.group_eagle_manager'):
            raise AccessError(_('Only an Eagle IoT Manager can do this.'))

    # ------------------------------------------------------------------
    # Configuration and token
    # ------------------------------------------------------------------
    @api.model
    def _param(self, key, default=False):
        return self.env['ir.config_parameter'].sudo().get_param(PARAM % key, default)

    @api.model
    def _set_param(self, key, value):
        self.env['ir.config_parameter'].sudo().set_param(PARAM % key, value or '')

    @api.model
    def _base_url(self):
        return (self._param('api_url') or DEFAULT_URL).rstrip('/')

    @api.model
    def _key_mode(self):
        """True when the module talks to the machine-to-machine API.

        Eagle has two APIs on the same host. The machine-to-machine one
        (``/external/...``) authenticates with an ``x-api-key`` header and is
        the one Eagle supports for integrations; the key does not open the
        older user endpoints (they answer 403). The older one needs a user
        login (e-mail, password, tenant) and offers a few extra screens
        (geofences, sites, devices, trailers, schedules, fuel analytics).
        """
        mode = self._param('auth_mode')
        if mode:
            return mode == 'api_key'
        return bool(self._param('api_key'))

    @api.model
    def _is_configured(self):
        if self._key_mode():
            return bool(self._param('api_key'))
        return all(self._param(k) for k in ('email', 'password', 'short_name'))

    @api.model
    def _login(self):
        if not self._is_configured():
            raise EagleApiError(_(
                'Eagle-IoT is not configured. Set the e-mail, password and '
                'tenant short name in Settings > Eagle IoT.'))
        body = {
            'email': self._param('email'),
            'password': self._param('password'),
            'short_name': self._param('short_name'),
        }
        try:
            resp = requests.post(self._base_url() + '/v2/user/login', json=body, timeout=TIMEOUT)
        except requests.RequestException as e:
            raise EagleApiError(_('Cannot reach the Eagle-IoT API: %s', e)) from e
        payload = self._decode(resp, '/v2/user/login')
        token = (payload or {}).get('token')
        if not token:
            raise EagleApiError(_('Eagle-IoT login failed: no token in the answer.'))
        ttl = int(payload.get('ttl') or 0) or int(time.time() * 1000) + 11 * 3600 * 1000
        self._set_param('token', token)
        self._set_param('token_expiry', str(ttl))
        return token

    @api.model
    def _get_token(self, force=False):
        token = self._param('token')
        expiry = int(self._param('token_expiry') or 0)
        if force or not token or expiry - TOKEN_MARGIN_MS <= int(time.time() * 1000):
            token = self._login()
        return token

    # ------------------------------------------------------------------
    # HTTP
    # ------------------------------------------------------------------
    @api.model
    def _decode(self, resp, path):
        try:
            data = resp.json()
        except ValueError:
            raise EagleApiError(
                _('Eagle-IoT returned a non-JSON answer for %(path)s (HTTP %(code)s).',
                  path=path, code=resp.status_code),
                status=resp.status_code) from None
        if resp.status_code >= 400 or (isinstance(data, dict) and data.get('code', 200) >= 400):
            msg = data.get('message') if isinstance(data, dict) else resp.text[:200]
            raise EagleApiError(
                _('Eagle-IoT error on %(path)s (HTTP %(code)s): %(msg)s',
                  path=path, code=resp.status_code, msg=msg),
                status=resp.status_code)
        inner = data.get('data') if isinstance(data, dict) else None
        if isinstance(inner, dict) and 'reply' in inner:
            if inner.get('ok') is False:
                raise EagleApiError(_('Eagle-IoT refused %(path)s: %(msg)s', path=path, msg=inner.get('reply')))
            return inner['reply']
        return inner if inner is not None else data

    @api.model
    def _request(self, method, path, params=None, body=None, page=None, size=None,
                 extra_headers=None, timeout=TIMEOUT, _retry=True):
        """Call the API and return the unwrapped ``reply``.

        ``page`` / ``size`` become the ``x-page`` / ``x-size`` headers.
        A 401 is answered once by logging in again (token revoked early).
        """
        key_mode = self._key_mode()
        if key_mode:
            if not self._param('api_key'):
                raise EagleApiError(_('Eagle-IoT is not configured. Set the API key in Settings > Eagle IoT.'))
            headers = {'x-api-key': self._param('api_key'), 'Accept': 'application/json'}
        else:
            headers = {'Authorization': 'Bearer %s' % self._get_token(), 'Accept': 'application/json'}
        if page is not None:
            headers['x-page'] = str(page)
        if size is not None:
            headers['x-size'] = str(size)
        headers.update(extra_headers or {})
        url = self._base_url() + path
        try:
            resp = requests.request(method, url, params=params, json=body, headers=headers, timeout=timeout)
        except requests.RequestException as e:
            raise EagleApiError(_('Cannot reach the Eagle-IoT API: %s', e)) from e
        if resp.status_code == 401 and _retry and not key_mode:
            self._get_token(force=True)
            return self._request(method, path, params=params, body=body, page=page, size=size,
                                 extra_headers=extra_headers, timeout=timeout, _retry=False)
        return self._decode(resp, path)

    @api.model
    def _get(self, path, **kw):
        return self._request('GET', path, **kw)

    @api.model
    def _post(self, path, body=None, **kw):
        return self._request('POST', path, body=body or {}, **kw)

    @api.model
    def _records(self, reply):
        """Rows of a list answer, whatever envelope Eagle used.

        Seen so far: a bare list, ``{records, totalRecords}``, ``{count,
        data}``, and ``{records: [[rows...], {count}]}`` (/fueltypes/read).
        """
        rows = reply
        if isinstance(reply, dict):
            rows = next((reply[k] for k in ('records', 'data') if isinstance(reply.get(k), list)), [])
        if not isinstance(rows, list):
            return []
        if rows and isinstance(rows[0], list):
            rows = rows[0]
        return [r for r in rows if isinstance(r, dict)]

    @api.model
    def _fetch_all(self, path, page_size=100):
        """Every row of a paged list.

        Tries the one-shot ``-1``/``-1`` form first; endpoints that reject it
        (reports history) are walked page by page until a short page.
        """
        try:
            return self._records(self._get(path, page=-1, size=-1))
        except EagleApiError as e:
            if e.status != 400:
                raise
        rows, page = [], 1
        while True:
            chunk = self._records(self._get(path, page=page, size=page_size))
            rows += chunk
            if len(chunk) < page_size or page >= 200:
                return rows
            page += 1
