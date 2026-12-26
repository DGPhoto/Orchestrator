"""Names of the roles of the AI assistants (V50).

The role that does the work is ``author``. ``coder``, its name up to 4.0.0-rc1, is accepted wherever a person
or a saved file gives the name of a role, and is read as ``author``. Files already written are never changed.
"""
AUTHOR, REVIEWER = 'author', 'reviewer'
ROLE_NAMES = (AUTHOR, REVIEWER)
EARLIER_AUTHOR = 'coder'


def canonical_role(name):
    return AUTHOR if name == EARLIER_AUTHOR else name


def canonical_keys(data, new=AUTHOR, old=EARLIER_AUTHOR):
    """(copy of ``data`` with the key ``new`` instead of ``old``, True if both were there with different values).

    With both, the value of ``new`` is kept."""
    if not isinstance(data, dict) or old not in data:
        return data, False
    differ = new in data and data[new] != data[old]
    if new in data:
        return {k: v for k, v in data.items() if k != old}, differ
    return {new if k == old else k: v for k, v in data.items()}, False


def two_names(new, old):
    return f'it is also given as {old}, the earlier name of the same setting, with a different value: keep only {new}'
