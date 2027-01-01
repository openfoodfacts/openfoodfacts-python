import gzip
from functools import partial

import pytest

from openfoodfacts import dataset
from openfoodfacts.dataset import ProductDataset
from openfoodfacts.types import DatasetType, Flavor


@pytest.mark.parametrize("dataset_type", ["jsonl", DatasetType.jsonl])
@pytest.mark.parametrize("compressed", [False, True])
def test_downloaded_jsonl_dataset_accepts_string_and_enum(
    tmp_path, monkeypatch, dataset_type, compressed
):
    path = tmp_path / ("products.jsonl.gz" if compressed else "products.jsonl")
    open_fn = gzip.open if compressed else open
    with open_fn(path, "wt", encoding="utf-8") as stream:
        stream.write('{"code": "11"}\n{"code": "22"}\n')
    monkeypatch.setattr(dataset, "get_dataset", lambda *args, **kwargs: path)

    products = ProductDataset(dataset_type=dataset_type)

    assert list(products) == [{"code": "11"}, {"code": "22"}]


@pytest.mark.parametrize("prefix", ["products", "en.openfoodfacts.org.products"])
@pytest.mark.parametrize("compressed", [False, True])
@pytest.mark.parametrize(
    "extension, dataset_type, content",
    [
        ("csv", DatasetType.csv, "code\tproduct_name\n123\tExample\n"),
        ("csv", DatasetType.csv, "\ufeffcode\tproduct_name\n123\tExample\n"),
        ("csv", DatasetType.csv, '\ufeff"code"\tproduct_name\n123\tExample\n'),
        ("jsonl", DatasetType.jsonl, '{"code": "123", "product_name": "Example"}\n'),
    ],
)
def test_local_dataset_format(
    tmp_path, prefix, compressed, extension, dataset_type, content
):
    path = tmp_path / f"{prefix}.{extension}{'.gz' if compressed else ''}"
    open_fn = gzip.open if compressed else open
    with open_fn(path, "wt", encoding="utf-8") as stream:
        stream.write(content)

    dataset = ProductDataset(dataset_path=path)

    assert dataset.dataset_type is dataset_type
    assert list(dataset) == [{"code": "123", "product_name": "Example"}]


@pytest.mark.parametrize(
    "filename", ["products.txt", "products.csv.zip", "products.jsonl.bak"]
)
def test_local_dataset_rejects_unknown_extension(tmp_path, filename):
    with pytest.raises(ValueError, match="Unknown dataset type"):
        ProductDataset(dataset_path=tmp_path / filename)


@pytest.mark.parametrize(
    "flavor, expected_url",
    [
        (
            Flavor.off,
            "https://static.openfoodfacts.org/data/en.openfoodfacts.org.products.csv.gz",
        ),
        (
            Flavor.obf,
            "https://static.openbeautyfacts.org/data/en.openbeautyfacts.org.products.csv",
        ),
        (
            Flavor.opff,
            "https://static.openpetfoodfacts.org/data/en.openpetfoodfacts.org.products.csv",
        ),
        (
            Flavor.opf,
            "https://static.openproductsfacts.org/data/en.openproductsfacts.org.products.csv",
        ),
    ],
)
def test_dataset_example_selects_flavor_csv_url(
    tmp_path, monkeypatch, flavor, expected_url
):
    """Each usage-guide dataset example downloads its own project's CSV."""
    downloaded_urls = []
    monkeypatch.setattr(dataset, "should_download_file", lambda *args, **kwargs: True)
    monkeypatch.setattr(
        dataset,
        "download_file",
        lambda url, path, **kwargs: downloaded_urls.append(url),
    )

    ProductDataset(flavor=flavor, dataset_type="csv", cache_dir=tmp_path)

    assert downloaded_urls == [expected_url]


@pytest.mark.parametrize(
    "flavor, expected_url",
    [
        (
            "off",
            "https://static.openfoodfacts.org/data/en.openfoodfacts.org.products.csv.gz",
        ),
        (
            "obf",
            "https://static.openbeautyfacts.org/data/en.openbeautyfacts.org.products.csv",
        ),
    ],
)
def test_dataset_accepts_string_flavor(tmp_path, monkeypatch, flavor, expected_url):
    downloaded_urls = []
    monkeypatch.setattr(dataset, "should_download_file", lambda *args, **kwargs: True)
    monkeypatch.setattr(
        dataset,
        "download_file",
        lambda url, path, **kwargs: downloaded_urls.append(url),
    )

    ProductDataset(flavor=flavor, dataset_type="csv", cache_dir=tmp_path)

    assert downloaded_urls == [expected_url]


@pytest.mark.parametrize("flavor", [Flavor.off_pro, "off-pro"])
def test_dataset_rejects_flavor_without_dataset(tmp_path, flavor):
    with pytest.raises(ValueError, match="No dataset available for flavor: off_pro"):
        dataset.get_dataset(flavor=flavor, cache_dir=tmp_path)


@pytest.mark.parametrize(
    "kwargs",
    [{"flavor": "bogus"}, {"flavor": "off_pro"}, {"dataset_type": "bogus"}],
)
def test_dataset_rejects_unknown_flavor_and_dataset_type(tmp_path, kwargs):
    with pytest.raises(ValueError, match="bogus|off_pro"):
        dataset.get_dataset(cache_dir=tmp_path, **kwargs)


@pytest.mark.parametrize("compressed", [False, True])
@pytest.mark.parametrize("default_encoding", ["ascii", "cp1252"])
def test_csv_uses_utf8_independently_of_locale(
    tmp_path, monkeypatch, compressed, default_encoding
):
    path = tmp_path / ("products.csv.gz" if compressed else "products.csv")
    contents = 'code\tproduct_name\n12345678\t"Crème brûlée\n咖啡"\n'
    if compressed:
        with gzip.open(path, "wt", encoding="utf-8", newline="") as stream:
            stream.write(contents)
    else:
        path.write_text(contents, encoding="utf-8", newline="")

    original_get_open_fn = dataset.get_open_fn
    monkeypatch.setattr(
        dataset,
        "get_open_fn",
        lambda path: partial(original_get_open_fn(path), encoding=default_encoding),
    )

    products = ProductDataset(dataset_path=path)
    assert list(products) == [
        {"code": "12345678", "product_name": "Crème brûlée\n咖啡"}
    ]
    assert products.count() == 1
