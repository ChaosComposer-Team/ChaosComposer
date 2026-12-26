import pytest
from azure.cosmos.exceptions import CosmosAccessConditionFailedError, CosmosResourceNotFoundError

from room_cleanup import RoomChangedError
from room_cleanup_repository import RoomCleanupRepository


class FakeContainer:
    def __init__(self, docs, fail_room_delete=None):
        self.docs, self.fail_room_delete, self.calls, self.queries = list(docs), fail_room_delete, [], []

    def query_items(self, query, parameters=None, **kwargs):
        self.queries.append((query, parameters, kwargs))
        if "FROM c WHERE c.roomId" in query:
            return [{"id": d["id"]} for d in self.docs]
        return []

    def delete_item(self, item, partition_key, **kwargs):
        self.calls.append((item, partition_key, kwargs))
        if item == "room" and self.fail_room_delete:
            raise self.fail_room_delete
        self.docs = [d for d in self.docs if d["id"] != item]


def make(error=None):
    return FakeContainer([{"id": "chain-1"}, {"id": "chain-2"}], fail_room_delete=error)


def test_deletes_room_with_etag_guard_then_every_other_document_in_the_partition():
    container = make()
    RoomCleanupRepository(container).delete_room_and_chains("K7QX", "etag-1")
    assert [c[0] for c in container.calls] == ["room", "chain-1", "chain-2"]
    assert container.calls[0][2]["etag"] == "etag-1"
    assert container.calls[0][1] == "K7QX"
    assert all(c[1] == "K7QX" for c in container.calls)


@pytest.mark.parametrize("error", [
    CosmosAccessConditionFailedError(message="etag changed"),
    CosmosResourceNotFoundError(message="gone"),
])
def test_room_changed_or_already_gone_leaves_chains_untouched(error):
    container = make(error)
    with pytest.raises(RoomChangedError):
        RoomCleanupRepository(container).delete_room_and_chains("K7QX", "etag-1")
    assert [c[0] for c in container.calls] == ["room"]


def test_stale_rooms_query_is_parameterised_per_status_and_cross_partition():
    container = make()
    RoomCleanupRepository(container).stale_rooms(100, 200, 300, 25)
    query, parameters, kwargs = container.queries[0]
    assert "c.type = 'room'" in query
    assert {p["name"]: p["value"] for p in parameters} == {
        "@limit": 25, "@lobby": 100, "@inProgress": 200, "@finished": 300}
    assert kwargs["enable_cross_partition_query"] is True