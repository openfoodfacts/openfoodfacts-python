import logging
import re

import pytest
import requests
import requests_mock

from openfoodfacts.taxonomy import (
    Taxonomy,
    TaxonomyNode,
    create_brand_taxonomy_mapping,
    create_taxonomy_mapping,
    get_taxonomy,
    map_to_canonical_id,
)
from openfoodfacts.types import Flavor

label_taxonomy = get_taxonomy("label")
category_taxonomy = get_taxonomy("category")


def test_map_to_canonical_id():
    taxonomy_mapping = {
        "en:apple": "en:apples",
        "en:apples": "en:apples",
        "fr:pomme": "en:apples",
        "fr:noix-d-isere": "en:nuts-from-isere",
        "xx:provence-alpes-cote-d-azur": "en:provence-alpes-cote-d-azur",
        "xx:sashimi": "xx:sashimi",
    }
    values = [
        "en: Apple",
        "en: apples",
        "fr: Pomme",
        "fr: Bananes d'Isère",
        "fr: Noix d'Isère",
        "fr: Provence-Alpes-Côte d'Azur",
        "pt: Provence-Alpes-Côte d'Azur",
        "it: sashimi",
    ]
    expected = {
        "en: Apple": "en:apples",
        "en: apples": "en:apples",
        "fr: Pomme": "en:apples",
        "fr: Bananes d'Isère": "fr:bananes-d-isere",
        "fr: Noix d'Isère": "en:nuts-from-isere",
        "fr: Provence-Alpes-Côte d'Azur": "en:provence-alpes-cote-d-azur",
        "pt: Provence-Alpes-Côte d'Azur": "en:provence-alpes-cote-d-azur",
        "it: sashimi": "xx:sashimi",
    }
    assert map_to_canonical_id(taxonomy_mapping, values) == expected


def test_map_to_canonical_id_invalid_value():
    taxonomy_mapping = {
        "en:apple": "en:apples",
        "en:apples": "en:apples",
        "fr:pomme": "en:apples",
        "fr:noix-d-isere": "en:nuts-from-isere",
    }
    values = ["en: Apple", "apple"]

    with pytest.raises(
        ValueError,
        match=re.escape(
            "Invalid value: 'apple', expected value to be in 'lang:tag' format"
        ),
    ):
        map_to_canonical_id(taxonomy_mapping, values)


class TestCreateTaxonomyMapping:
    def test_name_with_colon(self):
        taxonomy = Taxonomy()
        taxonomy.add(
            "en:eu-organic",
            TaxonomyNode(
                identifier="en:eu-organic",
                names={"en": "EU Organic", "fi": "EU:n luomu"},
                synonyms={"fi": ["EU:n luomumerkki"]},
            ),
        )
        mapping = create_taxonomy_mapping(taxonomy)
        assert mapping == {
            "en:eu-organic": "en:eu-organic",
            "fi:eu-n-luomu": "en:eu-organic",
            "fi:eu-n-luomumerkki": "en:eu-organic",
        }
        assert map_to_canonical_id(mapping, ["fi:EU:n luomu"]) == {
            "fi:EU:n luomu": "en:eu-organic"
        }

    def test_three_letter_language_code(self):
        taxonomy = Taxonomy()
        taxonomy.add(
            "en:milk",
            TaxonomyNode(
                identifier="en:milk",
                names={"ast": "Lleche"},
                synonyms={"ast": ["Lleche entero"]},
            ),
        )
        assert create_taxonomy_mapping(taxonomy) == {
            "ast:lleche": "en:milk",
            "ast:lleche-entero": "en:milk",
        }

    def test_basic(self):
        taxonomy = Taxonomy()
        node1 = TaxonomyNode(
            identifier="en:apples",
            names={"en": "Apple", "fr": "Pomme"},
            synonyms={"en": ["Apples"], "fr": ["Pommes"]},
        )
        node2 = TaxonomyNode(
            identifier="en:nuts-from-isere",
            names={"fr": "Noix d'Isère"},
            synonyms={"fr": ["Noix d'Isère"]},
        )
        node3 = TaxonomyNode(
            identifier="xx:sashimi",
            names={"xx": "Sashimi"},
            synonyms={"xx": ["Sashimi"]},
        )
        taxonomy.add(node1.id, node1)
        taxonomy.add(node2.id, node2)
        taxonomy.add(node3.id, node3)

        expected_mapping = {
            "en:apple": "en:apples",
            "fr:pomme": "en:apples",
            "en:apples": "en:apples",
            "fr:pommes": "en:apples",
            "fr:noix-d-isere": "en:nuts-from-isere",
            "xx:sashimi": "xx:sashimi",
        }

        assert create_taxonomy_mapping(taxonomy) == expected_mapping

    def test_empty(self):
        taxonomy = Taxonomy()
        expected_mapping = {}
        assert create_taxonomy_mapping(taxonomy) == expected_mapping

    def test_no_synonyms(self):
        taxonomy = Taxonomy()
        node = TaxonomyNode(
            identifier="en:bananas",
            names={"en": "Banana", "fr": "Banane"},
            synonyms={},
        )
        taxonomy.add(node.id, node)

        expected_mapping = {
            "en:banana": "en:bananas",
            "fr:banane": "en:bananas",
        }

        assert create_taxonomy_mapping(taxonomy) == expected_mapping

    def test_multiple_languages_with_different_synonyms(self):
        taxonomy = Taxonomy()
        node = TaxonomyNode(
            identifier="en:grapes",
            names={"en": "Grape", "fr": "Raisin", "es": "Uva"},
            synonyms={
                "en": ["Grapes"],
                "fr": ["Raisins", "Raisins d'automne"],
                "es": ["Uvas"],
            },
        )
        taxonomy.add(node.id, node)

        expected_mapping = {
            "en:grape": "en:grapes",
            "fr:raisin": "en:grapes",
            "fr:raisins-d-automne": "en:grapes",
            "es:uva": "en:grapes",
            "en:grapes": "en:grapes",
            "fr:raisins": "en:grapes",
            "es:uvas": "en:grapes",
        }

        assert create_taxonomy_mapping(taxonomy) == expected_mapping

    def test_create_brand_taxonomy_mapping_unprefixed_ids(self):
        # An unprefixed id previously crashed with UnboundLocalError,
        # because the name fallback reads `prefix`, which was only set
        # for prefixed ids. The fallback chain is unchanged (xx -> en
        # -> prefix language -> id); with no prefix it ends at the id.
        # The fr-prefixed node first also guards against leaking its
        # prefix into the following unprefixed node.
        taxonomy = Taxonomy.from_dict(
            {
                "fr:auchan": {"name": {"fr": "Auchan"}},
                "nestle": {"name": {"en": "Nestlé"}},
                "intl": {"name": {"xx": "International", "en": "English"}},
                "mamouth": {"name": {"fr": "Mamouth"}},
                "noname": {"name": {}},
            }
        )
        assert create_brand_taxonomy_mapping(taxonomy) == {
            "auchan": "Auchan",
            "nestle": "Nestlé",
            "intl": "International",
            "mamouth": "mamouth",
            "noname": "noname",
        }

    def test_create_brand_taxonomy_mapping_unprefixed_first(self):
        # Regression test for the original crash: when the first node is
        # unprefixed, `prefix` had never been assigned before the name
        # fallback read it, raising UnboundLocalError.
        taxonomy = Taxonomy.from_dict(
            {
                "nestle": {"name": {"en": "Nestlé"}},
                "fr:auchan": {"name": {"fr": "Auchan"}},
            }
        )
        assert create_brand_taxonomy_mapping(taxonomy) == {
            "nestle": "Nestlé",
            "auchan": "Auchan",
        }

    def test_create_brand_taxonomy_mapping_empty_language_key(self):
        # Regression test: a `names` dict with an empty-string key but no
        # xx or en entry must fall back to the id itself, not to the
        # empty-language name. A prefixed id still falls back to its
        # prefix-language name.
        taxonomy = Taxonomy.from_dict(
            {
                "nestle": {"name": {"": "Untitled", "fr": "Nestlé FR"}},
                "fr:mamouth": {"name": {"": "Untitled", "fr": "Mamouth"}},
            }
        )
        assert create_brand_taxonomy_mapping(taxonomy) == {
            "nestle": "nestle",
            "mamouth": "Mamouth",
        }

    def test_create_brand_taxonomy_mapping(self):
        taxonomy = Taxonomy.from_dict(
            {
                "en:5th-season": {"name": {"en": "5th Season"}},
                "en:arev": {"name": {"en": "Arèv"}},
                "en:arrighi": {"name": {"en": "Arrighi"}},
                "en:voiles-au-vent": {"name": {"en": "Voiles au Vent"}},
                "xx:turini": {"name": {"xx": "Turini"}},
                "fr:auchan": {"name": {"xx": "Auchan"}},
                "fr:mamouth": {"name": {"fr": "Mamouth"}},
                "fr:carefour": {"name": {}},
            }
        )
        assert create_brand_taxonomy_mapping(taxonomy) == {
            "5th-season": "5th Season",
            "arev": "Arèv",
            "arrighi": "Arrighi",
            "voiles-au-vent": "Voiles au Vent",
            "turini": "Turini",
            "auchan": "Auchan",
            "mamouth": "Mamouth",
            "carefour": "carefour",
        }


class TestTaxonomyFromDict:
    def test_dangling_parent_is_skipped(self):
        taxonomy = Taxonomy.from_dict(
            {
                "en:child": {
                    "name": {"en": "Child"},
                    "parents": ["en:missing"],
                },
            }
        )
        assert taxonomy["en:child"].parents == []

    def test_defined_parent_kept_alongside_dangling_parent(self, caplog):
        with caplog.at_level(logging.WARNING):
            taxonomy = Taxonomy.from_dict(
                {
                    "en:parent": {"name": {"en": "Parent"}},
                    "en:child": {
                        "name": {"en": "Child"},
                        "parents": ["en:parent", "en:missing"],
                    },
                }
            )
        assert [p.id for p in taxonomy["en:child"].parents] == ["en:parent"]
        assert taxonomy["en:parent"].children == [taxonomy["en:child"]]
        assert any(record.levelno == logging.WARNING for record in caplog.records)
        assert "en:missing" in caplog.text
        assert "en:child" in caplog.text

    def test_dangling_parent_before_defined_parent_is_skipped(self):
        taxonomy = Taxonomy.from_dict(
            {
                "en:parent": {"name": {"en": "Parent"}},
                "en:child": {
                    "name": {"en": "Child"},
                    "parents": ["en:missing", "en:parent"],
                },
            }
        )
        assert [p.id for p in taxonomy["en:child"].parents] == ["en:parent"]
        assert taxonomy["en:parent"].children == [taxonomy["en:child"]]


class TestTaxonomy:
    @pytest.mark.parametrize(
        "taxonomy,item,candidates,output",
        [
            (label_taxonomy, "en:fr-bio-01", {"en:organic"}, True),
            (label_taxonomy, "en:organic", {"en:fr-bio-01"}, False),
            (label_taxonomy, "en:fr-bio-01", [], False),
            (label_taxonomy, "en:no-gluten", {"en:organic"}, False),
            (
                label_taxonomy,
                "en:no-gluten",
                {"en:organic", "en:no-additives", "en:vegan"},
                False,
            ),
            (
                label_taxonomy,
                "en:fr-bio-16",
                {"en:organic", "en:no-gluten", "en:no-additives", "en:vegan"},
                True,
            ),
        ],
    )
    def test_is_child_of_any(
        self, taxonomy: Taxonomy, item: str, candidates: list[str], output: bool
    ):
        assert taxonomy.is_child_of_any(item, candidates) is output

    def test_is_child_of_any_unknown_item(self):
        with pytest.raises(ValueError) as exc_info:
            label_taxonomy.is_child_of_any("unknown-id", set())
        assert exc_info.value.args == ("unknown id in taxonomy: unknown-id",)

    @pytest.mark.parametrize(
        "taxonomy,item,candidates,output",
        [
            (label_taxonomy, "en:organic", {"en:fr-bio-01"}, True),
            (label_taxonomy, "en:fr-bio-01", {"en:organic"}, False),
            (label_taxonomy, "en:fr-bio-01", [], False),
            (label_taxonomy, "en:organic", {"en:no-gluten"}, False),
            (
                label_taxonomy,
                "en:organic",
                {"en:no-gluten", "en:no-additives", "en:vegan"},
                False,
            ),
            (
                label_taxonomy,
                "en:organic",
                {"en:no-gluten", "en:no-additives", "en:fr-bio-16"},
                True,
            ),
        ],
    )
    def test_is_parent_of_any(
        self, taxonomy: Taxonomy, item: str, candidates: list[str], output: bool
    ):
        assert taxonomy.is_parent_of_any(item, candidates) is output

    def test_is_parent_of_any_unknown_item(self):
        with pytest.raises(ValueError) as exc_info:
            label_taxonomy.is_parent_of_any("unknown-id", set())
        assert exc_info.value.args == ("unknown id in taxonomy: unknown-id",)

    @pytest.mark.parametrize(
        "taxonomy,item,output",
        [
            (category_taxonomy, "en:brown-camargue-rices", set()),
            (
                category_taxonomy,
                "en:cooked-brown-rices",
                {"en:unsalted-cooked-brown-rices"},
            ),
            (
                category_taxonomy,
                "en:brown-rices",
                {
                    "en:brown-jasmine-rices",
                    "en:brown-basmati-rices",
                    "en:brown-camargue-rices",
                    "en:cooked-brown-rices",
                    "en:unsalted-cooked-brown-rices",
                },
            ),
        ],
    )
    def test_get_children_hierarchy(
        self, taxonomy: Taxonomy, item: str, output: set[str]
    ):
        node = taxonomy[item]
        children_list = node.get_children_hierarchy()
        assert set((x.id for x in children_list)) == output

    @pytest.mark.parametrize(
        "taxonomy,item,output",
        [
            (category_taxonomy, "en:plant-based-foods-and-beverages", set()),
            (
                category_taxonomy,
                "en:plant-based-foods",
                {"en:plant-based-foods-and-beverages"},
            ),
            (
                category_taxonomy,
                "en:brown-rices",
                {
                    "en:rices",
                    "en:cereal-grains",
                    "en:cereals-and-their-products",
                    "en:cereals-and-potatoes",
                    "en:plant-based-foods",
                    "en:plant-based-foods-and-beverages",
                    "en:seeds",
                },
            ),
        ],
    )
    def test_get_parents_hierarchy(
        self, taxonomy: Taxonomy, item: str, output: set[str]
    ):
        node = taxonomy[item]
        parents_list = node.get_parents_hierarchy()
        assert set((x.id for x in parents_list)) == output

    @pytest.mark.parametrize(
        "taxonomy,items,output",
        [
            (category_taxonomy, [], []),
            (category_taxonomy, ["en:brown-rices"], ["en:brown-rices"]),
            (category_taxonomy, ["en:brown-rices", "en:rices"], ["en:brown-rices"]),
            (
                category_taxonomy,
                ["en:brown-rices", "en:rices", "en:cereal-grains"],
                ["en:brown-rices"],
            ),
            (
                category_taxonomy,
                ["en:brown-rices", "en:teas", "en:cereal-grains"],
                ["en:brown-rices", "en:teas"],
            ),
        ],
    )
    def test_find_deepest_nodes(
        self, taxonomy: Taxonomy, items: list[str], output: list[str]
    ):
        item_nodes = [taxonomy[item] for item in items]
        output_nodes = [taxonomy[o] for o in output]
        assert taxonomy.find_deepest_nodes(item_nodes) == output_nodes


def make_node(identifier):
    return TaxonomyNode(identifier, names={}, synonyms={})


def connect(parent, child):
    parent.children.append(child)
    child.parents.append(parent)


@pytest.mark.parametrize("direction", ["children", "parents"])
def test_deep_hierarchy(direction):
    nodes = [make_node(str(i)) for i in range(1500)]
    for parent, child in zip(nodes, nodes[1:], strict=False):
        connect(parent, child)

    if direction == "children":
        assert nodes[0].get_children_hierarchy() == nodes[1:]
    else:
        assert nodes[-1].get_parents_hierarchy() == nodes[-2::-1]


def test_deep_ancestry():
    nodes = [make_node(str(i)) for i in range(1500)]
    for parent, child in zip(nodes, nodes[1:], strict=False):
        connect(parent, child)

    assert nodes[-1].is_child_of(nodes[0])
    assert nodes[0].is_parent_of(nodes[-1])
    assert not nodes[-1].is_child_of(make_node("unrelated"))


def test_shared_ancestor_preserves_depth_first_order():
    root, left, right, leaf = [
        make_node(name) for name in ("root", "left", "right", "leaf")
    ]
    connect(root, left)
    connect(root, right)
    connect(left, leaf)
    connect(right, leaf)

    assert root.get_children_hierarchy() == [left, leaf, right]
    assert leaf.get_parents_hierarchy() == [left, root, right]
    assert leaf.is_child_of(root)
    assert not root.is_child_of(leaf)


def test_cycle_does_not_revisit_nodes():
    first, second, third = [make_node(str(i)) for i in range(3)]
    connect(first, second)
    connect(second, third)
    connect(third, first)

    assert first.get_children_hierarchy() == [second, third]
    assert first.get_parents_hierarchy() == [third, second]
    assert first.is_child_of(third)
    assert not first.is_child_of(make_node("unrelated"))


class TestTaxonomyFromUrl:
    """from_url must fail loudly on HTTP errors instead of letting r.json()
    raise a confusing JSONDecodeError on the error-page body."""

    @pytest.mark.parametrize("status", [404, 500])
    def test_from_url_raises_http_error(self, status):
        url = "https://example.com/taxonomy.json"
        with requests_mock.mock() as mock:
            mock.get(url, text="<html>Error</html>", status_code=status)
            with pytest.raises(requests.exceptions.HTTPError):
                Taxonomy.from_url(url)

    def test_from_url_loads_valid_taxonomy(self):
        url = "https://example.com/taxonomy.json"
        with requests_mock.mock() as mock:
            mock.get(
                url,
                json={
                    "en:apples": {
                        "name": {"en": "Apples"},
                        "parents": [],
                        "children": [],
                    }
                },
            )
            taxonomy = Taxonomy.from_url(url)
            assert len(taxonomy.nodes) == 1


class TestTaxonomyToDict:
    """to_dict() must not silently drop data that from_dict() loaded:
    exporting a taxonomy and re-importing it should be lossless."""

    DATA = {
        "en:fruit": {"name": {"en": "Fruit"}, "parents": []},
        "en:apple": {
            "name": {"en": "Apple", "fr": "Pomme"},
            "synonyms": {"en": ["Apples"], "fr": ["Pommes"]},
            "parents": ["en:fruit"],
            "wikidata": {"en": "Q89"},
        },
    }

    def test_to_dict_preserves_synonyms_and_properties(self):
        taxonomy = Taxonomy.from_dict(self.DATA)
        exported = taxonomy.to_dict()
        assert exported["en:apple"]["synonyms"] == {
            "en": ["Apples"],
            "fr": ["Pommes"],
        }
        assert exported["en:apple"]["wikidata"] == {"en": "Q89"}
        assert exported["en:apple"]["parents"] == ["en:fruit"]

    def test_round_trip_is_lossless(self):
        taxonomy = Taxonomy.from_dict(self.DATA)
        reimported = Taxonomy.from_dict(taxonomy.to_dict())
        node = reimported["en:apple"]
        assert node.synonyms == {"en": ["Apples"], "fr": ["Pommes"]}
        assert node.properties == {"wikidata": {"en": "Q89"}}
        assert [parent.id for parent in node.parents] == ["en:fruit"]
        # Synonym tags must still resolve after the round trip
        assert create_taxonomy_mapping(reimported) == create_taxonomy_mapping(taxonomy)

    def test_node_without_synonyms_or_properties_unchanged(self):
        taxonomy = Taxonomy.from_dict(self.DATA)
        assert taxonomy.to_dict()["en:fruit"] == {
            "name": {"en": "Fruit"},
            "parents": [],
        }


@pytest.mark.parametrize("flavor", ["obf", Flavor.obf])
def test_flavor_can_be_string_or_enum(flavor, tmp_path, requests_mock):
    url = "https://static.openbeautyfacts.org/data/taxonomies/categories.full.json"
    requests_mock.get(url, json={})

    assert isinstance(get_taxonomy("category", flavor, cache_dir=tmp_path), Taxonomy)
    assert (tmp_path / "obf-category.json").exists()
    assert isinstance(Taxonomy.from_type("category", flavor), Taxonomy)
