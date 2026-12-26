"""Filename handling shared by the v1 and v2 chat upload routes."""

import pytest

from routers.chat import safe_upload_filename


@pytest.mark.parametrize(
    'filename, expected',
    [
        (None, 'upload'),
        ('', 'upload'),
        ('document.pdf', 'document.pdf'),
        ('../../etc/passwd', 'passwd'),
        ('/etc/shadow', 'shadow'),
        (r'..\..\secret.txt', 'secret.txt'),
        (r'C:\Users\me\résumé 1.pdf', 'résumé 1.pdf'),
    ],
)
def test_safe_upload_filename(filename, expected):
    assert safe_upload_filename(filename) == expected
