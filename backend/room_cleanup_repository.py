"""Cosmos access for expired room cleanup"""
from azure.core import MatchConditions
from azure.cosmos.exceptions import CosmosAccessConditionFailedError, CosmosResourceNotFoundError

from pattern_store import cosmos_operation, get_chain_repository
from room_cleanup import RoomChangedError


class RoomCleanupRepository:
    def __init__(self, container):
        self._container = container

    def stale_rooms(self, lobby_cutoff: int, in_progress_cutoff: int, finished_cutoff: int,
                    limit: int) -> list[dict]:
        """Rooms whose last write (`_ts`, epoch seconds) is older than the cutoff for their status."""
        with cosmos_operation():
            return list(self._container.query_items(
                query="""SELECT TOP @limit c.roomId, c._ts, c._etag, c.state.status AS status
                    FROM c WHERE c.type = 'room' AND (
                        (c.state.status = 'lobby' AND c._ts < @lobby)
                        OR (c.state.status = 'finished' AND c._ts < @finished)
                        OR (c.state.status NOT IN ('lobby', 'finished') AND c._ts < @inProgress))""",
                parameters=[
                    {"name": "@limit", "value": limit},
                    {"name": "@lobby", "value": lobby_cutoff},
                    {"name": "@finished", "value": finished_cutoff},
                    {"name": "@inProgress", "value": in_progress_cutoff},
                ],
                enable_cross_partition_query=True,
                max_item_count=limit,
            ))

    def delete_room_and_chains(self, session_code: str, etag: str) -> None:
        with cosmos_operation():
            try:
                self._container.delete_item(
                    item="room",
                    partition_key=session_code,
                    etag=etag,
                    match_condition=MatchConditions.IfNotModified,
                    retry_write=0,
                )
            except (CosmosAccessConditionFailedError, CosmosResourceNotFoundError):
                raise RoomChangedError(session_code) from None

            remaining = list(self._container.query_items(
                query="SELECT c.id FROM c WHERE c.roomId = @roomId",
                parameters=[{"name": "@roomId", "value": session_code}],
                partition_key=session_code,
            ))
            for doc in remaining:
                try:
                    self._container.delete_item(item=doc["id"], partition_key=session_code)
                except CosmosResourceNotFoundError:
                    pass


def get_room_cleanup_repository() -> RoomCleanupRepository:
    return RoomCleanupRepository(get_chain_repository().container_client)