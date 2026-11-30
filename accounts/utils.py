def decode_uid(uidb64):
    """Return the primary key encoded in ``uidb64`` or ``None`` if invalid."""
    from django.utils.encoding import force_str
    from django.utils.http import urlsafe_base64_decode

    try:
        return force_str(urlsafe_base64_decode(uidb64))
    except (TypeError, ValueError, OverflowError):
        return None
