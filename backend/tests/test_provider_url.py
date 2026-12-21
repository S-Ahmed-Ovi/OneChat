"""Provider base URLs: https for remote services; http only for a model server on this machine or network."""
import pytest

from onechat.core.urls import is_local_host


@pytest.mark.parametrize("host", ["localhost", "127.0.0.1", "host.docker.internal", "ollama", "192.168.1.20",
                                  "10.0.0.5", "172.20.0.3", "gpu-box.local", "::1", "[::1]"])
def test_local_hosts(host):
    assert is_local_host(host)


@pytest.mark.parametrize("host", ["api.example.com", "8.8.8.8", "1.1.1.1", "example.local.com"])
def test_remote_hosts(host):
    assert not is_local_host(host)


def test_check_url():
    pytest.importorskip("sqlalchemy")
    from onechat.core.errors import ValidationFailed
    from onechat.services.providers import _check_url
    assert _check_url("http://host.docker.internal:11434/v1/") == "http://host.docker.internal:11434/v1"
    assert _check_url("https://api.example.com/v1") == "https://api.example.com/v1"
    for bad in ("http://api.example.com/v1", "ftp://localhost/v1", "https://u:p@api.example.com/v1"):
        with pytest.raises(ValidationFailed):
            _check_url(bad)
