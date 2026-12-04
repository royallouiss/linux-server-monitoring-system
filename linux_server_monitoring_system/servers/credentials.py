from cryptography.fernet import Fernet
from cryptography.fernet import InvalidToken
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.db import models
from django.views.decorators.debug import sensitive_variables

CIPHERTEXT_PREFIX = "ssh-fernet:v1:"


@sensitive_variables()
def password_cipher():
    try:
        return Fernet(settings.SSH_PASSWORD_ENCRYPTION_KEY)
    except (TypeError, ValueError):
        raise ImproperlyConfigured("A valid SSH password encryption key is required.") from None


@sensitive_variables()
def encrypt_password(password, cipher):
    return CIPHERTEXT_PREFIX + cipher.encrypt(password.encode("utf-8")).decode("ascii")


@sensitive_variables()
def decrypt_password(value, cipher):
    try:
        return cipher.decrypt(value.removeprefix(CIPHERTEXT_PREFIX).encode("ascii")).decode("utf-8")
    except (InvalidToken, UnicodeError):
        raise ImproperlyConfigured("A stored SSH credential could not be decrypted.") from None


class EncryptedPasswordField(models.TextField):
    """Expose a password to application code and bind only ciphertext on writes."""

    @sensitive_variables()
    def from_db_value(self, value, expression, connection):
        if not value:
            return value
        if value.startswith(CIPHERTEXT_PREFIX):
            return decrypt_password(value, password_cipher())
        if settings.SSH_ALLOW_LEGACY_PLAINTEXT:
            return value
        raise ImproperlyConfigured("Legacy SSH credentials must be encrypted before use.")

    @sensitive_variables()
    def get_prep_value(self, value):
        value = super().get_prep_value(value)
        if not value:
            return value
        return encrypt_password(value, password_cipher())
