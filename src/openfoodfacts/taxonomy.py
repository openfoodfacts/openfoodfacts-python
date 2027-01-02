from pathlib import Path
from typing import Any, Dict, Iterable, Iterator, List, Literal, Optional, Set, Union

import requests

from openfoodfacts.utils.text import get_tag, replace_lang_prefix

from .types import Environment, Flavor, JSONType, TaxonomyType
from .utils import (
    URLBuilder,
    download_file,
    get_logger,
    http_session,
    load_json,
    should_download_file,
)

logger = get_logger(__name__)


DEFAULT_CACHE_DIR = Path("~/.cache/openfoodfacts/taxonomy").expanduser()


#: Taxonomies common to every flavor, i.e. the intersection of the
#: ``@taxonomized_fields`` lists defined in ProductOpener for off, obf, opff
#: and opf. Each flavor below is built from this base set plus its own
#: flavor-specific taxonomies.
_shared_taxonomies = (
    TaxonomyType.unit,
    TaxonomyType.language,
    TaxonomyType.state,
    TaxonomyType.country,
    TaxonomyType.origin,
    TaxonomyType.packaging_shape,
    TaxonomyType.packaging_material,
    TaxonomyType.packaging_recycling,
    TaxonomyType.packaging,
    TaxonomyType.label,
    TaxonomyType.category,
    TaxonomyType.nutrient,
    TaxonomyType.misc,
    TaxonomyType.periods_after_opening,
    TaxonomyType.data_quality,
    TaxonomyType.improvement,
    TaxonomyType.brand,
    TaxonomyType.origins_adjective,
    TaxonomyType.storage_condition,
)


TAXONOMY_MAPPING = {
    Flavor.off: (
        *_shared_taxonomies,
        TaxonomyType.size,
        TaxonomyType.allergen,
        TaxonomyType.additives_class,
        TaxonomyType.ingredient,
        TaxonomyType.food_group,
        TaxonomyType.ingredients_processing,
        TaxonomyType.additive,
        TaxonomyType.vitamin,
        TaxonomyType.mineral,
        TaxonomyType.amino_acid,
        TaxonomyType.nucleotide,
        TaxonomyType.other_nutritional_substance,
        TaxonomyType.ingredients_analysis,
        TaxonomyType.nutrient_level,
        TaxonomyType.nova_group,
    ),
    Flavor.obf: (
        *_shared_taxonomies,
        TaxonomyType.allergen,
        TaxonomyType.additives_class,
        TaxonomyType.ingredient,
        TaxonomyType.ingredients_processing,
        TaxonomyType.additive,
        TaxonomyType.vitamin,
        TaxonomyType.mineral,
        TaxonomyType.ingredients_analysis,
        TaxonomyType.inci_function,
    ),
    Flavor.opff: (
        *_shared_taxonomies,
        TaxonomyType.allergen,
        TaxonomyType.additives_class,
        TaxonomyType.ingredient,
        TaxonomyType.food_group,
        TaxonomyType.ingredients_processing,
        TaxonomyType.additive,
        TaxonomyType.vitamin,
        TaxonomyType.mineral,
        TaxonomyType.amino_acid,
        TaxonomyType.nucleotide,
        TaxonomyType.other_nutritional_substance,
        TaxonomyType.ingredients_analysis,
        TaxonomyType.nutrient_level,
        TaxonomyType.nova_group,
    ),
    Flavor.opf: _shared_taxonomies,
}


def _generate_file_path(taxonomy_type: TaxonomyType, flavor: Flavor):
    return f"{URLBuilder.static(flavor, Environment.org)}/{taxonomy_type.dataset_path}"


class TaxonomyNode:
    """A taxonomy element.

    Each node has 0+ parents and 0+ children. Each node has the following
    attributes:

    - `id`: the node identifier, it starts with a language prefix (ex: `en:`)
    - `names`: a dict mapping language 2-letter code to the node name for this
      language
    - `parents`: the list of the node parents
    - `children`: the list of the node children
    - `properties`: additional properties of the node (taxonomy-dependent)
    - `synonyms`: a dict mapping language 2-letter code to a list of synonyms
      for this language
    """

    __slots__ = ("id", "names", "parents", "children", "synonyms", "properties")

    def __init__(
        self,
        identifier: str,
        names: Dict[str, str],
        synonyms: Optional[Dict[str, List[str]]],
        properties: Optional[Dict[str, Any]] = None,
    ):
        self.id: str = identifier
        self.names: Dict[str, str] = names
        self.parents: List["TaxonomyNode"] = []
        self.children: List["TaxonomyNode"] = []
        self.properties = properties or {}

        if synonyms:
            self.synonyms = synonyms
        else:
            self.synonyms = {}

    def is_child_of(self, item: "TaxonomyNode") -> bool:
        """Return True if `self` is a child of `item` in the taxonomy."""
        return any(parent is item for parent in self._iter_hierarchy("parents"))

    def is_parent_of(self, candidate: "TaxonomyNode") -> bool:
        """Return True if `self` is parent of `candidate`, False otherwise.

        :param candidate: a TaxonomyNode of the same Taxonomy
        """
        return candidate.is_child_of(self)

    def is_child_of_any(self, candidates: Iterable["TaxonomyNode"]) -> bool:
        """Return True if `self` is a child of any of `candidates`, False
        otherwise.

        :param candidates: an iterable of TaxonomyNodes of the same Taxonomy
        """
        for candidate in candidates:
            if candidate.is_parent_of(self):
                return True

        return False

    def is_parent_of_any(self, candidates: Iterable["TaxonomyNode"]) -> bool:
        """Return True if `self` is a parent of any of `candidates`, False
        otherwise.

        :param candidates: an iterable of TaxonomyNodes of the same Taxonomy
        """
        for candidate in candidates:
            if candidate.is_child_of(self):
                return True

        return False

    def get_children_hierarchy(self) -> List["TaxonomyNode"]:
        """Return the list of all child nodes (direct and indirect)."""
        return list(self._iter_hierarchy("children"))

    def get_parents_hierarchy(self) -> List["TaxonomyNode"]:
        """Return the list of all parent nodes (direct and indirect)."""
        return list(self._iter_hierarchy("parents"))

    def _iter_hierarchy(
        self, relation: Literal["parents", "children"]
    ) -> Iterator["TaxonomyNode"]:
        seen = {self.id}
        pending = list(reversed(getattr(self, relation)))
        while pending:
            node = pending.pop()
            if node.id in seen:
                continue
            seen.add(node.id)
            yield node
            pending.extend(reversed(getattr(node, relation)))

    def get_localized_name(self, lang: str) -> str:
        """Return the localized name of the node.

        We first check if there is an entry in `names` under the provided
        `lang`. Otherwise, we check the existence of an international name
        (`xx`). We eventually return the node ID if none of the previous
        checks were successful.

        :param lang: the language code
        """
        if lang in self.names:
            return self.names[lang]

        if "xx" in self.names:
            # Return international name if it exists
            return self.names["xx"]

        return self.id

    def get_synonyms(self, lang: str) -> List[str]:
        return self.synonyms.get(lang, [])

    def add_parents(self, parents: Iterable["TaxonomyNode"]):
        for parent in parents:
            if parent not in self.parents:
                self.parents.append(parent)
                parent.children.append(self)

    def to_dict(self) -> JSONType:
        data: JSONType = {"name": self.names}
        if self.synonyms:
            data["synonyms"] = self.synonyms
        data["parents"] = [p.id for p in self.parents]
        # Extra taxonomy-specific fields loaded by Taxonomy.from_dict
        # (e.g. wikidata) live in properties; export them back so that
        # a from_dict/to_dict round trip does not lose data.
        data.update(self.properties)
        return data

    def __repr__(self):
        return "<TaxonomyNode %s>" % self.id


class Taxonomy:
    """A class representing a taxonomy.

    For more information about taxonomy, see
    https://wiki.openfoodfacts.org/Global_taxonomies.

    A Taxonomy instance has only a single `nodes` attribute, that maps the
    node identifier to a `TaxonomyNode`.
    """

    def __init__(self) -> None:
        self.nodes: Dict[str, TaxonomyNode] = {}

    def add(self, key: str, node: TaxonomyNode) -> None:
        """Add a node to the taxonomy under the id `key`.

        :param key: The node id
        :param node: the TaxonomyNode
        """
        self.nodes[key] = node

    def __contains__(self, item: str):
        """Return True if `item` (a taxonomy id) is in the taxonomy, False
        otherwise."""
        return item in self.nodes

    def __getitem__(self, item: str):
        return self.nodes.get(item)

    def __len__(self) -> int:
        """Return the number of items in the taxonomy."""
        return len(self.nodes)

    def iter_nodes(self) -> Iterable[TaxonomyNode]:
        """Iterate over the nodes of the taxonomy."""
        return iter(self.nodes.values())

    def keys(self) -> Iterable[str]:
        """Return all node IDs from the taxonomy."""
        return self.nodes.keys()

    def find_deepest_nodes(self, nodes: List[TaxonomyNode]) -> List[TaxonomyNode]:
        """Given a list of nodes, returns the list of nodes where all the
        parents within the list have been removed.

        For example, for a taxonomy, 'fish' -> 'salmon' -> 'smoked-salmon':

        ['fish', 'salmon'] -> ['salmon'] ['fish', 'smoked-salmon'] ->
        [smoked-salmon']
        """
        excluded: Set[str] = set()

        for node in nodes:
            for second_node in (
                n for n in nodes if n.id not in excluded and n.id != node.id
            ):
                if node.is_child_of(second_node):
                    excluded.add(second_node.id)

        return [node for node in nodes if node.id not in excluded]

    def is_child_of_any(
        self, item: str, candidates: Iterable[str], raises: bool = True
    ) -> bool:
        """Return True if `item` is child of any candidate, False otherwise.

        If the item is not in the taxonomy and raises is False, return False.

        :param item: The item to compare
        :param candidates: A list of candidates
        :param raises: if True, raises a ValueError if item is not in the
        taxonomy, defaults to True.
        """
        node: TaxonomyNode = self[item]

        if node is None:
            if raises:
                raise ValueError(f"unknown id in taxonomy: {item}")
            else:
                return False

        to_check_nodes: Set[TaxonomyNode] = set()

        for candidate in candidates:
            candidate_node = self[candidate]

            if candidate_node is not None:
                to_check_nodes.add(candidate_node)

        return node.is_child_of_any(to_check_nodes)

    def is_parent_of_any(
        self, item: str, candidates: Iterable[str], raises: bool = True
    ) -> bool:
        """Return True if `item` is parent of any candidate, False otherwise.

        If the item is not in the taxonomy and raises is False, return False.

        :param item: The item to compare
        :param candidates: A list of candidates
        :param raises: if True, raises a ValueError if item is not in the
        taxonomy, defaults to True.
        """
        node: TaxonomyNode = self[item]

        if node is None:
            if raises:
                raise ValueError(f"unknown id in taxonomy: {item}")
            else:
                return False

        to_check_nodes: Set[TaxonomyNode] = set()

        for candidate in candidates:
            candidate_node = self[candidate]

            if candidate_node is not None:
                to_check_nodes.add(candidate_node)

        return node.is_parent_of_any(to_check_nodes)

    def get_localized_name(self, key: str, lang: str) -> str:
        """Return the name of a taxonomy element in a given language.

        If `key` is not in the taxonomy or if no name is available for the
        requested language, return `key`.

        :param key: the taxonomy element id
        :param lang: the 2-letter language code
        :return: the localized name
        """
        if key not in self.nodes:
            return key

        return self.nodes[key].get_localized_name(lang)

    def to_dict(self) -> JSONType:
        """Generate a dict from the Taxonomy."""
        export = {}

        for key, node in self.nodes.items():
            export[key] = node.to_dict()

        return export

    @classmethod
    def from_dict(cls, data: JSONType) -> "Taxonomy":
        """Create a Taxonomy from `data`.

        :param data: the taxonomy as a dict
        :return: a Taxonomy
        """
        taxonomy = Taxonomy()

        for key, key_data in data.items():
            if key not in taxonomy:
                node = TaxonomyNode(
                    identifier=key,
                    names=key_data.get("name", {}),
                    synonyms=key_data.get("synonyms", None),
                    properties={
                        k: v
                        for k, v in key_data.items()
                        if k not in {"parents", "name", "synonyms", "children"}
                    },
                )
                taxonomy.add(key, node)

        for key, key_data in data.items():
            node = taxonomy[key]
            parents = []
            for ref in key_data.get("parents", []):
                parent = taxonomy[ref]
                if parent is None:
                    # Skip parents that are not defined in the dict.
                    logger.warning(
                        "Skipping undefined parent %s for taxonomy node %s",
                        ref,
                        key,
                    )
                else:
                    parents.append(parent)
            node.add_parents(parents)

        return taxonomy

    @classmethod
    def from_path(cls, file_path: Union[str, Path]) -> "Taxonomy":
        """Create a Taxonomy from a JSON file.

        :param file_path: a JSON file, gzipped (.json.gz) files are supported
        :return: a Taxonomy
        """
        return cls.from_dict(load_json(file_path))  # type: ignore

    @classmethod
    def from_url(
        cls, url: str, session: Optional[requests.Session] = None, timeout: int = 120
    ) -> "Taxonomy":
        """Create a Taxonomy from a taxonomy file hosted at `url`.

        :param url: the URL of the taxonomy
        :param session: the requests session, use a default session if None
        :param timeout: the request timeout, defaults to 120
        :return: a Taxonomy
        :raises requests.HTTPError: if the request returns an error status
        """
        session = http_session if session is None else session
        r = session.get(url, timeout=timeout)
        r.raise_for_status()
        data = r.json()
        return cls.from_dict(data)

    @classmethod
    def from_type(
        cls, taxonomy_type: TaxonomyType | str, flavor: Flavor | str = Flavor.off
    ) -> "Taxonomy":
        """Create a Taxonomy from a taxonomy file hosted online from a
        taxonomy type.

        :param taxonomy_type: the taxonomy type
        :param flavor: The data source, defaults to Flavor.off
        :return: a Taxonomy
        """
        taxonomy_type = TaxonomyType[taxonomy_type]
        flavor = Flavor(flavor)
        url = _generate_file_path(taxonomy_type, flavor)
        return cls.from_url(url)


def get_taxonomy(
    taxonomy_type: TaxonomyType | str,
    flavor: Flavor | str = Flavor.off,
    force_download: bool = False,
    download_newer: bool = False,
    cache_dir: Path | None = None,
    tmp_dir: Path | None = None,
) -> Taxonomy:
    """Return the taxonomy of the provided type & flavor.

    The taxonomy file is downloaded and cached locally.

    :param taxonomy_type: the requested taxonomy type
    :param flavor: The data source, defaults to Flavor.off
    :param force_download: if True, (re)download the taxonomy even if it was
        cached, defaults to False
    :param download_newer: if True, download the taxonomy if a more recent
        version compared to the cached version is available (based on file
        ETag), or download again if the server returns no usable ETag.
        Ignored if force_download is True; defaults to False.
    :param cache_dir: the cache directory to use, defaults to
        ~/.cache/openfoodfacts/taxonomy
    :param tmp_dir: the temporary directory to use for downloads, defaults to
        None, which means that the system default temporary directory will be used.
    :return: a Taxonomy
    """
    taxonomy_type = TaxonomyType[taxonomy_type]
    flavor = Flavor(flavor)
    filename = f"{flavor.name}-{taxonomy_type.name}.json"

    cache_dir = DEFAULT_CACHE_DIR if cache_dir is None else cache_dir
    taxonomy_path = cache_dir / filename
    url = _generate_file_path(taxonomy_type, flavor)

    if not should_download_file(url, taxonomy_path, force_download, download_newer):
        return Taxonomy.from_path(taxonomy_path)

    cache_dir.mkdir(parents=True, exist_ok=True)
    logger.info("Downloading taxonomy, saving it in %s", taxonomy_path)
    download_file(url, taxonomy_path, tmp_dir=tmp_dir)
    return Taxonomy.from_path(taxonomy_path)


def _get_lang_tag(lang: str, name: str) -> str:
    """Return the tag of a name, prefixed with its language code."""
    # `get_tag` only keeps 2-letter prefixes. With "xx:", it does not take the
    # start of a name such as "EU:n luomu" for one, and `lang` can be longer.
    tag = get_tag(f"xx:{name}")
    return f"{lang.lower()}:{tag[3:]}"


def create_taxonomy_mapping(taxonomy: Taxonomy) -> Dict[str, str]:
    """From a taxonomy, create a mapping of tags to taxonomy node ids.

    The mapping is created by iterating over the nodes of the taxonomy and
    creating a tag from the name and synonyms of each node.

    The taxonomy mapping has the following format:
    {
        "fr:noix": "en:nuts",
        "en:nuts": "en:nuts",
        ...
    }

    :param taxonomy: the taxonomy to use
    :return: a dict mapping tags (with language prefix) to taxonomy node ids
    """
    mapping = {}
    for node in taxonomy.iter_nodes():
        for lang, name in node.names.items():
            mapping[_get_lang_tag(lang, name)] = node.id

        for lang, synonyms in node.synonyms.items():
            for synonym in synonyms:
                mapping[_get_lang_tag(lang, synonym)] = node.id
    return mapping


def is_prefixed_value(value: str) -> bool:
    """Return True if the given value has a language prefix (en:, fr:,...),
    False otherwise."""
    return len(value) > 3 and value[2] == ":"


def create_brand_taxonomy_mapping(taxonomy: Taxonomy) -> Dict[str, str]:
    """From a brand taxonomy, create a mapping of tags to taxonomy brand names.

    The mapping generated is different than the mapping generated by the
    `create_taxonomy_mapping` function, as it maps an unprefixed value
    (ex: `nestle`) to a brand name, with capitalization and accents
    (ex: `Nestlé`).

    The taxonomy mapping has the following format:
    {
        "alva": "Alva",
        "benecop": "Bénécop",
        ...
    }

    :param taxonomy: the taxonomy to use (brand taxonomy)
    :return: a dict mapping tags (*without* language prefix) to brand values
        (capitalized)
    """
    mapping = {}
    for node in taxonomy.iter_nodes():
        unprefixed_key = node.id
        # Reset per node: an unprefixed id must not inherit the prefix
        # of the previous node, and must not crash on the fallback below.
        prefix = ""
        if is_prefixed_value(node.id):
            prefix = node.id[:2]
            unprefixed_key = node.id[3:]
        # An unprefixed id has no language prefix, so there is no
        # prefix-language name to fall back to: an empty-string key in
        # `names` must not be selected over the id itself.
        prefix_name = (
            node.names.get(prefix, unprefixed_key) if prefix else unprefixed_key
        )
        mapping[unprefixed_key] = node.names.get(
            "xx", node.names.get("en", prefix_name)
        )
    return mapping


def map_to_canonical_id(
    taxonomy_mapping: Dict[str, str], values: List[str]
) -> Dict[str, str]:
    """Map a list of values to their canonical taxonomy id.

    Each value should be a tag in the form `lang:tag`. If a value is not found
    in the taxonomy mapping, it is returned as is, in its tag form.

    :param taxonomy_mapping: a mapping of tags to taxonomy node ids, generated
        by `create_taxonomy_mapping`
    :param values: a list of string values
    :return: a dict mapping values to their canonical taxonomy id
    """
    for value in values:
        if len(value) < 3 or value[2] != ":":
            raise ValueError(
                f"Invalid value: '{value}', expected value to be in 'lang:tag' format"
            )

    output = {}
    for value in values:
        tag = get_tag(value)
        output[value] = (
            # Look for a direct match first
            taxonomy_mapping.get(tag)
            # Then look for a match with the xx prefix (language-independent
            # entry)
            or taxonomy_mapping.get(replace_lang_prefix(tag, "xx"))
            # If no match is found, return the original taggified value
            or tag
        )

    return output
