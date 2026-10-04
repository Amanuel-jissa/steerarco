"""Compatibility exports for the original curated M1 fixture API.

Invoice entities, templates, rendering and validators live in the invoice domain
package. Generic fixture identities stay stable across domains and migrations.
"""
from .domains.common import child_id, fixture_id, identities, now_plus
from .domains.invoice import (REPO, catalog, invoice_pdf, contract, message, content,
    request_bytes, plan, registry, execution_package, validate_execution, rendering_evidence)
