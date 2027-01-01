from typing import Optional, Tuple

import pytest

from openfoodfacts.ocr import (
    Block,
    BoundingPoly,
    OCRFullTextAnnotation,
    OCRParsingException,
    OCRResult,
    TextAnnotationPage,
)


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


def _make_word(text: str, x0: int = 0, y0: int = 0, x1: int = 10, y1: int = 10):
    return {
        "boundingBox": {
            "vertices": [
                {"x": x0, "y": y0},
                {"x": x1, "y": y0},
                {"x": x1, "y": y1},
                {"x": x0, "y": y1},
            ]
        },
        "symbols": [{"text": ch} for ch in text],
    }


def test_get_words_from_indices_empty_pages():
    annotation = OCRFullTextAnnotation({"text": "", "pages": []})

    assert annotation.get_words_from_indices(0, 1, raises=False) == []
    with pytest.raises(RuntimeError, match="partial match detected"):
        annotation.get_words_from_indices(0, 1, raises=True)


def test_get_words_from_indices_empty_blocks():
    page = TextAnnotationPage({"width": 100, "height": 100, "blocks": []})
    assert page.get_words_from_indices(0, 1) == ([], True)


def test_get_words_from_indices_empty_paragraphs():
    block = Block({"blockType": "TEXT", "paragraphs": []})
    assert block.get_words_from_indices(0, 1) == ([], True)


def test_get_words_from_indices_non_empty():
    annotation = OCRFullTextAnnotation(
        {
            "text": "hello world",
            "pages": [
                {
                    "width": 100,
                    "height": 100,
                    "blocks": [
                        {
                            "blockType": "TEXT",
                            "paragraphs": [
                                {
                                    "words": [
                                        _make_word("hello", 0, 0, 10, 10),
                                        _make_word("world", 12, 0, 22, 10),
                                    ]
                                }
                            ],
                        }
                    ],
                }
            ],
        }
    )

    words = annotation.get_words_from_indices(0, 5)
    assert [w.text for w in words] == ["hello"]

    all_words = annotation.get_words_from_indices(0, 10)
    assert [w.text for w in all_words] == ["hello", "world"]

    assert annotation.get_words_from_indices(0, 20, raises=False) == all_words
    with pytest.raises(RuntimeError, match="partial match detected"):
        annotation.get_words_from_indices(0, 20, raises=True)


@pytest.mark.parametrize("invalid_response", [None, "invalid", 123, []])
def test_ocr_result_from_json_invalid_first_response(invalid_response):
    with pytest.raises(OCRParsingException, match="Dict expected"):
        OCRResult.from_json({"responses": [invalid_response]})


def test_ocr_result_from_json_valid_empty_dict():
    result = OCRResult.from_json({"responses": [{}]})
    assert isinstance(result, OCRResult)
