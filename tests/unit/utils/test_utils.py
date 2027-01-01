import io
import json
from pathlib import Path
from unittest.mock import patch

import pytest
import requests
from PIL import Image

from openfoodfacts.utils import (
    DEFAULT_HTTP_TIMEOUT,
    AssetLoadingException,
    fetch_etag,
    get_asset_from_url,
    get_image_from_url,
    http_session,
    jsonl_iter,
    jsonl_iter_fp,
    should_download_file,
)


def test_get_image_from_url(requests_mock):
    # Test case 1: Valid image URL
    image_url = "https://example.com/image.jpg"

    f = io.BytesIO()
    # Create a white image file
    Image.new("RGB", (100, 100), "white").save(f, format="JPEG")
    f.seek(0)
    image_data = f.read()
    requests_mock.get(image_url, content=image_data)
    image = get_image_from_url(image_url)
    assert isinstance(image, Image.Image)

    struct = get_image_from_url(image_url, return_struct=True)
    assert struct.url == image_url
    assert struct.response is not None and struct.response.status_code == 200
    assert struct.image == image

    # Test case 2: Invalid image URL
    invalid_image_url = "https://example.com/invalid_image.jpg"
    requests_mock.get(invalid_image_url, content=b"invalid-image")
    with pytest.raises(AssetLoadingException):
        get_image_from_url(invalid_image_url)

    # Same with error_raise=False
    assert get_image_from_url(invalid_image_url, error_raise=False) is None

    # Same thing with struct
    struct = get_image_from_url(
        invalid_image_url, return_struct=True, error_raise=False
    )
    assert struct.url == invalid_image_url
    assert struct.response is not None and struct.response.status_code == 200
    assert struct.image is None
    assert struct.error == "Cannot identify image https://example.com/invalid_image.jpg"

    # Test case 3: Image URL with connection error
    connection_error_url = "https://example.com/connection_error.jpg"
    requests_mock.get(connection_error_url, exc=requests.exceptions.ConnectionError)
    with pytest.raises(AssetLoadingException):
        get_image_from_url(connection_error_url)

    # Same but with error_raise=False
    assert get_image_from_url(connection_error_url, error_raise=False) is None

    # Same but with return_struct=True
    struct = get_image_from_url(
        connection_error_url, return_struct=True, error_raise=False
    )
    assert struct.url == connection_error_url
    assert struct.response is None
    assert struct.image is None
    assert struct.error == "Cannot download https://example.com/connection_error.jpg"

    # Test case 4: Image URL with HTTP error
    http_error_url = "https://example.com/http_error.jpg"
    requests_mock.get(http_error_url, status_code=404)
    with pytest.raises(AssetLoadingException):
        get_image_from_url(http_error_url)


@pytest.mark.parametrize(
    "exception",
    [
        requests.exceptions.TooManyRedirects,
        requests.exceptions.ChunkedEncodingError,
        requests.exceptions.InvalidURL,
    ],
)
def test_get_image_from_url_request_error(requests_mock, exception):
    url = "https://example.com/image.jpg"
    requests_mock.get(url, exc=exception)

    with pytest.raises(AssetLoadingException) as exc_info:
        get_image_from_url(url)
    assert isinstance(exc_info.value.__cause__, exception)

    assert get_image_from_url(url, error_raise=False) is None
    result = get_image_from_url(url, error_raise=False, return_struct=True)
    assert result.image is None
    assert result.error == f"Cannot download {url}"


def test_should_download_file():
    url = "https://example.com/file"
    filepath = Path("/path/to/file")

    # Test case 1: File does not exist
    with patch.object(Path, "is_file", return_value=False):
        assert (
            should_download_file(
                url, filepath, force_download=False, download_newer=False
            )
            is True
        )

    # Test case 2: Force download
    with patch.object(Path, "is_file", return_value=True):
        assert (
            should_download_file(
                url, filepath, force_download=True, download_newer=False
            )
            is True
        )

    # Test case 3: Download newer with same ETag
    with (
        patch.object(Path, "is_file", return_value=True),
        patch("openfoodfacts.utils.get_file_etag", return_value="etag123"),
        patch("openfoodfacts.utils.fetch_etag", return_value="etag123"),
    ):
        assert (
            should_download_file(
                url, filepath, force_download=False, download_newer=True
            )
            is False
        )

    # Test case 4: Download newer with different ETag
    with (
        patch.object(Path, "is_file", return_value=True),
        patch("openfoodfacts.utils.get_file_etag", return_value="etag123"),
        patch("openfoodfacts.utils.fetch_etag", return_value="etag456"),
    ):
        assert (
            should_download_file(
                url, filepath, force_download=False, download_newer=True
            )
            is True
        )

    # Test case 5: No force download and no download newer, the file
    # exists so we don't download it again
    with patch.object(Path, "is_file", return_value=True):
        assert (
            should_download_file(
                url, filepath, force_download=False, download_newer=False
            )
            is False
        )

    # Test case 6: a custom timeout is passed through to the Etag check
    with (
        patch.object(Path, "is_file", return_value=True),
        patch("openfoodfacts.utils.get_file_etag", return_value="etag123"),
        patch(
            "openfoodfacts.utils.fetch_etag", return_value="etag123"
        ) as mock_fetch_etag,
    ):
        assert (
            should_download_file(
                url,
                filepath,
                force_download=False,
                download_newer=True,
                timeout=30.0,
            )
            is False
        )
        mock_fetch_etag.assert_called_once_with(url, timeout=30.0)


@pytest.mark.parametrize("stored_etag", ["", "previous-etag", None])
@pytest.mark.parametrize("headers", [{}, {"ETag": ""}])
def test_should_download_file_without_usable_etag(
    tmp_path, requests_mock, stored_etag, headers
):
    url = "https://example.com/file"
    filepath = tmp_path / "dataset.jsonl.gz"
    filepath.touch()
    if stored_etag is not None:
        (tmp_path / "dataset_jsonl_gz.json").write_text(
            json.dumps({"etag": stored_etag}), encoding="utf-8"
        )
    requests_mock.head(url, headers=headers)

    assert should_download_file(
        url, filepath, force_download=False, download_newer=True
    )


def test_fetch_etag_sends_default_timeout(requests_mock):
    """fetch_etag() must bound the HEAD request with the shared timeout"""
    url = "https://example.com/dataset.jsonl.gz"
    requests_mock.head(url, headers={"ETag": '"abc123"'})
    seen = {}
    real_head = http_session.head

    def _recording_head(*args, **kwargs):
        seen.update(kwargs)
        return real_head(*args, **kwargs)

    with patch.object(http_session, "head", side_effect=_recording_head):
        assert fetch_etag(url) == "abc123"
    assert seen.get("timeout") == DEFAULT_HTTP_TIMEOUT


@pytest.mark.parametrize("status_code", [404, 503])
@pytest.mark.parametrize("headers", [{}, {"ETag": '"etag123"'}])
def test_fetch_etag_raises_on_http_error(requests_mock, status_code, headers):
    url = "https://example.com/dataset.jsonl.gz"
    requests_mock.head(url, status_code=status_code, headers=headers)

    with pytest.raises(requests.exceptions.HTTPError):
        fetch_etag(url)


@pytest.mark.parametrize("headers", [{}, {"ETag": '"etag123"'}])
def test_should_download_file_raises_on_http_error(requests_mock, tmp_path, headers):
    url = "https://example.com/dataset.jsonl.gz"
    filepath = tmp_path / "dataset.jsonl.gz"
    filepath.write_bytes(b"cached dataset")

    requests_mock.head(url, status_code=503, headers=headers)

    with patch("openfoodfacts.utils.get_file_etag", return_value="etag123"):
        with pytest.raises(requests.exceptions.HTTPError):
            should_download_file(
                url,
                filepath,
                force_download=False,
                download_newer=True,
            )


def test_get_asset_from_url_without_session_uses_shared_session(requests_mock):
    """Without an explicit session, get_asset_from_url() must go through
    the shared http_session (SDK User-Agent) with the shared timeout"""
    url = "https://example.com/asset.json"
    requests_mock.get(url, text="data")
    seen = {}
    real_get = http_session.get

    def _recording_get(*args, **kwargs):
        seen.update(kwargs)
        return real_get(*args, **kwargs)

    with patch.object(http_session, "get", side_effect=_recording_get):
        item = get_asset_from_url(url)
    assert item.error is None
    assert seen.get("timeout") == DEFAULT_HTTP_TIMEOUT
    assert (
        requests_mock.request_history[0].headers["User-Agent"] == "openfoodfacts-python"
    )


def test_get_image_from_url_forwards_timeout(requests_mock):
    """A custom timeout passed to get_image_from_url() must reach the
    underlying asset download."""
    image_url = "https://example.com/image.jpg"
    f = io.BytesIO()
    Image.new("RGB", (100, 100), "white").save(f, format="JPEG")
    f.seek(0)
    requests_mock.get(image_url, content=f.read())
    seen = {}
    real_get = http_session.get

    def _recording_get(*args, **kwargs):
        seen.update(kwargs)
        return real_get(*args, **kwargs)

    with patch.object(http_session, "get", side_effect=_recording_get):
        image = get_image_from_url(image_url, timeout=3.5)
    assert isinstance(image, Image.Image)
    assert seen.get("timeout") == 3.5


def test_fetch_etag_follows_redirects(requests_mock):
    url = "https://example.com/products"
    target = "https://example.com/products.jsonl.gz"
    requests_mock.head(url, status_code=302, headers={"Location": target})
    requests_mock.head(target, headers={"ETag": '"v2"'})

    assert fetch_etag(url) == "v2"


def test_jsonl_iter_fp_skips_whitespace_only_lines():
    fp = io.StringIO('{"code": "1"}\n  \n\t\n{"code": "2"}\n')
    assert list(jsonl_iter_fp(fp)) == [{"code": "1"}, {"code": "2"}]


def test_jsonl_iter_fp_skips_empty_lines():
    fp = io.StringIO('\n{"code": "1"}\n\n{"code": "2"}\n\n')
    assert list(jsonl_iter_fp(fp)) == [{"code": "1"}, {"code": "2"}]


def test_jsonl_iter_skips_whitespace_only_lines(tmp_path):
    path = tmp_path / "products.jsonl"
    path.write_text('{"code": "1"}\n   \n{"code": "2"}\n', encoding="utf-8")
    assert list(jsonl_iter(path)) == [{"code": "1"}, {"code": "2"}]
