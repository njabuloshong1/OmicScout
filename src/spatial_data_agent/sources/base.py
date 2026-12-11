"""Common interface for repository connectors."""
from __future__ import annotations

import re
from typing import List, Optional

from ..models import Dataset
from ..query import Query


class Source:
    """A searchable data repository.

    Subclasses implement ``search`` (cheap: metadata only) and ``list_files``
    (may cost one extra request per dataset).
    """

    name = "base"
    homepage = ""

    def search(self, query: Query, limit: int = 20) -> List[Dataset]:
        raise NotImplementedError

    def list_files(self, ds: Dataset) -> None:
        """Fill ``ds.files``; default assumes search already did it."""
        ds.files_listed = True

    def get(self, accession: str) -> Optional[Dataset]:
        """Fetch one record by its accession (optional per connector)."""
        return None


def strip_html(text: str) -> str:
    text = re.sub(r"<[^>]+>", " ", text or "")
    text = (text.replace("&nbsp;", " ").replace("&amp;", "&").replace("&lt;", "<")
            .replace("&gt;", ">").replace("&quot;", '"').replace("&#39;", "'"))
    return re.sub(r"\s+", " ", text).strip()
