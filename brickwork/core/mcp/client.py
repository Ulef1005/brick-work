"""The two API transports. Neither calls domain services."""
import requests


def _encode_text(text):
    try:
        return text.encode('utf-8'), None
    except UnicodeEncodeError:
        return None, (422, {'code': 'validation_failed', 'status': 422, 'detail': 'The text is not valid UTF-8 (a lone surrogate).'})


def _form_values(form):
    """`form` as the texts a multipart body carries (a boolean as `true` or `false`), or the refusal of a value that is not UTF-8."""
    values = {key: str(value).lower() if isinstance(value, bool) else str(value) for key, value in form.items() if value is not None}
    for value in values.values():
        _, error = _encode_text(value)
        if error is not None:
            return None, error
    return values, None


class InProcessClient:
    def __init__(self, app, token, remote_addr=None):
        # The caller's address, so the token back-off counts each MCP client on its own (#59).
        self.app, self.token, self.remote_addr = app, token, remote_addr

    def request(self, method, path, *, query=None, body=None, headers=None, text=None, form=None):
        with self.app.test_client() as client:
            extra = {'environ_base': {'REMOTE_ADDR': self.remote_addr}} if self.remote_addr else {}
            if form is not None:
                values, error = _form_values(form)
                if error is not None:
                    return error
                extra.update(data=values, content_type='multipart/form-data')
            elif text is not None:
                encoded, error = _encode_text(text)
                if error is not None:
                    return error
                extra.update(data=encoded, content_type='text/plain; charset=utf-8')
            else:
                extra.update(json=body)
            response = client.open('/api/v2' + path, method=method,
                query_string=query, **extra,
                headers={'Authorization': 'Bearer ' + self.token, 'X-Brickwork-Channel': 'mcp', **(headers or {})})
            return response.status_code, response.get_json(silent=True) if response.is_json else response.get_data(as_text=True)


class HTTPClient:
    """`base_url` is the API root, for a default install `http://127.0.0.1:3333/api/v2`."""

    def __init__(self, base_url, token):
        self.base_url, self.token = base_url.rstrip('/'), token

    def request(self, method, path, *, query=None, body=None, headers=None, text=None, form=None):
        try:
            head = {'Authorization': 'Bearer ' + self.token, 'X-Brickwork-Channel': 'mcp', **(headers or {})}
            if form is not None:
                values, error = _form_values(form)
                if error is not None:
                    return error
                # A part without a file name is a form value: requests then sends multipart, not a URL-encoded body.
                payload = {'files': [(key, (None, value)) for key, value in values.items()]}
            elif text is not None:
                head['Content-Type'] = 'text/plain; charset=utf-8'
                encoded, error = _encode_text(text)
                if error is not None:
                    return error
                payload = {'data': encoded}
            else:
                payload = {'json': body}
            response = requests.request(method, self.base_url + path, params=query,
                headers=head, timeout=30, allow_redirects=False, **payload)
            try:
                value = response.json()
            except ValueError:
                if 'html' in (response.headers.get('Content-Type') or '').lower():   # the web app, not the API (#152)
                    return 502, {'code': 'not_the_api', 'status': 502,
                                 'detail': 'This address answers with a web page, not the Brick Work API: --api-url ends in /api/v2'}
                value = response.text
            return response.status_code, value
        except requests.RequestException:
            # Transport exceptions can include URLs or credentials. Keep them private.
            return 503, {'code': 'api_unavailable', 'status': 503, 'detail': 'API unavailable'}
