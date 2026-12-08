from urllib.parse import quote

import httpx
import pytest

from atlas.tools.registry import registry
from atlas.tools.web_tools import _get, _public_url, register_web_tools


@pytest.fixture(autouse=True)
def tools(monkeypatch):
    monkeypatch.setattr('atlas.tools.web_tools._public_url', lambda url: url)
    registry.clear()
    register_web_tools()
    yield
    registry.clear()


def test_search_extracts_results_and_page_text(monkeypatch):
    html = '<a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.org%2Fone">First <b>item</b></a>'
    page = '<html><title>Example</title><nav>Skip</nav><main><h1>Headline</h1><p>Useful text</p><script>bad()</script></main></html>'
    def handle(request):
        if request.url.host == 'html.duckduckgo.com':
            return httpx.Response(200, text=html, headers={'content-type': 'text/html'})
        return httpx.Response(200, text=page, headers={'content-type': 'text/html'})
    class Client(httpx.Client):
        def __init__(self, **kwargs):
            super().__init__(transport=httpx.MockTransport(handle), **kwargs)
    monkeypatch.setattr('atlas.tools.web_tools.httpx.Client', Client)
    results = registry.dispatch('web_search', {'query': 'example'})
    assert results['results'] == [{'title': 'First item', 'url': 'https://example.org/one'}]
    result = registry.dispatch('read_web_page', {'url': results['results'][0]['url']})
    assert result['title'] == 'Example'
    assert 'Headline' in result['content'] and 'Useful text' in result['content']
    assert 'Skip' not in result['content'] and 'bad()' not in result['content']


def test_redirect_is_checked_again(monkeypatch):
    checked = []
    def validate(url):
        checked.append(url)
        if '127.0.0.1' in url:
            raise ValueError('private')
        return url
    monkeypatch.setattr('atlas.tools.web_tools._public_url', validate)
    class Client(httpx.Client):
        def __init__(self, **kwargs):
            super().__init__(transport=httpx.MockTransport(lambda request: httpx.Response(302, headers={'location': 'http://127.0.0.1/secret'})), **kwargs)
    monkeypatch.setattr('atlas.tools.web_tools.httpx.Client', Client)
    result = registry.dispatch('read_web_page', {'url': 'https://example.org'})
    assert result['ok'] is False and len(checked) == 2


def test_private_addresses_rejected(monkeypatch):
    monkeypatch.undo()
    with pytest.raises(ValueError, match='privado'):
        _public_url('http://127.0.0.1/admin')
    with pytest.raises(ValueError, match='credenciais'):
        _public_url('https://user:pass@example.org')


def test_size_limit(monkeypatch):
    class Client(httpx.Client):
        def __init__(self, **kwargs):
            super().__init__(transport=httpx.MockTransport(lambda request: httpx.Response(200, content=b'x' * 750_001, headers={'content-type': 'text/plain'})), **kwargs)
    monkeypatch.setattr('atlas.tools.web_tools.httpx.Client', Client)
    result = registry.dispatch('read_web_page', {'url': 'https://example.org'})
    assert result['ok'] is False and '750 KB' in result['error']
