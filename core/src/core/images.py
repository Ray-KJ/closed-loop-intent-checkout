"""Product photos: a variant's `image_url` and the file the image route serves (C40).

Every variant id holds its H&M article (`var_0525500003_M`, contracts Conventions), and the
demo trap's copies keep it (`var_demo_0525500003_M`). The prepared catalog names each photo
`<first 3 digits>/<article>.jpg` under the images folder (settings.catalog_images_dir), so
the photo is worked out from the id, with no column to store it. A variant has a URL only
when its file exists; otherwise `image_url` is None.

photo_path is the image route's only way to the disk: it refuses every name but exactly 10
digits plus `.jpg` before touching it, and builds the path from the digits alone.

Lines marked `# rule:` are each guarded by a deletion test.
"""

import re
from pathlib import Path

from core import settings

# The browser's path to the image route, through the frontend's `/api` proxy, which strips
# `/api` (frontend/vite.config.js); Core itself serves GET /catalog/images/{name}.
IMAGE_URL_BASE = "/api/catalog/images"

# Each fullmatches a variant id; group 1 is the 10-digit article.
_VARIANT_FORMS = [
    re.compile(r"var_([0-9]{10})_[A-Z]+"),  # rule: real_variant
    re.compile(r"var_demo_([0-9]{10})_[A-Z]+"),  # rule: trap_variant
]

# The only name the image route serves.
_IMAGE_NAME = re.compile(r"[0-9]{10}\.jpg")


def article_of(variant_id: str) -> str | None:
    """The variant's 10-digit article, or None when the id has neither form."""
    for form in _VARIANT_FORMS:
        match = form.fullmatch(variant_id)
        if match:
            return match.group(1)
    return None


def _photo(article: str) -> Path | None:
    """The article's photo file, or None when there is none (an OS error counts as none)."""
    path = settings.catalog_images_dir() / article[:3] / f"{article}.jpg"
    if not path.is_file():  # rule: file_exists
        return None
    return path


def image_url(variant_id: str) -> str | None:
    """The variant's photo URL, or None when its id holds no article or Core has no photo."""
    article = article_of(variant_id)
    if article is None:
        return None
    if _photo(article) is None:  # rule: url_needs_photo
        return None
    return f"{IMAGE_URL_BASE}/{article}.jpg"


def photo_path(name: str) -> Path | None:
    """The file for a request's `<article>.jpg`, or None for any other name or no file."""
    article = name.removesuffix(".jpg")
    if not _IMAGE_NAME.fullmatch(name):  # rule: article_only
        return None
    return _photo(article)
