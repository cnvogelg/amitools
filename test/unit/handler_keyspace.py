"""Instance key space (``handler/base.KeySpace``) tests."""

from amitools.vamos.handler.base import KeySpace


def handler_keyspace_same_identity_shares_key_test():
    ks = KeySpace()
    first = object()
    second = object()

    k1 = ks.add("dir", first)
    k2 = ks.add("dir", second)

    # objects with the same identity share one key
    assert k1 == k2
    assert ks.key_of("dir") == k1
    assert list(ks) == [first, second]
    assert ks.by_key[k1] == [first, second]


def handler_keyspace_distinct_identity_gets_distinct_key_test():
    ks = KeySpace()
    a = object()
    b = object()

    ka = ks.add("a", a)
    kb = ks.add("b", b)

    assert ka != kb
    assert ks.num_free() == 1024 - 2

    ks.remove("a", a)
    ks.remove("b", b)
    assert ks.num_free() == 1024
    assert ks.by_key == {}
    assert ks.by_identity == {}


def handler_keyspace_key_freed_with_last_object_test():
    ks = KeySpace()
    first = object()
    second = object()
    key = ks.add("dir", first)
    ks.add("dir", second)

    # removing one object keeps the shared key alive
    assert ks.remove("dir", first) == key
    assert ks.key_of("dir") == key
    assert list(ks) == [second]

    # removing the last object frees the key
    assert ks.remove("dir", second) == key
    assert ks.key_of("dir") is None
    assert ks.num_free() == 1024
    assert list(ks) == []


def handler_keyspace_full_test():
    ks = KeySpace(max_keys=1)
    assert ks.add("a", object()) == 0
    # no key left for a new identity
    assert ks.add("b", object()) is None
    # an existing identity still works
    assert ks.add("a", object()) == 0
