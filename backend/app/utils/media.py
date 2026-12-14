"""Media ownership helpers — listing upload URL doğrulama."""


def owns_upload_url(url: str, user_id: int) -> bool:
    """URL'nin bu kullanıcıya ait upload prefix'ini taşıyıp taşımadığını doğrular.

    Kabul edilen prefix'ler:
      /uploads/listings/{user_id}/          → fotoğraf/thumbnail
      /uploads/listings/video/{user_id}/    → video
    Path traversal girişimi (..) → False.
    """
    if ".." in url:
        return False
    return url.startswith(f"/uploads/listings/{user_id}/") or url.startswith(
        f"/uploads/listings/video/{user_id}/"
    )
