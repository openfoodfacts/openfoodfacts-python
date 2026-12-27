from typing import Optional, Tuple

import pytest
import requests_mock

from openfoodfacts.ocr import (
    BoundingPoly,
    OCRResult,
    get_base64_from_image,
    run_ocr_on_image_batch,
)
from openfoodfacts.utils import AssetLoadingException


@pytest.mark.parametrize(
    "ocr_url, bounding_box, expected_text",
    [
        (
            # It corresponds to this OCR crop:
            # https://robotoff.openfoodfacts.org/api/v1/images/crop?image_url=https://images.openfoodfacts.org/images/products/089/000/000/1202/1.jpg&y_min=0.08416666666666667&x_min=0.30077691453940064&y_max=0.09583333333333334&x_max=0.37735849056603776
            "https://raw.githubusercontent.com/openfoodfacts/test-data/main/openfoodfacts-python/tests/unit/0890000001202_1.json",
            [101, 271, 115, 340],
            "Materne",
        ),
        (
            # same, but the bounding box is distinct from the logo area
            "https://raw.githubusercontent.com/openfoodfacts/test-data/main/openfoodfacts-python/tests/unit/0890000001202_1.json",
            [120, 271, 134, 340],
            None,
        ),
        (
            # same, but the bounding box is distinct from the logo area
            "https://raw.githubusercontent.com/openfoodfacts/test-data/main/openfoodfacts-python/tests/unit/0890000001202_1.json",
            [120, 271, 134, 340],
            None,
        ),
        (
            # [0.2808293402194977,0.37121888995170593,0.35544055700302124,
            # 0.49409016966819763]
            # /540/091/030/1160/1.jpg
            "https://raw.githubusercontent.com/openfoodfacts/test-data/main/openfoodfacts-python/tests/unit/5400910301160_1.json",
            [337, 327, 427, 436],
            "NUTRIDIA",
        ),
    ],
)
def test_get_words_in_area(
    ocr_url: str, bounding_box: Tuple[int, int, int, int], expected_text: Optional[str]
):
    ocr_result = OCRResult.from_url(ocr_url)
    assert ocr_result is not None
    words = ocr_result.get_words_in_area(bounding_box)

    if expected_text is None:
        assert words == []
    else:
        assert words is not None
        assert len(words) == 1
        assert words[0].text.strip() == expected_text


def test_get_direction_vector_alpha_distance():
    # left_point = (0.0, 5.0), right_point = (3.0, 9.0) -> dx = 3.0, dy = 4.0
    poly = BoundingPoly(
        {
            "vertices": [
                {"x": 0, "y": 0},
                {"x": 3, "y": 4},
                {"x": 3, "y": 14},
                {"x": 0, "y": 10},
            ]
        }
    )
    alpha, distance = poly.get_direction_vector_alpha_distance()
    assert alpha == pytest.approx(4 / 3)
    assert distance == pytest.approx(5.0)


IMAGE_URL = "https://images.openfoodfacts.org/images/products/089/000/000/1202/1.jpg"
VISION_URL = "https://vision.googleapis.com/v1/images:annotate"


def test_get_base64_from_image_url():
    with requests_mock.mock() as mock:
        mock.get(IMAGE_URL, content=b"image")
        assert get_base64_from_image(IMAGE_URL) == "aW1hZ2U="


@pytest.mark.parametrize("status_code", [404, 500])
def test_get_base64_from_image_url_http_error(status_code):
    with requests_mock.mock() as mock:
        mock.get(IMAGE_URL, status_code=status_code, text="<html>error</html>")

        with pytest.raises(AssetLoadingException, match=str(status_code)):
            get_base64_from_image(IMAGE_URL)


def test_run_ocr_on_image_batch_does_not_send_error_pages():
    with requests_mock.mock() as mock:
        mock.get(IMAGE_URL, status_code=404, text="<html>error</html>")
        vision = mock.post(VISION_URL, json={"responses": [{}]})

        with pytest.raises(AssetLoadingException):
            run_ocr_on_image_batch([IMAGE_URL], api_key="key")

    assert not vision.called
