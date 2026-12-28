"""Prevent credential export before provider transport."""

import json


def contains_credential(value, credential):
    if (
        not isinstance(credential, str)
        or not credential
        or len(credential) > 8192
    ):
        return True

    pending = [(value, 0)]

    while pending:
        item, depth = pending.pop()

        if depth > 64:
            return True

        if isinstance(item, str):
            if credential in item:
                return True

        elif isinstance(item, dict):
            for key, child in item.items():
                pending.append((key, depth + 1))
                pending.append((child, depth + 1))

        elif isinstance(item, (list, tuple)):
            for child in item:
                pending.append((child, depth + 1))

    return False


def safe_credential_payload(wire, *credentials):
    if not isinstance(wire, bytes):
        return False

    try:
        body = json.loads(wire)
    except (ValueError, TypeError, UnicodeError):
        return False

    if not isinstance(body, dict):
        return False

    for credential in credentials:
        if credential is None:
            continue

        if contains_credential(body, credential):
            return False

        if credential.encode("utf-8") in wire:
            return False

    return True
