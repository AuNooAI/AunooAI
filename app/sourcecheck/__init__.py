"""Source check: does the page a piece of AI output cites say what the output
claims? Spec: docs/SOURCE_CHECK_SPEC.md.

Two layers and a runner. The page layer (:mod:`pages`) is about one URL:
resolve it, capture its text, extract the body, decide liveness and
quality. The citation layer (:mod:`citations`) is about one claim against
one page record: title match, passage, datapoints. The runner
(:mod:`runner`) checks a whole document and applies the caller's policy.

No model anywhere. The text being checked was written by a model; a second
model's opinion of it is not verification. Every verdict is text matching
against a fetched page and is reproducible run to run at no cost.

The package imports nothing from the application it runs in. Everything it
needs (article lookup, stored text, a database session, the quota ledger,
a model call, the fetch routes) comes through :class:`host.Host`, which each
application implements once. The same files run in the monolith and in the
saas backend.

Two rules hold everywhere here. Unmeasured is never clean: a check that
cannot run says ``unchecked`` and why. Everything written is append-only.
"""
from __future__ import annotations

from app.sourcecheck.types import (  # noqa: F401
    Budget, Citation, CitationResult, Document, DocumentResult, Finding, PageRecord, Policy,
)
from app.sourcecheck.pages import check_page  # noqa: F401
from app.sourcecheck.citations import check_citation  # noqa: F401
from app.sourcecheck.runner import check_document  # noqa: F401

#: The package version. Bumped on any change to a verdict rule; every run
#: records it (``DocumentResult.versions["pipeline"]``).
VERSION = "0.2.0"   # 0.2: no model tier
#: The result JSON schema. Bumped only when a field's meaning changes.
SCHEMA_VERSION = "1"
