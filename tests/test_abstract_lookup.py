import json
from types import SimpleNamespace

import pytest

from src.openalex.abstract_lookup import lookup_abstract


@pytest.mark.parametrize("doi,expected", [("10.1234/example", True), ("10.1234/other", False)])
def test_abstract_requires_matching_publication_doi(doi, expected):
    abstract = "A sufficiently detailed description of the method and its application. " * 2
    work = {"pid": [{"@classid": "doi", "$": "10.1234/EXAMPLE"}],
            "description": {"$": abstract}}
    record = {"metadata": {"oaf:entity": {"oaf:result": work}}}
    payload = json.dumps({"response": {"results": {"result": [record]}}}).encode()
    fetcher = SimpleNamespace(get=lambda url: payload)
    assert lookup_abstract(doi, fetcher) == (abstract.strip() if expected else None)


@pytest.mark.parametrize("payload", [None, b"not json", b'{"response":{"results":null}}'])
def test_unavailable_abstract_does_not_abort_collection(payload):
    assert lookup_abstract("10.1234/example", SimpleNamespace(get=lambda url: payload)) is None
