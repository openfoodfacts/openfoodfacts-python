from typing import Optional, Tuple

import pytest
import requests
import requests_mock

from openfoodfacts.ocr import (
    DEFAULT_OCR_TIMEOUT,
    Block,
    BoundingPoly,
    OCRFullTextAnnotation,
    OCRParsingException,
    OCRResult,
    OCRResultGenerationException,
    TextAnnotationPage,
    get_base64_from_image,
    run_ocr_on_image_batch,
)
from openfoodfacts.utils import DEFAULT_HTTP_TIMEOUT, AssetLoadingException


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


@pytest.mark.parametrize("invalid_data", [None, "responses", 123, [], {}])
def test_ocr_result_from_json_invalid_body(invalid_data):
    with pytest.raises(OCRParsingException, match="Responses field"):
        OCRResult.from_json(invalid_data)


@pytest.mark.parametrize("invalid_response", [None, "invalid", 123, []])
def test_ocr_result_from_json_invalid_first_response(invalid_response):
    with pytest.raises(OCRParsingException, match="Dict expected"):
        OCRResult.from_json({"responses": [invalid_response]})


def test_ocr_result_from_json_valid_empty_dict():
    result = OCRResult.from_json({"responses": [{}]})
    assert isinstance(result, OCRResult)


def _make_word_data(text: str, x: int, detected_break: Optional[str] = None):
    symbols: list = [{"text": char} for char in text]
    if detected_break:
        symbols[-1]["property"] = {"detectedBreak": {"type": detected_break}}
    return {
        "boundingBox": {
            "vertices": [
                {"x": x, "y": 0},
                {"x": x + 10, "y": 0},
                {"x": x + 10, "y": 10},
                {"x": x, "y": 10},
            ]
        },
        "symbols": symbols,
    }


def _make_ocr_result(blocks: list) -> OCRResult:
    """Create an OCRResult from a list of blocks, each block being a list of
    paragraphs, and each paragraph a list of words."""
    return OCRResult(
        {
            "fullTextAnnotation": {
                "text": "",
                "pages": [
                    {
                        "width": 100,
                        "height": 100,
                        "blocks": [
                            {
                                "blockType": "TEXT",
                                "paragraphs": [{"words": words} for words in block],
                            }
                            for block in blocks
                        ],
                    }
                ],
            }
        }
    )


@pytest.mark.parametrize(
    "detected_break, expected_text",
    [
        # a space is inserted between paragraphs
        (None, "sugar a salt milk end"),
        # paragraphs already end with a line break, no space is inserted
        ("LINE_BREAK", "sugar a salt milk  end"),
    ],
)
def test_word_offsets_match_text(detected_break: Optional[str], expected_text: str):
    ocr_result = _make_ocr_result(
        [
            [
                [_make_word_data("sugar", 0, detected_break)],
                [
                    _make_word_data("a", 20, "SPACE"),
                    _make_word_data("salt", 40, detected_break),
                ],
                [_make_word_data("milk", 60, detected_break)],
            ],
            [[_make_word_data("end", 80)]],
        ]
    )
    text = ocr_result.get_full_text_contiguous()
    assert text == expected_text

    assert ocr_result.full_text_annotation is not None
    for block in ocr_result.full_text_annotation.pages[0].blocks:
        for word in block.get_words():
            expected_word = word.text.replace("\n", " ")
            assert text[word.start_idx : word.end_idx] == expected_word


@pytest.mark.parametrize(
    "match, expected_bounding_box",
    [
        # "%" must not be included
        ("10", (0, 20, 10, 30)),
        # last word of the text: used to raise a RuntimeError, as the end of the
        # text was reached before the end offset
        ("%", (0, 40, 10, 50)),
    ],
)
def test_get_match_bounding_box_after_paragraph_separator(
    match: str, expected_bounding_box: Tuple[int, int, int, int]
):
    ocr_result = _make_ocr_result(
        [
            [
                [_make_word_data("sugar", 0)],
                [_make_word_data("10", 20), _make_word_data("%", 40)],
            ]
        ]
    )
    text = ocr_result.get_full_text_contiguous()
    assert text == "sugar 10%"
    start_idx = text.index(match)
    assert (
        ocr_result.get_match_bounding_box(start_idx, start_idx + len(match))
        == expected_bounding_box
    )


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


OCR_URL = "https://images.openfoodfacts.org/images/products/089/000/000/1202/1.json"
VISION_URL = "https://vision.googleapis.com/v1/images:annotate"


@pytest.mark.parametrize(
    "kwargs, expected", [({}, DEFAULT_HTTP_TIMEOUT), ({"timeout": 3.5}, 3.5)]
)
def test_from_url_sends_timeout(kwargs, expected):
    with requests_mock.mock() as mock:
        mock.get(OCR_URL, json={"responses": [{}]})
        assert OCRResult.from_url(OCR_URL, **kwargs) is not None

    assert mock.last_request.timeout == expected


def test_from_url_timeout_is_reported_like_other_http_errors():
    with requests_mock.mock() as mock:
        mock.get(OCR_URL, exc=requests.exceptions.ReadTimeout)

        with pytest.raises(OCRResultGenerationException):
            OCRResult.from_url(OCR_URL)

        assert OCRResult.from_url(OCR_URL, error_raise=False) is None


@pytest.mark.parametrize(
    "kwargs, expected", [({}, DEFAULT_OCR_TIMEOUT), ({"timeout": 5.0}, 5.0)]
)
def test_run_ocr_on_image_batch_sends_timeout(tmp_path, kwargs, expected):
    image_path = tmp_path / "image.jpg"
    image_path.write_bytes(b"image")

    with requests_mock.mock() as mock:
        mock.post(VISION_URL, json={"responses": [{}]})
        run_ocr_on_image_batch([image_path], api_key="key", **kwargs)

    assert mock.last_request.timeout == expected
